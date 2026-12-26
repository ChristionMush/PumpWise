"""Support view for platform staff: what is stuck at a business, without its figures.

Row-level security keeps platform staff out of business records. This module runs inside ONE business's context
(the caller wraps it in `tenant_scope`) and hands back only what helps a person get unstuck: names, roles, logins,
times, states and the names of flags. It never returns litres, meter numbers, cash, prices, sales, sync payloads,
or free text a manager typed (those can hold amounts). Reasons from the sync log are kept, with any figure in them
replaced by "#".

Every look and every account fix is written to the business's audit log, which the owner sees (rule: support is
always visible to the owner).
"""
import re
from collections import defaultdict
from datetime import timedelta

from django.db.models import Count, Max
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.audit.models import AuditLog
from apps.operations.models import Shift, ShiftAttendant, SyncOperation, UndoRequest
from apps.stations.models import Station, StationAssignment

LOOKBACK_DAYS = 14  # how far back sync problems are shown
VIEW_LOG_GAP = timedelta(minutes=30)  # one "support looked" entry per person per half hour, not one per refresh
APPROVAL = ShiftAttendant.Approval
WAITING = (APPROVAL.PENDING, APPROVAL.SENT_BACK, APPROVAL.CASH_DUE)

# Decimals ("1,234.50") and whole numbers of 3+ digits (meters, litres, amounts). Short numbers ("Pump 2") stay.
_FIGURE = re.compile(r"\d[\d,]*\.\d+|\d[\d,]{2,}\d|\d{3}")


def scrub(text):
    return _FIGURE.sub("#", str(text or ""))[:300]


def flag_name(flag):
    """Flags can carry a value after a colon ('start_from_last_closing:1234.5'); support sees only the name."""
    return str(flag).split(":", 1)[0]


def part_state(part):
    if part.approval == APPROVAL.SENT_BACK:
        return "Sent back to fix"
    if part.approval == APPROVAL.PENDING:
        return "Waiting for the manager"
    if part.approval == APPROVAL.CASH_DUE:
        return "Meters closed, cash to hand in"
    if part.approval == APPROVAL.APPROVED:
        return "Approved"
    return "Left" if part.left_at else "On shift"


def part_since(part):
    return part.cash_submitted_at or part.left_at or part.joined_at


def overview(now=None):
    """The whole support page for the business in the current context."""
    now = now or timezone.now()
    since = now - timedelta(days=LOOKBACK_DAYS)
    station_names = dict(Station.objects.values_list("id", "name"))
    stations_of = defaultdict(list)
    for user_id, station_id in StationAssignment.objects.values_list("user_id", "station_id"):
        if station_id in station_names:
            stations_of[user_id].append(station_names[station_id])
    last_sync = dict(SyncOperation.objects.values("user_id").annotate(at=Max("created_at")).values_list("user_id", "at"))
    rejected_count = dict(
        SyncOperation.objects.filter(status="rejected", created_at__gte=since).values("user_id").annotate(n=Count("id")).values_list("user_id", "n")
    )

    waiting = list(ShiftAttendant.objects.filter(approval__in=WAITING).select_related("shift__station", "user").order_by("cash_submitted_at", "left_at"))
    held_by_user = {}
    for part in waiting:
        held_by_user.setdefault(part.user_id, part)  # the oldest one is what holds them

    people = []
    for u in User.objects.order_by("role", "full_name"):
        held = held_by_user.get(u.id)
        people.append({
            "id": str(u.id),
            "full_name": u.full_name,
            "role": u.role,
            "login": u.phone or u.email or "",
            "is_active": u.is_active,
            "must_change_password": u.must_change_password,
            "last_login": u.last_login,
            "stations": sorted(stations_of.get(u.id, [])) if u.role != Role.OWNER else [],
            "last_sync_at": last_sync.get(u.id),
            "rejected_recently": rejected_count.get(u.id, 0),
            "held": {"state": part_state(held), "station": held.shift.station.name, "since": part_since(held)} if held else None,
        })

    open_shifts = []
    for shift in Shift.objects.filter(status=Shift.Status.OPEN).select_related("station").order_by("started_at"):
        parts = ShiftAttendant.objects.filter(shift=shift).select_related("user").order_by("joined_at")
        open_shifts.append({
            "id": str(shift.id),
            "station": shift.station.name,
            "started_at": shift.started_at,
            "hours_open": round((now - shift.started_at).total_seconds() / 3600, 1),
            "close_requested_at": shift.close_requested_at,
            "flags": sorted({flag_name(f) for f in shift.flags}),
            "people": [{"name": p.user.full_name, "is_lead": p.is_lead, "state": part_state(p), "since": part_since(p)} for p in parts],
        })

    waiting_ends = [{
        "person": p.user.full_name,
        "station": p.shift.station.name,
        "state": part_state(p),
        "since": part_since(p),
        "shift_started_at": p.shift.started_at,
    } for p in waiting]

    undo_requests = [{
        "person": r.attendant.user.full_name,
        "station": r.shift.station.name,
        "kind": r.get_kind_display(),
        "since": r.created_at,
    } for r in UndoRequest.objects.filter(status=UndoRequest.Status.PENDING).select_related("attendant__user", "shift__station").order_by("created_at")]

    sync_problems = [{
        "at": op.created_at,
        "person": op.user.full_name,
        "kind": op.kind,
        "reason": scrub((op.result or {}).get("error")),
    } for op in SyncOperation.objects.filter(status="rejected", created_at__gte=since).select_related("user").order_by("-created_at")[:30]]

    return {
        "people": people,
        "open_shifts": open_shifts,
        "waiting_ends": waiting_ends,
        "undo_requests": undo_requests,
        "sync_problems": sync_problems,
        "lookback_days": LOOKBACK_DAYS,
    }


def log_view(*, actor, tenant_id, request=None, now=None, action="support_viewed"):
    """Record that support looked (the support page, or the readings with "readings_viewed"), at most once per person
    per half hour."""
    from apps.audit import services as audit

    now = now or timezone.now()
    recent = AuditLog.objects.filter(tenant_id=tenant_id, actor=actor, action=action, created_at__gte=now - VIEW_LOG_GAP).exists()
    if not recent:
        audit.log(action, actor=actor, tenant_id=tenant_id, request=request)
