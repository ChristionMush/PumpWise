from decimal import Decimal

from django.db import models

from apps.core.models import SoftDeleteModel, UUIDModel

# How a business works its pumps, chosen by the platform when the business is created (new stations follow it):
# shared: one attendant per shift · shared_multi: several attendants share every pump · assigned: each attendant works
# the pumps a manager gives them
PUMP_SYSTEMS = [("shared", "Shared pumps, one attendant per shift"), ("shared_multi", "Shared pumps, several attendants"), ("assigned", "Assigned pumps")]


class Mark(UUIDModel):
    """A way of running PumpWise, sold to clients that work alike (Mark 1: the Fuel Zone way, Mark 2: the PESNAT way).
    A named set of module values (apps/tenants/modules.py) that a new business starts from. Platform only.

    A business keeps its own modules: editing a Mark never changes a business already on it. A new Mark is made by
    duplicating one (based_on) and changing its modules, which leaves the original as it was."""

    name = models.CharField(max_length=80, unique=True)
    description = models.TextField(blank=True, default="")
    based_on = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    modules = models.JSONField(default=dict, blank=True)  # {module key: value}; a module added later reads its default

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return self.name

    def values(self):
        """Every module's value on this Mark (a module added after the Mark was saved: its default)."""
        from . import modules

        return {m.key: self.modules.get(m.key, m.default) for m in modules.MODULES}


class Tenant(UUIDModel, SoftDeleteModel):
    """A fuel-station business (customer). Root of the tenant hierarchy.

    This table is the one place where the tenant's own id (not a tenant_id column) is the
    isolation key. Subscription state arrives in Phase 8; `status` is the lock-out switch.
    """

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        SUSPENDED = "suspended", "Suspended"
        CANCELLED = "cancelled", "Cancelled"

    name = models.CharField(max_length=200)
    slug = models.SlugField(max_length=80, unique=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    # The Mark the business was set up from (docs/modules.md). A label and a starting point: what the business does is
    # its own modules, read from the switches below (apps/tenants/modules.py), which may differ from its Mark's.
    mark = models.ForeignKey(Mark, null=True, blank=True, on_delete=models.PROTECT, related_name="tenants")
    # Paid feature grants, set only by the platform owner (apps/tenants/features.py). Removing one falls the
    # stations back to one attendant and shared pumps; no data is deleted.
    multi_attendant_enabled = models.BooleanField(default=False)
    pump_assignment_enabled = models.BooleanField(default=False)
    # One of PUMP_SYSTEMS, chosen by the platform owner when the business is created. New stations follow it.
    # "shared_multi" needs the several-attendants grant; "assigned" needs the pump assignment grant.
    pump_system = models.CharField(max_length=20, choices=PUMP_SYSTEMS, default="shared")
    # Expenses, set by the platform: attendants and managers record what they paid out (lunch, generator fuel...).
    # Recorded only: the cash they hand in is unchanged. Off: the screens hide, what was recorded stays.
    expenses_enabled = models.BooleanField(default=False)
    # How the shift change works, set by the platform (all off: as before). Assigned pumps: attendants tick the free
    # pumps they take when they start, instead of a manager allocating them.
    attendants_pick_pumps = models.BooleanField(default=False)
    # Ending a shift asks the outgoing attendant to dip every tank (unless someone did in the last hour).
    dip_at_shift_end = models.BooleanField(default=False)
    # With dips at the end of a shift: the attendant's phone gets each tank's dip chart and shows the litres as the mm is
    # typed (PESNAT: no site manager, the attendants dip). Off: attendants never see tank litres (rule 11).
    attendants_see_dip_litres = models.BooleanField(default=False)
    # "07:00" or "18:00": the day closes by itself at that shift change, once everyone from the outgoing shift has ended
    # and every tank was dipped (dayclose.close_at_shift_change). "": closed on the Dip screen as before.
    close_day_at_change = models.CharField(max_length=5, blank=True, default="", choices=[("", "No"), ("07:00", "07:00"), ("18:00", "18:00")])
    # An attendant may start their next shift while their last end of shift still waits for the manager's approval
    # (services.require_cleared). Off: no new shift until it is approved. Cash still to hand in, or an end sent back to
    # fix, always holds them.
    start_before_approval = models.BooleanField(default=False)
    # Low stock is raised only when every tank of a fuel at a station is low on its own (each at or below a quarter of
    # its capacity, or its reserve), as one critical alert (insights/alerts.py). Off: the fuel's days of stock left, as before.
    low_stock_every_tank = models.BooleanField(default=False)
    # The owner and managers can add site supervisors, each seeing only the screens chosen for them (accounts/permissions.py).
    site_supervisors = models.BooleanField(default=False)
    # The Fuel Report: deliveries ask for their purchase rate per litre, and the owner sees the month's gross profit per
    # station and fuel (apps/reports/fuel_ledger.py). Off: deliveries and screens as before.
    fuel_report = models.BooleanField(default=False)
    # Someone who ended a shift less than 8 hours ago needs a manager's (or the owner's) permission to start another
    # (services.require_second_shift_allowed). Off: they may start again, as before.
    second_shift_approval = models.BooleanField(default=False)
    # Demo and trial businesses (Phase 12): never send real SMS/WhatsApp/email, use the billing sandbox, and are the
    # only tenants the demo loader may ever wipe and reload. A trial expires (suspended), then is removed if not converted.
    is_demo = models.BooleanField(default=False)
    # Which demo data a demo business is reloaded with: "" the small standard demo, "presentation" the 2-station
    # company for showing future clients (apps/onboarding/presentation.py).
    demo_profile = models.CharField(max_length=20, blank=True, default="")
    trial_expires_at = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(pump_assignment_enabled=False) | models.Q(multi_attendant_enabled=True), name="tenant_assignment_needs_multi"
            ),
            models.CheckConstraint(condition=~models.Q(pump_system="assigned") | models.Q(pump_assignment_enabled=True), name="tenant_assigned_system_needs_grant"),
            models.CheckConstraint(condition=~models.Q(pump_system="shared_multi") | models.Q(multi_attendant_enabled=True), name="tenant_multi_system_needs_grant"),
        ]

    def __str__(self):
        return self.name


class Subscription(UUIDModel):
    """One per tenant. Platform staff set it by hand until Phase 8 automates it from payments.

    A tenant may READ its own row but never write it (see the RLS policies in the migration).
    Subscription status and Tenant.status are separate on purpose: status here says what the
    tenant has paid for; Tenant.status is the lock-out switch that actually blocks access.
    """

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        PAST_DUE = "past_due", "Past due"
        SUSPENDED = "suspended", "Suspended"
        CANCELLED = "cancelled", "Cancelled"

    tenant = models.OneToOneField(Tenant, on_delete=models.PROTECT, related_name="subscription")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    plan = models.CharField(max_length=60, blank=True, default="")
    paid_through = models.DateField(null=True, blank=True)
    reseller = models.ForeignKey("billing.Reseller", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    addons = models.JSONField(default=list, blank=True)
    suspended_at = models.DateTimeField(null=True, blank=True)  # data is retained at least 90 days after this (docs/retention.md)

    def __str__(self):
        return f"{self.tenant_id}: {self.status}"


def logo_upload_to(instance, filename):
    return f"tenant/{instance.tenant_id}/branding/{filename}"


class TenantSettings(UUIDModel):
    """Per-tenant configuration: thresholds, branding, daily-summary preferences. One row per tenant."""

    tenant = models.OneToOneField(Tenant, on_delete=models.PROTECT, related_name="settings")
    display_name = models.CharField(max_length=200, blank=True, default="")
    logo = models.FileField(upload_to=logo_upload_to, null=True, blank=True)
    # Unexplained fuel loss is flagged above max(litres, percent of litres dispensed).
    loss_threshold_litres = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("20"))
    loss_threshold_pct = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0.5"))
    # Cash is flagged when expected and handed-in differ by more than max(amount, percent of expected).
    cash_variance_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("5"))
    cash_variance_pct = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("1"))
    low_stock_days = models.PositiveSmallIntegerField(default=3)
    refill_lead_days = models.PositiveSmallIntegerField(default=2)
    summary_channel = models.CharField(max_length=10, default="sms", choices=[("sms", "SMS"), ("whatsapp", "WhatsApp"), ("none", "Off")])
    summary_phone = models.CharField(max_length=20, blank=True, default="")
    # Manual onboarding steps the technician ticks off (see apps/onboarding/checklist.py MANUAL_FLAGS)
    onboarding_flags = models.JSONField(default=dict, blank=True)
