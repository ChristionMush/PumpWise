"""Platform support page: what is stuck at a business, never its figures; account fixes; the owner sees every look."""
import json
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from apps.accounts.models import Role, User
from apps.audit.models import AuditLog
from apps.core.db import db_context
from apps.operations import services
from apps.operations.models import Shift, SyncOperation
from apps.tenants.support import scrub

from .helpers import client_for, make_forecourt, make_user, platform_client, run_shift, two_tenants

# Unusual figures, so finding one in a response can only mean it leaked.
START, END, CASH = (48213.70, 59127.40), (48517.25, 59388.90), 777.35


def business_with_trouble():
    """One end waiting for the manager, one open shift, one rejected sync entry."""
    a, b = two_tenants()
    fc = make_forecourt(a["tenant"])
    now = timezone.now()
    run_shift(a["tenant"], a[Role.ATTENDANT], fc, START, END, started_at=now - timedelta(hours=10), ended_at=now - timedelta(hours=3),
              cash=[("cash", "USD", CASH)], approve=False)
    second = make_user(a["tenant"], Role.ATTENDANT, full_name="Tafadzwa Moyo", phone="+263771000001")
    with db_context(tenant_id=a["tenant"].id):
        services.start_shift(user=second, station=fc.station, started_at=now - timedelta(hours=2),
                             readings=[{"nozzle": n, "reading": Decimal(str(r))} for n, r in zip(fc.nozzles, END, strict=False)])
        SyncOperation.objects.create(tenant_id=a["tenant"].id, kind="shift_end", status="rejected", user=second,
                                     result={"error": "End reading 48517.25 is below the start 48600.", "payload": {"reading": "48517.25"}})
    return a, b, fc, second


def test_the_page_shows_what_is_stuck_and_no_figures():
    a, _, fc, second = business_with_trouble()
    res = platform_client().get(f"/api/platform/tenants/{a['tenant'].id}/support/")
    assert res.status_code == 200, res.content
    body = res.json()

    first = next(p for p in body["people"] if p["id"] == str(a[Role.ATTENDANT].id))
    assert first["held"]["state"] == "Waiting for the manager" and first["held"]["station"] == fc.station.name
    me = next(p for p in body["people"] if p["id"] == str(second.id))
    assert me["login"] == "+263771000001" and me["rejected_recently"] == 1 and me["last_sync_at"]

    [shift] = body["open_shifts"]
    assert shift["station"] == fc.station.name and shift["hours_open"] >= 2
    assert [(p["name"], p["state"]) for p in shift["people"]] == [("Tafadzwa Moyo", "On shift")]
    assert [w["state"] for w in body["waiting_ends"]] == ["Waiting for the manager"]
    [problem] = body["sync_problems"]
    assert problem["person"] == "Tafadzwa Moyo" and problem["reason"] == "End reading # is below the start #."

    text = json.dumps(body)
    for figure in ("48213", "59127", "48517", "59388", "48600", "777.35", "payload"):
        assert figure not in text, f"{figure} leaked into the support page"


def test_flags_show_only_their_names():
    a, _, _, _ = business_with_trouble()
    with db_context(tenant_id=a["tenant"].id):
        shift = Shift.objects.get(status="open")
        shift.flags = ["readings_differ", "start_from_last_closing:48517.25", "gap_since_last_shift:abc"]
        shift.save(update_fields=["flags"])
    body = platform_client().get(f"/api/platform/tenants/{a['tenant'].id}/support/").json()
    assert body["open_shifts"][0]["flags"] == ["gap_since_last_shift", "readings_differ", "start_from_last_closing"]


def test_each_look_is_recorded_once_per_half_hour_and_the_owner_sees_it():
    a, _, _, _ = business_with_trouble()
    client = platform_client()
    url = f"/api/platform/tenants/{a['tenant'].id}/support/"
    client.get(url)
    client.get(url)
    with db_context(tenant_id=a["tenant"].id):
        assert AuditLog.objects.filter(action="support_viewed", via_platform=True).count() == 1
    seen = client_for(a[Role.OWNER]).get("/api/support-activity/")
    assert seen.status_code == 200
    assert seen.json()[0]["what"] == "Opened your business's support page" and seen.json()[0]["who"] == "Tendeka & Elichi"
    for role in (Role.MANAGER, Role.ATTENDANT):
        assert client_for(a[role]).get("/api/support-activity/").status_code == 403


def test_support_resets_a_password_and_the_old_sign_in_stops_working():
    a, _, _, second = business_with_trouble()
    phone = client_for(second)
    assert phone.get("/api/auth/me/").status_code == 200
    res = platform_client().post(f"/api/platform/tenants/{a['tenant'].id}/support/users/{second.id}/reset-password/")
    assert res.status_code == 200 and res["Cache-Control"] == "no-store"
    creds = res.json()["credentials"]
    assert creds["login"] == "+263771000001" and len(creds["temporary_password"]) >= 8
    assert phone.get("/api/auth/me/").status_code == 401
    with db_context(tenant_id=a["tenant"].id):
        assert User.objects.get(pk=second.id).must_change_password
    whats = [r["what"] for r in client_for(a[Role.OWNER]).get("/api/support-activity/").json()]
    assert "Gave Tafadzwa Moyo a new temporary password" in whats


def test_support_signs_a_lost_phone_out_everywhere():
    a, _, _, second = business_with_trouble()
    phone = client_for(second)
    res = platform_client().post(f"/api/platform/tenants/{a['tenant'].id}/support/users/{second.id}/sign-out/")
    assert res.status_code == 200 and res.json() == {"signed_out": "Tafadzwa Moyo"}
    assert phone.get("/api/auth/me/").status_code == 401
    whats = [r["what"] for r in client_for(a[Role.OWNER]).get("/api/support-activity/").json()]
    assert "Signed Tafadzwa Moyo out of every phone" in whats


def test_support_cannot_reach_another_business_or_switch_an_account_back_on():
    a, b, _, second = business_with_trouble()
    client = platform_client()
    # b's attendant through a's page
    assert client.post(f"/api/platform/tenants/{a['tenant'].id}/support/users/{b[Role.ATTENDANT].id}/sign-out/").status_code == 404
    assert client.post(f"/api/platform/tenants/{a['tenant'].id}/support/users/not-an-id/sign-out/").status_code == 404
    assert client.post(f"/api/platform/tenants/{a['tenant'].id}/support/users/{second.id}/delete/").status_code == 404
    with db_context(tenant_id=a["tenant"].id):
        User.objects.filter(pk=second.id).update(is_active=False)
    res = client.post(f"/api/platform/tenants/{a['tenant'].id}/support/users/{second.id}/reset-password/")
    assert res.status_code == 400 and "Only the owner" in res.json()["detail"]


def test_scrub_hides_figures_but_keeps_short_numbers():
    assert scrub("Pump 2 reading 1,234.50 is below 12400") == "Pump 2 reading # is below #"
    assert scrub("Shift 07:00 closed") == "Shift 07:00 closed"
    assert scrub(None) == ""
