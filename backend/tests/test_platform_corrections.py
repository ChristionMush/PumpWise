"""Platform staff correct a business's meter and dip readings, add missing and old ones, and import old shifts for it.
Every look and every change is in the business's audit log, and the owner sees what changed and why."""
from datetime import timedelta
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.accounts.models import Role
from apps.audit.models import AuditLog
from apps.core.db import db_context
from apps.operations import dayclose, services
from apps.operations.models import DayCloseReading, PumpMeterReading, Shift, TankReading, Transaction

from .helpers import client_for, dip, make_forecourt, platform_client, run_shift, two_tenants

REASON = "Owner phoned: the book says otherwise"


def _base(tenant):
    return f"/api/platform/tenants/{tenant.id}"


def _two_shifts():
    """Two closed shifts on one forecourt: the second started from the first's end numbers."""
    a, b = two_tenants()
    fc = make_forecourt(a["tenant"], price="2.00")
    day = timezone.localtime(timezone.now() - timedelta(days=3)).replace(hour=6, minute=0, second=0, microsecond=0)
    first = run_shift(a["tenant"], a[Role.ATTENDANT], fc, [1000, 500], [1100, 550], started_at=day, ended_at=day + timedelta(hours=12),
                      cash=[("cash", "USD", 300)])
    second = run_shift(a["tenant"], a[Role.ATTENDANT], fc, [1100, 550], [1300, 600], started_at=day + timedelta(hours=12),
                       ended_at=day + timedelta(hours=24), cash=[("cash", "USD", 500)])
    return a, b, fc, first, second


def _reading(shift, nozzle, kind):
    return PumpMeterReading.objects.get(shift=shift, nozzle=nozzle, kind=kind)


def _litres(shift, nozzle):
    return sum((t.litres for t in Transaction.objects.filter(shift=shift, nozzle=nozzle)), Decimal(0))


def test_only_platform_staff_reach_the_readings():
    a, _, fc, _, _ = _two_shifts()
    for user in (a[Role.OWNER], a[Role.MANAGER], a[Role.ATTENDANT]):
        assert client_for(user).get(f"{_base(a['tenant'])}/readings/").status_code == 403


def test_the_readings_screen_shows_every_number_and_the_look_is_logged_for_the_owner():
    a, _, fc, first, _ = _two_shifts()
    client = platform_client()
    res = client.get(f"{_base(a['tenant'])}/readings/", {"station": str(fc.station.pk)})
    assert res.status_code == 200, res.content
    body = res.json()
    shift = next(s for s in body["shifts"] if s["id"] == str(first.pk))
    nz = next(n for n in shift["nozzles"] if n["nozzle"] == str(fc.nozzles[0].pk))
    assert [r["reading"] for r in nz["start"]] == ["1000"] and [r["reading"] for r in nz["end"]] == ["1100"]
    client.get(f"{_base(a['tenant'])}/readings/")
    with db_context(tenant_id=a["tenant"].id):
        assert AuditLog.objects.filter(action="readings_viewed", via_platform=True).count() == 1
    seen = client_for(a[Role.OWNER]).get("/api/support-activity/").json()
    assert seen[0]["what"] == "Looked at your meter and dip readings"


def test_more_than_31_days_is_refused():
    a, _, _, _, _ = _two_shifts()
    res = platform_client().get(f"{_base(a['tenant'])}/readings/", {"from": "2026-01-01", "to": "2026-03-01"})
    assert res.status_code == 400


def test_correcting_an_end_rebuilds_sales_and_the_next_start_follows():
    a, _, fc, first, second = _two_shifts()
    with db_context(tenant_id=a["tenant"].id):
        end = _reading(first, fc.nozzles[0], "end")
    res = platform_client().patch(f"{_base(a['tenant'])}/readings/meters/{end.pk}/", {"reading": "1150", "reason": REASON}, format="json")
    assert res.status_code == 200, res.content
    with db_context(tenant_id=a["tenant"].id):
        end.refresh_from_db()
        assert end.reading == Decimal("1150.00") and end.corrected
        assert _litres(first, fc.nozzles[0]) == Decimal(150)  # 1000 to 1150
        assert _reading(second, fc.nozzles[0], "start").reading == Decimal("1150.00")  # started from that number
        assert _litres(second, fc.nozzles[0]) == Decimal(150)  # 1150 to 1300
        log = AuditLog.objects.get(action="platform_meter_corrected")
        assert log.via_platform and log.changes["from"] == "1100" and log.changes["to"] == "1150" and log.changes["reason"] == REASON
        assert AuditLog.objects.get(action="start_reading_carried").via_platform
    seen = client_for(a[Role.OWNER]).get("/api/support-activity/").json()
    fixed = next(r for r in seen if r["what"] == "Corrected a meter reading")
    assert "from 1100 to 1150" in fixed["detail"] and REASON in fixed["detail"]


def test_a_number_out_of_order_is_refused_and_a_reason_is_needed():
    a, _, fc, first, second = _two_shifts()
    with db_context(tenant_id=a["tenant"].id):
        start = _reading(second, fc.nozzles[0], "start")
        end = _reading(second, fc.nozzles[0], "end")
    client = platform_client()
    url = f"{_base(a['tenant'])}/readings/meters/{end.pk}/"
    res = client.patch(url, {"reading": "1050", "reason": REASON}, format="json")  # below its start, 1100
    assert res.status_code == 400 and "below the number before it, 1100.00" in res.json()["reading"]
    assert client.patch(url, {"reading": "1250"}, format="json").status_code == 400  # no reason
    # a start above its own end
    res = client.patch(f"{_base(a['tenant'])}/readings/meters/{start.pk}/", {"reading": "1400", "reason": REASON}, format="json")
    assert res.status_code == 400 and "above the number after it" in res.json()["reading"]
    with db_context(tenant_id=a["tenant"].id):
        assert not AuditLog.objects.filter(action="platform_meter_corrected").exists()


def test_correcting_a_start_flags_a_gap_from_the_last_closing_number_and_clears_it_again():
    a, _, fc, _, second = _two_shifts()
    with db_context(tenant_id=a["tenant"].id):
        start = _reading(second, fc.nozzles[1], "start")
    client = platform_client()
    url = f"{_base(a['tenant'])}/readings/meters/{start.pk}/"
    assert client.patch(url, {"reading": "560", "reason": REASON}, format="json").status_code == 200
    with db_context(tenant_id=a["tenant"].id):
        start.refresh_from_db()
        assert "gap_since_last_shift:10.00" in start.flags
        assert f"gap_since_last_shift:{fc.nozzles[1].pk}" in Shift.objects.get(pk=second.pk).flags
        assert _litres(second, fc.nozzles[1]) == Decimal(40)
    assert client.patch(url, {"reading": "550", "reason": REASON}, format="json").status_code == 200
    with db_context(tenant_id=a["tenant"].id):
        start.refresh_from_db()
        assert not any(f.startswith("gap_since_last_shift") for f in start.flags)
        assert not any(f.startswith("gap_since_last_shift") for f in Shift.objects.get(pk=second.pk).flags)


def test_adding_a_missing_end_builds_the_sales():
    a, _, fc, first, _ = _two_shifts()
    with db_context(tenant_id=a["tenant"].id):  # the end of nozzle 2 was never entered
        PumpMeterReading.objects.filter(shift=first, nozzle=fc.nozzles[1], kind="end").update(deleted_at=timezone.now())
        services.compute_transactions(first)
        assert f"missing_end:{fc.nozzles[1].pk}" in Shift.objects.get(pk=first.pk).flags
    client = platform_client()
    url = f"{_base(a['tenant'])}/readings/meters/"
    body = {"shift": str(first.pk), "nozzle": str(fc.nozzles[1].pk), "kind": "end", "reading": "550", "reason": REASON}
    res = client.post(url, body, format="json")
    assert res.status_code == 201, res.content
    with db_context(tenant_id=a["tenant"].id):
        row = PumpMeterReading.objects.get(pk=res.json()["id"])
        assert row.source == "platform" and row.recorded_by_id is None and row.reading_at == first.ended_at
        assert _litres(first, fc.nozzles[1]) == Decimal(50)
        assert not any(f.startswith("missing_end") for f in Shift.objects.get(pk=first.pk).flags)
        assert AuditLog.objects.get(action="platform_meter_added").via_platform
    again = client.post(url, body, format="json")  # it is there now: correct it instead
    assert again.status_code == 400 and "already has a end number" in again.json()["kind"]


def test_an_end_is_not_added_to_an_open_shift():
    a, _, fc, _, _ = _two_shifts()
    with db_context(tenant_id=a["tenant"].id):
        shift = services.start_shift(user=a[Role.ATTENDANT], station=fc.station, started_at=timezone.now() - timedelta(hours=1),
                                     readings=[{"nozzle": fc.nozzles[0], "reading": Decimal(1300)}])
    res = platform_client().post(f"{_base(a['tenant'])}/readings/meters/", {"shift": str(shift.pk), "nozzle": str(fc.nozzles[0].pk), "kind": "end",
                                                                           "reading": "1350", "reason": REASON}, format="json")
    assert res.status_code == 400 and "still open" in res.json()["kind"]


def test_dips_are_added_corrected_and_removed():
    a, _, fc, _, _ = _two_shifts()
    client = platform_client()
    base = f"{_base(a['tenant'])}/readings/dips/"
    when = timezone.localtime(timezone.now() - timedelta(days=5)).replace(hour=7, minute=0, second=0, microsecond=0)
    res = client.post(base, {"tank": str(fc.tank.pk), "dip_mm": "500", "reading_at": when.strftime("%Y-%m-%dT%H:%M"), "reason": REASON}, format="json")
    assert res.status_code == 201, res.content
    dip_id = res.json()["id"]
    with db_context(tenant_id=a["tenant"].id):
        row = TankReading.objects.get(pk=dip_id)
        assert row.litres == Decimal(5000) and row.reading_at == when and row.source == "platform"  # from the tank's chart
    assert client.post(base, {"tank": str(fc.tank.pk), "litres": "20000", "reading_at": when.isoformat(), "reason": REASON}, format="json").status_code == 400
    res = client.patch(f"{base}{dip_id}/", {"dip_mm": "1000", "reason": REASON}, format="json")
    assert res.status_code == 200, res.content
    with db_context(tenant_id=a["tenant"].id):
        assert TankReading.objects.get(pk=dip_id).litres == Decimal(10000)
    assert client.post(f"{base}{dip_id}/remove/", {"reason": REASON}, format="json").status_code == 204
    with db_context(tenant_id=a["tenant"].id):
        assert not TankReading.objects.filter(pk=dip_id).exists() and TankReading.all_objects.filter(pk=dip_id).exists()
        assert [r.action for r in AuditLog.objects.filter(action__startswith="platform_dip").order_by("created_at")] == [
            "platform_dip_added", "platform_dip_corrected", "platform_dip_removed"]


def _close(a, fc, days_ago, litres, readings):
    at = timezone.localtime(timezone.now() - timedelta(days=days_ago)).replace(hour=21, minute=0, second=0, microsecond=0)
    with db_context(tenant_id=a["tenant"].id):
        return dayclose.close_day(user=a[Role.MANAGER], station=fc.station, dips=[{"tank": fc.tank, "litres": Decimal(litres)}], at=at,
                                  meters=[{"nozzle": n, "reading": Decimal(r)} for n, r in zip(fc.nozzles, readings, strict=True)])


def test_any_days_close_is_corrected_not_only_the_latest_and_its_dip_cannot_be_removed():
    a, _, fc, _, _ = _two_shifts()
    older = _close(a, fc, 2, 6000, [1300, 600])
    _close(a, fc, 1, 5800, [1300, 600])
    client = platform_client()
    url = f"{_base(a['tenant'])}/readings/day-closes/{older.pk}/"
    assert client.patch(url, {"meters": [{"nozzle": str(fc.nozzles[0].pk), "reading": "1310"}]}, format="json").status_code == 400  # no reason
    res = client.patch(url, {"meters": [{"nozzle": str(fc.nozzles[0].pk), "reading": "1300"}], "dips": [{"tank": str(fc.tank.pk), "litres": "6100"}],
                             "reason": REASON}, format="json")
    assert res.status_code == 200, res.content
    with db_context(tenant_id=a["tenant"].id):
        close_dip = TankReading.objects.get(day_close=older)
        assert close_dip.litres == Decimal(6100)
        log = AuditLog.objects.get(action="platform_day_close_corrected")
        assert log.via_platform and log.changes["reason"] == REASON and "Tank 1 6000 to 6100 L" in log.changes["summary"]
    res = client.post(f"{_base(a['tenant'])}/readings/dips/{close_dip.pk}/remove/", {"reason": REASON}, format="json")
    assert res.status_code == 400 and "day close" in res.json()["detail"]


def test_fixing_an_end_a_shift_change_close_copied_corrects_the_close_too():
    a, _, fc, _, second = _two_shifts()
    with db_context(tenant_id=a["tenant"].id):
        end = _reading(second, fc.nozzles[0], "end")
    close = _close(a, fc, 1, 5000, [1300, 600])  # took 1300, the end's number
    assert platform_client().patch(f"{_base(a['tenant'])}/readings/meters/{end.pk}/", {"reading": "1290", "reason": REASON}, format="json").status_code == 200
    with db_context(tenant_id=a["tenant"].id):
        assert DayCloseReading.objects.get(day_close=close, nozzle=fc.nozzles[0]).reading == Decimal("1290.00")


def test_another_business_readings_are_not_found():
    a, b, fc, first, _ = _two_shifts()
    with db_context(tenant_id=a["tenant"].id):
        end = _reading(first, fc.nozzles[0], "end")
    fcb = make_forecourt(b["tenant"])
    dip(b["tenant"], b[Role.MANAGER], fcb, 4000, timezone.now() - timedelta(hours=1))
    res = platform_client().patch(f"{_base(b['tenant'])}/readings/meters/{end.pk}/", {"reading": "1150", "reason": REASON}, format="json")
    assert res.status_code == 404
    with db_context(tenant_id=a["tenant"].id):
        end.refresh_from_db()
        assert end.reading == Decimal("1100.00")


def test_old_shifts_are_imported_for_the_business_with_a_reason():
    a, _, fc, _, _ = _two_shifts()
    day = (timezone.localdate() - timedelta(days=20)).strftime("%d/%m/%Y")
    who = a[Role.ATTENDANT].full_name
    meters = ("station,date,start_time,end_time,attendants,pump,nozzle,opening_meter,closing_meter\n"
              f"{fc.station.name},{day},06:00,18:00,{who},Pump 1,1,100,200\n"
              f"{fc.station.name},{day},06:00,18:00,{who},Pump 1,2,50,60\n")
    client = platform_client()
    url = f"{_base(a['tenant'])}/import/"

    def send(**extra):
        return client.post(url, {"meters": SimpleUploadedFile("old.csv", meters.encode(), "text/csv"), **extra}, format="multipart")

    preview = send()
    assert preview.status_code == 200 and preview.json()["shifts"] == 1 and preview.json()["saved"] is False
    assert send(commit="true").status_code == 400  # a reason is needed to save
    saved = send(commit="true", reason=REASON)
    assert saved.status_code == 201, saved.content
    with db_context(tenant_id=a["tenant"].id):
        shift = Shift.objects.get(notes__contains="old.csv")
        assert shift.closed_by_id is None and "support" in shift.notes
        rows = PumpMeterReading.objects.filter(shift=shift)
        assert {r.source for r in rows} == {"platform"} and {r.recorded_by_id for r in rows} == {None}
        assert AuditLog.objects.get(action="platform_shifts_imported").via_platform
    assert client.get(f"{url}template/").status_code == 200
