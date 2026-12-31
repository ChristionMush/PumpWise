"""Module "second_shift_approval": someone who ended a shift less than 8 hours ago needs a manager's permission to start
another. Off by default."""
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts.models import Role
from apps.core.db import db_context
from apps.operations.models import ShiftAttendant

from .helpers import client_for, make_forecourt, platform_client, two_tenants
from .test_shift_approval import body, end, ended, stage, start


@pytest.fixture
def site():
    """A business with the module on, whose attendant just ended a shift and had it approved."""
    a, b = two_tenants()
    fc = make_forecourt(a["tenant"], price="1.50")
    res = platform_client().patch(f"/api/platform/tenants/{a['tenant'].id}/modules/", {"modules": {"second_shift_approval": True}}, format="json")
    assert res.status_code == 200, res.content
    att, mgr = client_for(a[Role.ATTENDANT]), client_for(a[Role.MANAGER])
    _, end_id = ended(a, fc)
    assert mgr.post(f"/api/shift-ends/{end_id}/approve/").status_code == 200
    return a, b, fc, att, mgr, end_id


def ask(client, end_id, reason="Covering for Tino"):
    return client.post(f"/api/shift-ends/{end_id}/undo/", {"kind": "restart", "reason": reason}, format="json")


def test_a_second_shift_after_a_short_break_waits_until_the_manager_allows_it(site):
    a, b, fc, att, mgr, end_id = site
    refused = start(att, fc, (1100, 5040))
    assert refused.status_code == 400 and "less than 8 hours ago" in str(refused.json())
    now = stage(att)
    assert now["stage"] == "start" and now["again"]["end_id"] == end_id and now["again"]["status"] == ""

    assert ask(att, end_id, reason="").status_code == 400  # say why
    req = ask(att, end_id).json()
    assert ask(att, end_id).json()["id"] == req["id"]  # asking twice is one request
    assert stage(att)["again"]["status"] == "pending"
    assert start(att, fc, (1100, 5040)).status_code == 400  # still waiting

    assert mgr.get("/api/approvals/summary/").json() == {"ends": 0, "undos": 1}  # the menu badge
    card = mgr.get("/api/undo-requests/").json()[0]
    assert card["kind"] == "restart" and card["reason"] == "Covering for Tino"
    assert att.post(f"/api/undo-requests/{req['id']}/allow/").status_code == 403  # never by themselves
    assert client_for(b[Role.MANAGER]).post(f"/api/undo-requests/{req['id']}/allow/").status_code == 404
    assert mgr.post(f"/api/undo-requests/{req['id']}/allow/").status_code == 200

    assert stage(att)["again"]["status"] == "allowed"
    res = start(att, fc, (1100, 5040))
    assert res.status_code == 201, res.content
    log = [r["what"] for r in mgr.get("/api/approvals/log/").json()]
    assert any("to start another shift after a short break" in w and w.startswith("Allowed") for w in log)

    # the permission was for one shift: a third needs its own
    assert end(att, fc, res.json()["id"], readings=(1200, 5080)).status_code == 200
    third = stage(att)["end_id"]
    assert mgr.post(f"/api/shift-ends/{third}/approve/").status_code == 200
    assert start(att, fc, (1200, 5080)).status_code == 400


def test_a_refusal_keeps_them_off_and_they_can_ask_again(site):
    _, _, fc, att, mgr, end_id = site
    req = ask(att, end_id).json()
    assert mgr.post(f"/api/undo-requests/{req['id']}/refuse/", {"note": "Go home and rest"}, format="json").status_code == 200
    again = stage(att)["again"]
    assert again["status"] == "refused" and again["note"] == "Go home and rest"
    assert start(att, fc, (1100, 5040)).status_code == 400
    assert ask(att, end_id).json()["id"] != req["id"]


def ended_ago(a, end_id, **ago):
    then = timezone.now() - timedelta(**ago)
    with db_context(tenant_id=a["tenant"].id):
        ShiftAttendant.objects.filter(pk=end_id).update(joined_at=then - timedelta(hours=11), left_at=then, cash_submitted_at=then)


def test_the_usual_rota_needs_no_permission_and_an_unanswered_request_goes_away(site):
    a, _, fc, att, mgr, end_id = site
    assert ask(att, end_id).status_code == 201
    ended_ago(a, end_id, hours=11)  # a night that ended at 07:00, the next one from 18:00 the same day
    assert "again" not in stage(att)
    assert mgr.get("/api/approvals/summary/").json()["undos"] == 0 and mgr.get("/api/undo-requests/").json() == []
    assert ask(att, end_id).status_code == 400  # nothing to ask for
    assert start(att, fc, (1100, 5040)).status_code == 201


@pytest.mark.parametrize("ago, refused", [({"hours": 7, "minutes": 55}, True), ({"hours": 8, "minutes": 1}, False)])
def test_the_break_is_eight_hours(site, ago, refused):
    a, _, fc, att, _, end_id = site
    ended_ago(a, end_id, **ago)
    assert ("again" in stage(att)) is refused
    assert start(att, fc, (1100, 5040)).status_code == (400 if refused else 201)


def test_a_manager_starting_the_shift_for_them_is_the_permission(site):
    a, _, fc, _, mgr, _ = site
    res = mgr.post("/api/shifts/start/", {**body(fc, (1100, 5040)), "attendants": [str(a[Role.ATTENDANT].pk)]}, format="json")
    assert res.status_code == 201, res.content


def test_a_start_made_offline_is_refused_too(site):
    _, _, fc, att, _, _ = site
    op = {"op_id": "6f0f6a52-0000-4000-8000-000000000001", "kind": "shift_start",
          "payload": {**body(fc, (1100, 5040)), "shift_id": "6f0f6a52-0000-4000-8000-000000000002", "started_at": timezone.now().isoformat()}}
    result = att.post("/api/sync/", {"ops": [op]}, format="json").json()["results"][0]
    assert result["status"] == "rejected" and "less than 8 hours ago" in result["error"]


def test_off_by_default_a_second_shift_starts_as_before():
    a, _ = two_tenants()
    fc = make_forecourt(a["tenant"], price="1.50")
    att, mgr = client_for(a[Role.ATTENDANT]), client_for(a[Role.MANAGER])
    _, end_id = ended(a, fc)
    mgr.post(f"/api/shift-ends/{end_id}/approve/")
    assert "again" not in stage(att)
    assert start(att, fc, (1100, 5040)).status_code == 201
