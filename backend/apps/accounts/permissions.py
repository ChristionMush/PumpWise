"""
Every role rule in ONE place (PLAN.md rule 11).

Views never compare role strings. They ask for a capability, either as a DRF permission class
(`Allow("tank_records")`) or inline (`require(user, "manage_shift")` / `can(user, ...)`).
Hiding a button in the app is never the protection; this module is.

Tank side (dips, deliveries, tank levels, reconciliation) is for managers and owners only. The person
who sells fuel does not also measure what is left in the tank, so attendants are refused even read
access, and `strip_restricted` removes tank fields from anything an attendant receives.
"""
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import SAFE_METHODS, BasePermission

from .models import Role

O, M, A, P, S = Role.OWNER, Role.MANAGER, Role.ATTENDANT, Role.PLATFORM_ADMIN, Role.SUPERVISOR

CAPABILITIES = {
    # control plane (Tendeka & Elichi)
    "platform": {P},
    # people, settings, billing
    "manage_users": {O},  # change anyone's details or password, remove people, add managers
    "add_attendants": {O, M},  # managers add attendants (to their own station)
    "edit_staff": {O, M},  # change details, role or password, remove; managers: attendants and site supervisors only
    "view_users": {O, M},
    "manage_settings": {O},
    "view_settings": {O, M},
    "view_billing": {O, M},
    "owner": {O},  # owner-only screens: audit log, exports, daily-summary settings, billing actions
    # station setup
    "manage_stations": {O},  # add or remove a station, assign staff to any station
    "staff_my_station": {O, M},  # managers: choose which attendants work at their own station
    "edit_setup": {O, M},  # tanks, pumps, nozzles, prices, exchange rates, calibration, photos, QR images
    "view_setup": {O, M, A},  # stations, pumps, nozzles, prices (what an attendant needs to enter meters)
    "see_price_setter": {O},  # who set each price and when; everyone else just sees the new price
    # forecourt entry
    "record_shift": {O, M, A},  # meter numbers and one's own cash
    "manage_shift": {O, M},  # review, close for others, mark someone as left, assign pumps, resolve readings
    "see_all_shifts": {O, M},
    "approve_shift_end": {O, M},  # approve an attendant's end of shift, or send it back to fix
    "allow_undo": {O, M},  # allow or refuse an attendant's request to change what they handed in (managers: their stations)
    # tank side: never attendants (rule 11)
    "tank_records": {O, M},  # dips and deliveries, create and read
    "view_tank_levels": {O, M},
    "view_reconciliation": {O, M},
    "view_reports": {O, M},
    "view_fuel_report": {O},  # profit: the Fuel Report (module "fuel_report"); managers enter the purchase rates
    "view_dashboard": {O, M},
    "manage_alerts": {O, M},
    "onboarding": {O, M},
    "edit_prices": {O, M},  # change fuel prices (the Prices screen)
    "see_all_expenses": {O, M},  # every expense at one's stations; without it, only one's own
    "set_supervisor_screens": {O, M},  # choose a site supervisor's screens (managers: supervisors at their own station)
    "work_pumps": {A},  # be a person on a shift: start, hand in cash, end (supervisors with the "shift" screen too)
}

# Site supervisors (module "site_supervisors"): the owner or a manager ticks the screens each one sees. A screen gives
# what a manager can do on it. Owner-only things (people's details and passwords, settings, billing, audit, exports,
# import) are never on the list.
SCREENS = {
    "today": ("Today", "The dashboard: sales, stock and what needs attention.", {"view_dashboard"}),
    "dips": ("Dip & delivery", "Record dips and deliveries, close the day, dip history, tank levels.",
             {"tank_records", "view_tank_levels", "view_reconciliation"}),
    "reports": ("Reports", "Daily sales, per pump, per attendant, cash.", {"view_reports"}),
    "alerts": ("Alerts", "See and resolve alerts.", {"manage_alerts"}),
    "approvals": ("Approvals", "Approve or send back ends of shift, answer undo requests.", {"approve_shift_end", "allow_undo", "see_all_shifts"}),
    "expenses": ("Expenses", "See every expense at their stations.", {"see_all_expenses"}),
    "pumps": ("Pumps", "Give pumps to attendants, swap them, run shifts for attendants.", {"manage_shift", "see_all_shifts"}),
    "prices": ("Prices", "Change fuel prices.", {"edit_prices"}),
    "setup": ("Setup", "Tanks, pumps, nozzles, dip charts.", {"edit_setup", "view_tank_levels"}),
    "shift": ("Work a shift", "Work pumps like an attendant: start, enter meters and cash, end.", {"work_pumps"}),
    "team": ("Team", "Add attendants to their station.", {"add_attendants", "view_users", "staff_my_station"}),
}
SUPERVISOR_BASE = {"view_setup", "record_shift"}  # every supervisor: their stations, prices, and the shift records screens read

# When a tenant is suspended these roles are locked behind "pay to reactivate"; attendants keep recording.
LOCKED_WHEN_SUSPENDED = {O, M, S}

# Never sent to an attendant, wherever they appear in a response.
TANK_FIELDS = {"tanks", "tank_levels", "last_litres", "current_litres", "level_pct", "capacity_litres", "reserve_litres",
               "has_calibration", "dips", "deliveries", "reconciliation", "days_to_empty", "refill_by"}


def can(user, capability):
    if capability not in CAPABILITIES:
        raise KeyError(f"Unknown capability '{capability}'")
    if not (user and getattr(user, "is_authenticated", False)):
        return False
    if user.role == S:
        return capability in supervisor_capabilities(user)
    return user.role in CAPABILITIES[capability]


def supervisor_capabilities(user):
    """What a site supervisor may do: their ticked screens, while their business has the "site_supervisors" module."""
    from apps.tenants import modules

    if not (user.tenant_id and modules.of(user.tenant).site_supervisors):
        return frozenset()
    caps = set(SUPERVISOR_BASE)
    for key in user.screens or ():
        if key in SCREENS:
            caps |= SCREENS[key][2]
    return frozenset(caps)


def valid_screens(keys):
    """The screen keys as saved: known ones only, in the order of SCREENS. Raises ValueError naming unknown ones."""
    unknown = [k for k in keys if k not in SCREENS]
    if unknown:
        raise ValueError(f"Unknown screen: {', '.join(map(str, unknown))}.")
    return [k for k in SCREENS if k in set(keys)]


def works_pumps(user):
    """Someone who sells fuel on a shift themselves: an attendant, or a site supervisor with the "shift" screen."""
    return can(user, "work_pumps")


def require(user, capability, message=None):
    if not can(user, capability):
        raise PermissionDenied(message or "You do not have access to this.")


def sees_all_stations(user):
    return user.role == O


def strip_restricted(user, data):
    """Remove tank-side fields (recursively) from a response for roles that may not see tank levels."""
    if can(user, "view_tank_levels"):
        return data
    if isinstance(data, dict):
        return {k: strip_restricted(user, v) for k, v in data.items() if k not in TANK_FIELDS}
    if isinstance(data, list):
        return [strip_restricted(user, v) for v in data]
    return data


def Allow(capability, *, read=None, also=()):  # noqa: N802 - reads like a class at the use site
    """DRF permission class: `capability` for every method, or `read` for GET/HEAD/OPTIONS when given. `also`: other
    capabilities that each let the caller in too (a view that two screens read)."""

    class _Allow(BasePermission):
        def has_permission(self, request, view):
            cap = read if (read and request.method in SAFE_METHODS) else capability
            return any(can(request.user, c) for c in (cap, *also))

    _Allow.__name__ = f"Allow_{capability}"
    return _Allow


# Named classes kept for existing views.
IsPlatformAdmin = Allow("platform")
IsOwner = Allow("owner")
IsTenantUser = Allow("record_shift")
OwnerWriteManagerRead = Allow("manage_users", read="view_users")
TankRecords = Allow("tank_records")
SetupPermission = Allow("edit_setup", read="view_setup")


class TeamPermission(BasePermission):
    """The team: owner and managers read it; the owner, or a manager adding an attendant, adds people; the owner, or a
    manager for attendants and site supervisors (UserViewSet._guard_target), changes or removes people."""

    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return can(request.user, "view_users")
        if request.method == "POST":
            return can(request.user, "add_attendants")
        return can(request.user, "edit_staff")
