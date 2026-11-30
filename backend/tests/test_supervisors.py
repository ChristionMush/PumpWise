"""Site supervisors (module "site_supervisors"): added by the owner or a manager, each seeing only the screens ticked for them."""
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.accounts.permissions import SCREENS, can
from apps.core.db import db_context
from apps.operations import services
from apps.operations.models import ShiftAttendant
from apps.stations.models import StationAssignment

from .helpers import client_for, make_forecourt, platform_client, run_shift, two_tenants

PW = "Sup3r-secret-pw"


def supervisors_on(tenant, on=True):
    res = platform_client().patch(f"/api/platform/tenants/{tenant.id}/modules/", {"modules": {"site_supervisors": on}}, format="json")
    assert res.status_code == 200, res.content


def add(by, screens, *, phone="+263771230001", role="supervisor"):
    return client_for(by).post("/api/users/", {"full_name": "Sipho Ndlovu", "phone": phone, "role": role, "password": PW, "screens": screens}, format="json")


def supervisor(a, screens, phone="+263771230001"):
    res = add(a[Role.OWNER], screens, phone=phone)
    assert res.status_code == 201, res.content
    with db_context(tenant_id=a["tenant"].id):
        return User.objects.get(pk=res.json()["id"])


@pytest.fixture
def biz():
    a, _ = two_tenants()
    a["fc"] = make_forecourt(a["tenant"])
    supervisors_on(a["tenant"])
    return a


def test_no_supervisors_until_the_business_has_the_module():
    a, _ = two_tenants()
    res = add(a[Role.OWNER], ["alerts"])
    assert res.status_code == 400 and "not switched on" in str(res.json())
    supervisors_on(a["tenant"])
    res = add(a[Role.OWNER], ["reports", "alerts"])
    assert res.status_code == 201, res.content
    assert res.json()["role"] == "supervisor" and res.json()["screens"] == ["reports", "alerts"]  # saved in the screens' own order


def test_screens_are_checked_and_never_kept_for_other_roles(biz):
    assert add(biz[Role.OWNER], ["alerts", "billing"]).status_code == 400
    assert "at least one" in str(add(biz[Role.OWNER], []).json())
    res = add(biz[Role.OWNER], ["alerts"], role="attendant")
    assert res.status_code == 201 and res.json()["screens"] == []


def test_a_supervisor_reaches_only_the_ticked_screens(biz):
    sup = client_for(supervisor(biz, ["alerts"]))
    assert sup.get("/api/alerts/").status_code == 200
    for url in ("/api/dashboard/", "/api/reports/daily-sales/", "/api/reports/daily/", "/api/tank-readings/", "/api/users/",
                "/api/settings/", "/api/subscription/", "/api/audit/", "/api/shift-ends/"):
        assert sup.get(url).status_code == 403, url


def test_today_shows_the_dashboard_without_tank_levels_unless_dips_are_ticked(biz):
    today = client_for(supervisor(biz, ["today"]))
    res = today.get("/api/dashboard/")
    assert res.status_code == 200
    assert "tank_levels" not in res.json()
    assert today.get("/api/reports/daily/").status_code == 200  # the dashboard reads it
    assert today.get("/api/alerts/").status_code == 403
    both = client_for(supervisor(biz, ["today", "dips"], phone="+263771230002"))
    assert both.get("/api/tank-readings/").status_code != 403


def test_expenses_screen_does_not_open_reports(biz):
    sup = supervisor(biz, ["expenses"])
    with db_context(tenant_id=biz["tenant"].id):  # a supervisor's screens are read from their business
        assert can(sup, "see_all_expenses") and not can(sup, "view_reports")
    assert client_for(sup).get("/api/reports/daily-sales/").status_code == 403


def test_switching_the_module_off_closes_every_screen(biz):
    sup = client_for(supervisor(biz, ["today", "alerts"]))
    assert sup.get("/api/alerts/").status_code == 200
    supervisors_on(biz["tenant"], on=False)
    assert sup.get("/api/alerts/").status_code == 403 and sup.get("/api/dashboard/").status_code == 403


def test_owner_only_things_are_not_screens():
    assert {"settings", "billing", "audit", "import", "exports"}.isdisjoint(SCREENS)


def test_a_manager_adds_a_supervisor_at_their_station_and_changes_their_screens(biz):
    with db_context(tenant_id=biz["tenant"].id):
        StationAssignment.objects.create(tenant_id=biz["tenant"].id, user=biz[Role.MANAGER], station=biz["fc"].station)
    mgr = client_for(biz[Role.MANAGER])
    res = add(biz[Role.MANAGER], ["approvals"])
    assert res.status_code == 201, res.content
    sid = res.json()["id"]
    assert res.json()["station_ids"] == [str(biz["fc"].station.id)]
    res = mgr.post(f"/api/users/{sid}/screens/", {"screens": ["approvals", "pumps"]}, format="json")
    assert res.status_code == 200 and res.json()["screens"] == ["approvals", "pumps"]
    assert {s["key"] for s in mgr.get("/api/users/screens/").json()} == set(SCREENS)
    # a supervisor the owner put on every station is not the manager's to change
    everywhere = supervisor(biz, ["alerts"], phone="+263771230009")
    assert mgr.post(f"/api/users/{everywhere.id}/screens/", {"screens": ["today"]}, format="json").status_code == 403
    # and a manager still cannot add a manager
    assert add(biz[Role.MANAGER], [], phone="+263771230010", role="manager").status_code == 403


def test_a_supervisor_with_team_adds_attendants_only(biz):
    sup = supervisor(biz, ["team"])
    assert add(sup, [], phone="+263771230011", role="attendant").status_code == 201
    assert add(sup, ["alerts"], phone="+263771230012").status_code == 403
    assert client_for(sup).post(f"/api/users/{sup.id}/screens/", {"screens": ["team", "today"]}, format="json").status_code == 403


def test_a_supervisor_who_works_a_shift_never_approves_their_own_end(biz):
    sup = supervisor(biz, ["shift", "approvals"])
    now = timezone.now()
    run_shift(biz["tenant"], sup, biz["fc"], (1000, 2000), (1100, 2100), started_at=now - timedelta(hours=8), ended_at=now - timedelta(hours=1),
              cash=[("cash", "USD", 150)], approve=False)
    with db_context(tenant_id=biz["tenant"].id):
        end = ShiftAttendant.objects.get(user=sup)
    res = client_for(sup).post(f"/api/shift-ends/{end.id}/approve/", {"note": "fine"}, format="json")
    assert res.status_code == 403 and "Someone else" in res.json()["detail"]
    assert client_for(biz[Role.MANAGER]).post(f"/api/shift-ends/{end.id}/approve/", {"note": "fine"}, format="json").status_code == 200


def test_without_pumps_a_supervisor_cannot_start_a_shift_for_someone_else(biz):
    sup = supervisor(biz, ["approvals"])
    from rest_framework.exceptions import PermissionDenied

    with db_context(tenant_id=biz["tenant"].id), pytest.raises(PermissionDenied):
        services.start_shift(user=sup, station=biz["fc"].station, attendants=[biz[Role.ATTENDANT]],
                             readings=[{"nozzle": n, "reading": 1000} for n in biz["fc"].nozzles])
    # with Pumps they run shifts for attendants, like a manager
    with db_context(tenant_id=biz["tenant"].id):
        User.objects.filter(pk=sup.pk).update(screens=["approvals", "pumps"])
        sup.refresh_from_db()
        shift = services.start_shift(user=sup, station=biz["fc"].station, attendants=[biz[Role.ATTENDANT]],
                                     readings=[{"nozzle": n, "reading": 1000} for n in biz["fc"].nozzles])
        assert [p.user_id for p in shift.attendants.all()] == [biz[Role.ATTENDANT].id]


def test_a_supervisor_is_not_an_attendant_others_can_name_unless_they_work_shifts(biz):
    plain = supervisor(biz, ["alerts"])
    from rest_framework.exceptions import ValidationError

    with db_context(tenant_id=biz["tenant"].id), pytest.raises(ValidationError):
        services.start_shift(user=biz[Role.MANAGER], station=biz["fc"].station, attendants=[plain],
                             readings=[{"nozzle": n, "reading": 1000} for n in biz["fc"].nozzles])


def test_suspended_business_locks_supervisors_like_managers(biz):
    sup = client_for(supervisor(biz, ["alerts"]))
    platform_client().patch(f"/api/platform/tenants/{biz['tenant'].id}/", {"status": "suspended"}, format="json")
    assert sup.get("/api/alerts/").status_code in (401, 403)
