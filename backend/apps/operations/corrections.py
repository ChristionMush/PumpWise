"""Platform staff correct a business's readings: a wrong meter or dip number, a missing one, an old dip.

These run inside ONE business's database context (the view wraps them in `tenant_scope`). Every change:

* gives a reason, and goes in the business's audit log flagged `via_platform`, so the owner sees what was changed,
  from what, to what and why (Settings, support activity);
* is saved with source "platform" and no `recorded_by` (a platform account is not one of the business's people);
* rebuilds what follows from it, through the same code a live entry runs: the shift's sales and cash check, the
  next person's start number when they started from a corrected closing number, a day close that copied it, the
  daily totals and the tank levels.

Meter numbers only go up, so a corrected or added number must sit between the number before it and the number after
it on that pump (or the meter went round). When the neighbour is the wrong one, correct that one first. A number the
manager took at a day close is corrected with the day close, so the close and the shift keep the same number.
"""
from datetime import timedelta
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.audit import services as audit
from apps.stations.services import litres_from_dip

from . import services
from .models import DayClose, DayCloseReading, PumpMeterReading, Shift, TankReading

SOURCE = "platform"
TWO, THREE = Decimal("0.01"), Decimal("0.001")
KIND = PumpMeterReading.Kind


def _reason(reason):
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "Say why: the owner sees it beside the change."})
    return reason[:500]


def _when(dt):
    return f"{timezone.localtime(dt):%d %b %Y %H:%M}"


def _txt(v):
    return format(Decimal(v).normalize(), "f") if v is not None else None


def pump_name(nozzle):
    return f"{nozzle.pump.name} {nozzle}"


def _log(action, *, actor, obj, request, changes):
    audit.log(action, actor=actor, tenant_id=obj.tenant_id, obj=obj, request=request, changes=changes)


# ---- meters ------------------------------------------------------------------------------------------------------

def _check_between(nozzle, value, at, *, skip=()):
    """Refuse a number lower than the pump's number before `at`, or higher than its number after `at` (unless the
    meter went round). `skip`: rows that do not count (the row itself, its twin from a second person, a start that
    will follow the correction)."""
    rows = PumpMeterReading.objects.filter(nozzle=nozzle).exclude(pk__in=[r.pk for r in skip])
    before = rows.filter(reading_at__lt=at).order_by("-reading_at", "-created_at").first()
    after = rows.filter(reading_at__gt=at).order_by("reading_at", "created_at").first()
    name = pump_name(nozzle)
    if before and value < before.reading and not services.went_round(before.reading, value, nozzle.meter_max):
        raise ValidationError({"reading": f"{name}: {value} is below the number before it, {before.reading} ({_when(before.reading_at)}, "
                                          f"{before.get_kind_display().lower()}). If that one is wrong, correct it first."})
    if after and value > after.reading and not services.went_round(value, after.reading, nozzle.meter_max):
        raise ValidationError({"reading": f"{name}: {value} is above the number after it, {after.reading} ({_when(after.reading_at)}, "
                                          f"{after.get_kind_display().lower()}). If that one is wrong, correct it first."})


def _refresh_gap(start):
    """A start number's 'gap since the last shift' flag, worked out again from the closing number before it."""
    if start is None or start.kind != KIND.START:
        return
    shift = start.shift
    key = f"gap_since_last_shift:{start.nozzle_id}"
    start.flags = [f for f in start.flags if not f.startswith("gap_since_last_shift")]
    prev = (PumpMeterReading.objects.filter(nozzle=start.nozzle, kind__in=[KIND.END, KIND.CHECKPOINT], reading_at__lte=start.reading_at)
            .exclude(shift=shift).order_by("-reading_at", "-created_at").first())
    prev = services._or_later_day_close(start.nozzle, prev, start.reading_at)
    if prev is not None and prev.reading != start.reading:
        start.flags = [*start.flags, f"gap_since_last_shift:{(start.reading - prev.reading).quantize(TWO)}"]
        shift.add_flag(key)
    elif not any(f.startswith("gap_since_last_shift") for r in PumpMeterReading.objects.filter(shift=shift, nozzle=start.nozzle, kind=KIND.START)
                 .exclude(pk=start.pk) for f in r.flags):
        shift.flags = [f for f in shift.flags if f != key]
    start.save(update_fields=["flags", "updated_at"])
    shift.save(update_fields=["flags", "updated_at"])


def _next_start(nozzle, at, exclude):
    return (PumpMeterReading.objects.filter(nozzle=nozzle, kind=KIND.START, reading_at__gte=at).exclude(pk=exclude.pk)
            .exclude(shift=exclude.shift).select_related("shift").order_by("reading_at", "created_at").first())


def _follow_day_closes(nozzle, at, old, new):
    """A day close that copied this number (closing at a shift change takes each pump's latest number) takes the
    corrected one. Returns the closes changed."""
    after = PumpMeterReading.objects.filter(nozzle=nozzle, reading_at__gt=at).order_by("reading_at").values_list("reading_at", flat=True).first()
    rows = DayCloseReading.objects.filter(nozzle=nozzle, reading=old, day_close__closed_at__gte=at).select_related("day_close__station")
    if after is not None:
        rows = rows.filter(day_close__closed_at__lt=after)
    closes = []
    for row in rows:
        row.reading = new
        row.save(update_fields=["reading", "updated_at"])
        closes.append(row.day_close)
    return closes


def _rebuild(shift, closes=()):
    from .rollups import on_shift_closed, refresh_daily

    shift.refresh_from_db()
    if shift.status == Shift.Status.OPEN:
        services.update_sales_so_far(shift)  # assigned pumps: the stretches closed so far; shared pumps wait for the close
    else:
        services.compute_transactions(shift)
        on_shift_closed(shift)
    for close in closes:
        for d in (close.day, close.day + timedelta(days=1)):
            refresh_daily(close.station, d)


def _close_at(reading):
    """The day close this reading was taken at (a checkpoint the close put on a running shift), or None."""
    if reading.kind != KIND.CHECKPOINT:
        return None
    return DayClose.objects.filter(station_id=reading.shift.station_id, closed_at=reading.reading_at).first()


def fix_meter(*, actor, reading, value, reason, request=None):
    """Change a start, handover or end number on any shift, open or closed."""
    reason = _reason(reason)
    value = Decimal(str(value)).quantize(TWO)
    if value < 0:
        raise ValidationError({"reading": "A meter number can't be below 0."})
    old = reading.reading
    if value == old:
        raise ValidationError({"reading": "That is the number already saved."})
    if (close := _close_at(reading)) is not None:
        raise ValidationError({"reading": f"This number was taken at the day close of {close.day:%d %b %Y}. Correct it there, "
                                          "so the close and the shift keep the same number."})
    nozzle, shift = reading.nozzle, reading.shift
    twins = list(PumpMeterReading.objects.filter(shift=shift, nozzle=nozzle, kind=reading.kind)) if reading.kind != KIND.CHECKPOINT else [reading]
    nxt = _next_start(nozzle, reading.reading_at, reading) if reading.kind != KIND.START else None
    carried = nxt if nxt is not None and nxt.reading == old else None
    _check_between(nozzle, value, reading.reading_at, skip=[*twins, *([carried] if carried else [])])

    reading.reading, reading.corrected = value, True
    reading.save(update_fields=["reading", "corrected", "updated_at"])
    if reading.kind != KIND.CHECKPOINT:
        services._mark_differences(shift, nozzle, reading.kind)
        shift.save(update_fields=["flags", "updated_at"])
    closes = _follow_day_closes(nozzle, reading.reading_at, old, value) if reading.kind != KIND.START else []
    _refresh_gap(reading)
    if reading.kind != KIND.START:
        # whoever started from the old closing number now starts from the corrected one; else their gap is new
        if services.carry_to_next_start(user=actor, nozzle=nozzle, old=old, new=value, after=reading.reading_at, request=request) is None:
            _refresh_gap(nxt)
    _rebuild(shift, closes)
    summary = f"{pump_name(nozzle)} {reading.get_kind_display().lower()} number on the shift of {_when(shift.started_at)} " \
              f"changed from {_txt(old)} to {_txt(value)}. Reason: {reason}"
    _log("platform_meter_corrected", actor=actor, obj=reading, request=request, changes={
        "station": shift.station.name, "pump": pump_name(nozzle), "kind": reading.kind, "shift_started_at": shift.started_at.isoformat(),
        "from": _txt(old), "to": _txt(value), "reason": reason, "next_start_followed": carried is not None,
        "day_closes_followed": [c.day.isoformat() for c in closes], "summary": summary})
    return reading


def add_meter(*, actor, shift, nozzle, kind, value, at=None, reason, request=None):
    """Add a start or end number that was never entered for a nozzle on a shift."""
    reason = _reason(reason)
    if kind not in (KIND.START, KIND.END):
        raise ValidationError({"kind": "Add a start or an end number."})
    if nozzle.pump.station_id != shift.station_id:
        raise ValidationError({"nozzle": "That pump is not at this shift's station."})
    value = Decimal(str(value)).quantize(TWO)
    if value < 0:
        raise ValidationError({"reading": "A meter number can't be below 0."})
    name = pump_name(nozzle)
    if PumpMeterReading.objects.filter(shift=shift, nozzle=nozzle, kind=kind).exists():
        raise ValidationError({"kind": f"{name} already has a {kind} number on this shift. Correct that one instead."})
    if kind == KIND.END:
        if shift.status == Shift.Status.OPEN:
            raise ValidationError({"kind": "This shift is still open: the people on it enter the end numbers when they end."})
        if not PumpMeterReading.objects.filter(shift=shift, nozzle=nozzle, kind=KIND.START).exists():
            raise ValidationError({"kind": f"{name} has no start number on this shift. Add the start first."})
    until = shift.ended_at or timezone.now()
    at = at or (shift.started_at if kind == KIND.START else shift.ended_at)
    if not shift.started_at <= at <= until:
        raise ValidationError({"reading_at": f"Choose a time inside the shift: {_when(shift.started_at)} to {_when(until)}."})
    own = PumpMeterReading.objects.filter(shift=shift, nozzle=nozzle)
    if kind == KIND.START and own.filter(reading_at__lt=at).exists():
        raise ValidationError({"reading_at": f"{name} already has a number on this shift before {_when(at)}. The start must come first."})
    if kind == KIND.END and own.filter(reading_at__gt=at).exists():
        raise ValidationError({"reading_at": f"{name} already has a number on this shift after {_when(at)}. The end must come last."})
    _check_between(nozzle, value, at)

    row = PumpMeterReading.objects.create(tenant_id=shift.tenant_id, shift=shift, nozzle=nozzle, kind=kind, reading=value, reading_at=at,
                                          source=SOURCE, recorded_by=None, corrected=True)
    if kind == KIND.START:
        _refresh_gap(row)
    else:
        _refresh_gap(_next_start(nozzle, at, row))
    _rebuild(shift)
    summary = f"{name} {row.get_kind_display().lower()} number {_txt(value)} added to the shift of {_when(shift.started_at)}. Reason: {reason}"
    _log("platform_meter_added", actor=actor, obj=row, request=request, changes={
        "station": shift.station.name, "pump": name, "kind": kind, "shift_started_at": shift.started_at.isoformat(),
        "reading": _txt(value), "at": at.isoformat(), "reason": reason, "summary": summary})
    return row


# ---- dips --------------------------------------------------------------------------------------------------------

def _dip_litres(tank, dip_mm, litres):
    if litres is None and dip_mm is None:
        raise ValidationError({"litres": "Enter the dip height (mm) or the litres."})
    litres = Decimal(str(litres)) if litres is not None else litres_from_dip(tank, dip_mm)
    litres = litres.quantize(THREE)
    if litres < 0 or litres > tank.capacity_litres * Decimal("1.05"):
        raise ValidationError({"litres": f"{litres} L is more than {tank.name} can hold ({tank.capacity_litres} L). Check the number."})
    return litres


def _dip_words(mm, litres):
    return f"{_txt(litres)} L" + (f" ({_txt(mm)} mm)" if mm is not None else "")


def fix_dip(*, actor, dip, dip_mm=None, litres=None, at=None, reason, request=None):
    """Change a dip's height, litres or time. A day close's dip keeps the close's time."""
    from .rollups import on_tank_changed

    reason = _reason(reason)
    tank = dip.tank
    new_litres = _dip_litres(tank, dip_mm, litres)
    at = at or dip.reading_at
    if at != dip.reading_at:
        if dip.day_close_id:
            raise ValidationError({"reading_at": "This dip was taken at a day close: it keeps the close's time."})
        if at > timezone.now():
            raise ValidationError({"reading_at": "A dip can't be in the future."})
    before = {"dip_mm": _txt(dip.dip_mm), "litres": _txt(dip.litres), "at": dip.reading_at.isoformat()}
    if (dip.dip_mm, dip.litres, dip.reading_at) == (dip_mm, new_litres, at):
        raise ValidationError({"litres": "That is the dip already saved."})
    old_words, old_at = _dip_words(dip.dip_mm, dip.litres), dip.reading_at
    dip.dip_mm, dip.litres, dip.reading_at = dip_mm, new_litres, at
    dip.save(update_fields=["dip_mm", "litres", "reading_at", "updated_at"])
    on_tank_changed(tank)
    moved = f", time {_when(old_at)} to {_when(at)}" if at != old_at else ""
    summary = f"{tank.name} dip of {_when(old_at)} changed from {old_words} to {_dip_words(dip_mm, new_litres)}{moved}. Reason: {reason}"
    _log("platform_dip_corrected", actor=actor, obj=dip, request=request, changes={
        "station": tank.station.name, "tank": tank.name, "from": before,
        "to": {"dip_mm": _txt(dip_mm), "litres": _txt(new_litres), "at": at.isoformat()}, "reason": reason, "summary": summary})
    return dip


def add_dip(*, actor, tank, dip_mm=None, litres=None, at, reason, request=None):
    """A dip that was never entered, at a past time."""
    from .rollups import on_tank_changed

    reason = _reason(reason)
    if at is None:
        raise ValidationError({"reading_at": "Enter when the dip was taken."})
    if at > timezone.now():
        raise ValidationError({"reading_at": "A dip can't be in the future."})
    litres = _dip_litres(tank, dip_mm, litres)
    if TankReading.objects.filter(tank=tank, reading_at=at).exists():
        raise ValidationError({"reading_at": f"{tank.name} already has a dip at {_when(at)}. Correct that one instead."})
    row = TankReading.objects.create(tenant_id=tank.tenant_id, tank=tank, dip_mm=dip_mm, litres=litres, reading_at=at, source=SOURCE, recorded_by=None)
    on_tank_changed(tank)
    summary = f"{tank.name} dip of {_dip_words(dip_mm, litres)} added at {_when(at)}. Reason: {reason}"
    _log("platform_dip_added", actor=actor, obj=row, request=request, changes={
        "station": tank.station.name, "tank": tank.name, "dip_mm": _txt(dip_mm), "litres": _txt(litres), "at": at.isoformat(),
        "reason": reason, "summary": summary})
    return row


def remove_dip(*, actor, dip, reason, request=None):
    """Take away a dip entered by mistake. It stays in the database (soft-deleted) and in the audit log."""
    from .rollups import on_tank_changed

    reason = _reason(reason)
    if dip.day_close_id:
        raise ValidationError({"detail": "This dip is part of a day close, which needs every tank's dip. Correct its number instead."})
    dip.delete()
    on_tank_changed(dip.tank)
    summary = f"{dip.tank.name} dip of {_dip_words(dip.dip_mm, dip.litres)} at {_when(dip.reading_at)} removed. Reason: {reason}"
    _log("platform_dip_removed", actor=actor, obj=dip, request=request, changes={
        "station": dip.tank.station.name, "tank": dip.tank.name, "dip_mm": _txt(dip.dip_mm), "litres": _txt(dip.litres),
        "at": dip.reading_at.isoformat(), "reason": reason, "summary": summary})


# ---- what the corrections screen shows ---------------------------------------------------------------------------

MAX_DAYS = 31


def _meter_row(r):
    return {"id": str(r.pk), "reading": _txt(r.reading), "reading_at": r.reading_at, "source": r.source, "corrected": r.corrected,
            "by": r.recorded_by.full_name if r.recorded_by_id else None, "flags": r.flags}


def readings(station, start, end):
    """Every shift, dip and day close at a station that touches [start, end): all numbers, so they can be checked."""
    from apps.stations.models import Nozzle, Tank

    nozzles = list(Nozzle.objects.filter(pump__station=station).select_related("pump", "tank__fuel_type").order_by("pump__name", "number"))
    tanks = list(Tank.objects.filter(station=station).select_related("fuel_type").order_by("name"))
    shifts = list(Shift.objects.filter(station=station, started_at__lt=end).filter(Q(ended_at__gte=start) | Q(ended_at__isnull=True))
                  .prefetch_related("attendants__user").order_by("started_at"))
    by_shift = {}
    for r in (PumpMeterReading.objects.filter(shift__in=shifts).select_related("recorded_by").order_by("reading_at", "created_at")):
        by_shift.setdefault(r.shift_id, []).append(r)
    out_shifts = []
    for s in shifts:
        rows = by_shift.get(s.pk, [])
        out_shifts.append({
            "id": str(s.pk), "started_at": s.started_at, "ended_at": s.ended_at, "status": s.status, "flags": s.flags,
            "people": list(dict.fromkeys(a.user.full_name for a in s.attendants.all())),
            "nozzles": [{
                "nozzle": str(n.pk),
                "start": [_meter_row(r) for r in rows if r.nozzle_id == n.pk and r.kind == KIND.START],
                "checkpoints": [_meter_row(r) for r in rows if r.nozzle_id == n.pk and r.kind == KIND.CHECKPOINT],
                "end": [_meter_row(r) for r in rows if r.nozzle_id == n.pk and r.kind == KIND.END],
            } for n in nozzles],
        })
    dips = TankReading.objects.filter(tank__in=tanks, reading_at__gte=start, reading_at__lt=end).select_related("recorded_by", "day_close").order_by("reading_at")
    closes = DayClose.objects.filter(station=station, closed_at__gte=start, closed_at__lt=end).order_by("closed_at")
    meters = {}
    for m in DayCloseReading.objects.filter(day_close__in=closes):
        meters.setdefault(m.day_close_id, []).append({"nozzle": str(m.nozzle_id), "reading": _txt(m.reading)})
    return {
        "nozzles": [{"id": str(n.pk), "name": pump_name(n), "fuel": n.tank.fuel_type.name} for n in nozzles],
        "tanks": [{"id": str(t.pk), "name": t.name, "fuel": t.fuel_type.name, "capacity_litres": _txt(t.capacity_litres)} for t in tanks],
        "shifts": out_shifts,
        "dips": [{"id": str(d.pk), "tank": str(d.tank_id), "dip_mm": _txt(d.dip_mm), "litres": _txt(d.litres), "reading_at": d.reading_at,
                  "source": d.source, "by": d.recorded_by.full_name if d.recorded_by_id else None,
                  "day_close": d.day_close.day.isoformat() if d.day_close_id else None} for d in dips],
        "day_closes": [{"id": str(c.pk), "day": c.day.isoformat(), "closed_at": c.closed_at, "note": c.note, "meters": meters.get(c.pk, [])} for c in closes],
    }
