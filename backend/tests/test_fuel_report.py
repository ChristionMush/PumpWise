"""Module "fuel_report": purchase rates on deliveries, and the owner's monthly gross profit per station and fuel."""
import io
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest
from openpyxl import load_workbook

from apps.accounts.models import Role
from apps.audit.models import AuditLog
from apps.core.db import db_context
from apps.operations import services
from apps.operations.models import Delivery, Shift
from apps.reports.fuel_ledger import Batch, Sale, walk
from apps.stations.services import set_price

from .helpers import at, client_for, dip, make_forecourt, platform_client, run_shift, second_tank, two_tenants

# ---- the arithmetic (no records) ----

NOW = datetime(2027, 1, 1, tzinfo=UTC)
FEB, MAR, APR = (at(2026, 2, 1), at(2026, 3, 1)), (at(2026, 3, 1), at(2026, 4, 1)), (at(2026, 4, 1), at(2026, 5, 1))


def sale(when, litres, price):
    return Sale(when, D(litres), D(price), (D(litres) * D(price)).quantize(D("0.01")))


def batch(rate, litres, when, delivery="d"):
    return Batch(None if rate is None else D(rate), D(litres), when, delivery_id=delivery)


def run(months, batches, sales, level=None, now=NOW):
    return walk(months, batches, sales, (level or (lambda _: None)), now)


def lines(month):
    return [(r.kind, r.batch and r.batch.rate, r.price, r.sold, r.amount - r.cost if r.kind == "sale" else None, r.closing) for r in month.rows]


def test_the_owners_sheet_with_the_old_fuel_at_its_own_rate():
    feb, mar = run([FEB, MAR], [batch("1.30", 333, at(2026, 2, 1), None), batch("1.335", 10008, at(2026, 2, 28))],
                   [sale(at(2026, 3, 1, 12), 4459, "1.53"), sale(at(2026, 3, 4, 12), 873, "1.56")])
    assert (feb.opening, feb.closing, feb.rows[0].opening, feb.rows[0].closing) == (333, 10341, 333, 10341)
    assert lines(mar) == [("sale", D("1.30"), D("1.53"), 333, D("76.59"), 10008), ("sale", D("1.335"), D("1.53"), 4126, D("804.57"), 5882),
                          ("sale", D("1.335"), D("1.56"), 873, D("196.425"), 5009)]
    assert mar.opening == 10341 and mar.stock_value == 5009 * D("1.335")
    assert [(left, done) for _, left, done in mar.batches] == [(0, at(2026, 3, 1, 12)), (5009, None)]


def test_sales_of_one_batch_at_one_price_are_one_row_until_a_delivery():
    (m,) = run([MAR], [batch("1.00", 1000, at(2026, 3, 1), None), batch("1.10", 500, at(2026, 3, 10))],
               [sale(at(2026, 3, 2), 100, "1.50"), sale(at(2026, 3, 3), 200, "1.50"), sale(at(2026, 3, 11), 50, "1.50")])
    assert [(r.kind, r.sold, r.closing) for r in m.rows] == [("sale", 300, 700), ("delivery", 0, 1200), ("sale", 50, 1150)]
    assert m.rows[-1].batch.rate == 1  # the older fuel still sells first


def test_a_dip_below_the_records_is_a_stock_loss_and_the_next_month_opens_from_it():
    mar, apr = run([MAR, APR], [batch("1.00", 1000, at(2026, 3, 1), None)], [sale(at(2026, 3, 2), 100, "1.50"), sale(at(2026, 4, 2), 100, "1.50")],
                   lambda end: D(880) if end == MAR[1] else D(790))
    assert [(r.kind, r.volume, r.cost) for r in mar.rows] == [("sale", 0, 100), ("stock", -20, 20)]
    assert mar.closing == apr.opening == 880
    assert [(r.kind, r.volume, r.cost) for r in apr.rows] == [("sale", 0, 100), ("stock", 10, -10)] and apr.closing == 790 and apr.stock_value == 790


def test_a_month_still_running_has_no_stock_line():
    (m,) = run([MAR], [batch("1.00", 1000, at(2026, 3, 1), None)], [], lambda _: D(5), now=at(2026, 3, 20))
    assert m.rows == [] and m.closing == 1000


def test_a_missing_rate_leaves_the_profit_unknown_only_for_its_own_litres():
    (m,) = run([MAR], [batch("1.00", 100, at(2026, 3, 1), None), batch(None, 500, at(2026, 3, 2))], [sale(at(2026, 3, 3), 150, "1.50")])
    assert [(r.sold, r.cost) for r in m.rows if r.kind == "sale"] == [(100, 100), (50, None)] and m.stock_value is None


def test_fuel_sold_before_its_delivery_was_on_the_records_comes_off_that_delivery():
    (m,) = run([MAR], [batch("1.00", 100, at(2026, 3, 1), None), batch("1.20", 1000, at(2026, 3, 5))], [sale(at(2026, 3, 4), 150, "1.50"), sale(at(2026, 3, 6), 10, "1.50")])
    assert m.oversold == 50 and m.closing == 940 and sum(r.amount for r in m.rows) == 240
    assert m.batches[-1][1] == 940


def test_empty_tank_filled_again_by_a_gain_keeps_the_last_rate():
    mar, apr = run([MAR, APR], [batch("1.00", 100, at(2026, 3, 1), None)], [sale(at(2026, 3, 2), 100, "1.50"), sale(at(2026, 4, 2), 30, "1.50")],
                   lambda end: D(30) if end == MAR[1] else D(0))
    assert mar.closing == 30 and mar.stock_value == 30 and apr.rows[0].cost == 30 and apr.closing == 0


# ---- through the system ----

def switch(tenant, on=True):
    res = platform_client().patch(f"/api/platform/tenants/{tenant.id}/modules/", {"modules": {"fuel_report": on}}, format="json")
    assert res.status_code == 200, res.content


def deliver(a, tank, litres, when, **kw):
    with db_context(tenant_id=a["tenant"].id):
        return services.record_delivery(user=a[Role.MANAGER], tank=tank, litres=D(litres), delivered_at=when, **kw)


@pytest.fixture
def march():
    """The owner's sheet as real records: 333 L on 1 March, 10,008 L delivered, a price change on 4 March."""
    a, b = two_tenants()
    switch(a["tenant"])
    fc = make_forecourt(a["tenant"], price="1.53", nozzles=1)
    dip(a["tenant"], a[Role.OWNER], fc, 333, at(2026, 2, 28, 18))
    a["delivery"] = deliver(a, fc.tank, 10008, at(2026, 3, 1, 5), supplier="Zuva", note_number="Z1", purchase_rate=D("1.335"))
    with db_context(tenant_id=a["tenant"].id):
        set_price(tenant_id=a["tenant"].id, station=fc.station, fuel_type=fc.fuel, currency="USD", price=D("1.56"), effective_from=at(2026, 3, 3, 20))
    run_shift(a["tenant"], a[Role.ATTENDANT], fc, [0], [4459], started_at=at(2026, 3, 1, 6), ended_at=at(2026, 3, 1, 16))
    run_shift(a["tenant"], a[Role.ATTENDANT], fc, [4459], [5332], started_at=at(2026, 3, 4, 6), ended_at=at(2026, 3, 4, 16))
    a["fc"], a["other"] = fc, b
    return a


def start(a, rate="1.30", month="2026-03"):
    return client_for(a[Role.OWNER]).post("/api/reports/fuel/start/", {"month": month, "rates": [{"tank": str(a["fc"].tank.pk), "rate": rate}]}, format="json")


def report(a, **q):
    res = client_for(a[Role.OWNER]).get("/api/reports/fuel/", {"month": "2026-03", **q})
    assert res.status_code == 200, res.content
    return res.json()


def test_the_month_as_the_owner_sees_it(march):
    before = report(march)
    assert before["ledgers"] == [] and before["status"] is None and before["setup"][0]["month"] is None
    assert start(march).status_code == 200
    r = report(march)
    (g,) = r["ledgers"]
    assert (r["status"], g["status"], g["issues"], g["opening"], g["closing"]) == ("final", "final", [], "333.000", "5009.000")
    assert [(x["date"], x["kind"], x["purchase_rate"], x["selling_rate"], x["margin"], x["sold"], x["profit"], x["closing"]) for x in g["rows"]] == [
        ("2026-03-01", "delivery", "1.3350", "1.5300", None, None, None, "10341.000"),
        ("2026-03-01", "sale", "1.3000", "1.5300", "0.2300", "333.000", "76.59", "10008.000"),
        ("2026-03-01", "sale", "1.3350", "1.5300", "0.1950", "4126.000", "804.57", "5882.000"),
        ("2026-03-04", "sale", "1.3350", "1.5600", "0.2250", "873.000", g["rows"][3]["profit"], "5009.000")]
    t = g["totals"]
    assert D(t["profit"]) == sum(D(x["profit"]) for x in g["rows"] if x["profit"]) and abs(D(t["profit"]) - D("1077.585")) < D("0.01")
    assert D(t["sales"]) - D(t["cost"]) == D(t["profit"]) and r["history"][0]["by_fuel"] == {"PETROL": t["profit"]}
    sales = client_for(march[Role.OWNER]).get("/api/reports/daily-sales/", {"date_from": "2026-03-01", "date_to": "2026-03-31"}).json()["totals"]
    assert (sales["litres"], sales["amount_by_currency"]["USD"]) == (t["litres"], t["sales"])  # the same as the Sales report
    assert [(b["rate"], b["left"], b["finished"]) for b in g["batches"]] == [("1.3000", "0.000", "2026-03-01"), ("1.3350", "5009.000", None)]


def test_the_next_month_carries_the_batches_and_opens_from_the_dip(march):
    start(march)
    dip(march["tenant"], march[Role.OWNER], march["fc"], 5000, at(2026, 3, 31, 18))
    assert [(x["kind"], x["volume"], x["stock_loss_value"]) for x in report(march)["ledgers"][0]["rows"]][-1] == ("stock", "-9.000", "12.02")
    run_shift(march["tenant"], march[Role.ATTENDANT], march["fc"], [5332], [5432], started_at=at(2026, 4, 2, 6), ended_at=at(2026, 4, 2, 16))
    r = report(march, month="2026-04")
    assert r["ledgers"][0]["opening"] == "5000.000" and r["ledgers"][0]["totals"]["profit"] == "22.50"
    assert [h["month"] for h in r["history"]] == ["2026-04", "2026-03"]
    assert report(march, month="2026-02")["ledgers"] == []


def test_a_missing_rate_makes_the_month_not_final_until_it_is_entered(march):
    start(march)
    did = str(march["delivery"].pk)
    with db_context(tenant_id=march["tenant"].id):
        Delivery.objects.filter(pk=did).update(purchase_rate=None, value=None)
    g = report(march)["ledgers"][0]
    assert g["status"] == "not_final" and g["totals"]["profit"] is None and g["totals"]["litres"] == "5332.000"
    assert [(i["kind"], i["delivery"]) for i in g["issues"]] == [("rate", did)]
    mgr = client_for(march[Role.MANAGER])
    assert [p["id"] for p in mgr.get("/api/deliveries/", {"pending": 1}).json()] == [did]
    done = mgr.patch(f"/api/deliveries/{did}/", {"purchase_rate": "1.335"}, format="json").json()
    assert (done["purchase_rate"], done["value"], done["currency"], done["details_pending"]) == ("1.3350", "13360.68", "USD", False)
    assert report(march)["status"] == "final"
    # a value on its own (a phone still on the older form) changes neither the rate nor the total worked out from it
    done = mgr.patch(f"/api/deliveries/{did}/", {"value": "14011.20"}, format="json").json()
    assert (done["purchase_rate"], done["value"]) == ("1.3350", "13360.68")


def test_a_value_is_never_taken_for_a_rate_and_the_delivery_waits_for_its_rate(march):
    """PESNAT and Fuel Zone typed the price per litre as the value: 1.79 / 10,044 L made nearly the whole sale a profit."""
    did, mgr = str(march["delivery"].pk), client_for(march[Role.MANAGER])
    with db_context(tenant_id=march["tenant"].id):
        Delivery.objects.filter(pk=did).update(purchase_rate=None, value=D("1.79"))
    pending = lambda: [(p["id"], p["details_pending"]) for p in mgr.get("/api/deliveries/", {"pending": 1}).json()]  # noqa: E731
    assert pending() == [] and mgr.get("/api/deliveries/").json()[0]["details_pending"] is False  # no Fuel report started: left alone
    start(march, month="2026-04")
    assert pending() == []  # from before the report's first month
    start(march)
    g = report(march)["ledgers"][0]
    assert g["status"] == "not_final" and g["totals"]["profit"] is None and [i["kind"] for i in g["issues"]] == ["rate"]
    assert pending() == [(did, True)]
    done = mgr.patch(f"/api/deliveries/{did}/", {"purchase_rate": "1.335"}, format="json").json()
    assert (done["value"], done["details_pending"]) == ("13360.68", False) and pending() == [] and report(march)["status"] == "final"


def test_a_shift_never_ended_keeps_the_month_from_being_final(march):
    start(march)
    with db_context(tenant_id=march["tenant"].id):
        services.start_shift(user=march[Role.ATTENDANT], station=march["fc"].station, started_at=at(2026, 3, 30, 6),
                             readings=[{"nozzle": march["fc"].nozzles[0], "reading": D(5332)}])
        assert Shift.objects.filter(status="open").exists()
    g = report(march)["ledgers"][0]
    assert g["status"] == "not_final" and g["issues"][0]["kind"] == "open_shift" and "Attendant a" in g["issues"][0]["text"]


def test_filters_and_the_excel_file(march):
    diesel = second_tank(march["fc"])
    dip(march["tenant"], march[Role.OWNER], march["fc"], 5009, at(2026, 3, 31, 18))
    with db_context(tenant_id=march["tenant"].id):
        services.record_tank_dip(user=march[Role.OWNER], tank=diesel, litres=D(700), at=at(2026, 2, 28, 18))
    start(march)
    owner = client_for(march[Role.OWNER])
    assert owner.post("/api/reports/fuel/start/", {"month": "2026-03", "rates": [{"tank": str(diesel.pk), "rate": "1.40"}]}, format="json").status_code == 200
    station = str(march["fc"].station.pk)
    assert [g["fuel_code"] for g in report(march, station=station)["ledgers"]] == ["DIESEL", "PETROL"]
    assert [g["fuel_code"] for g in report(march, fuel="petrol")["ledgers"]] == ["PETROL"]
    r = report(march)  # each fuel has its own figures at the station: nothing added across fuels
    assert [(x["station"], x["fuel_code"], x["status"]) for x in r["by_station"]] == [(station, g["fuel_code"], g["status"]) for g in r["ledgers"]]
    assert [{k: x[k] for k in g["totals"]} for x, g in zip(r["by_station"], r["ledgers"], strict=True)] == [g["totals"] for g in r["ledgers"]]
    assert [x["litres"] for x in r["by_station"]] == ["0.000", "5332.000"]
    assert [t["fuel_code"] for t in r["totals"]] == ["DIESEL", "PETROL"]
    res = owner.get("/api/reports/fuel/export/", {"month": "2026-03", "station": station})
    assert res.status_code == 200 and "Fuel report - Main Station - 2026-03.xlsx" in res["Content-Disposition"]
    wb = load_workbook(io.BytesIO(res.content))
    assert wb.sheetnames == ["Summary", "Diesel", "Petrol"]
    summary = [r for r in wb["Summary"].iter_rows(values_only=True)]
    assert [r[2] for r in summary if r[0] == "Total"] == ["Diesel", "Petrol"]  # no line for the fuels together
    assert [c for c in next(r for r in summary if r[0] == "Gross profit by month") if c] == ["Gross profit by month", "Currency", "Diesel", "Petrol"]
    rows = [r for r in wb["Petrol"].iter_rows(values_only=True)]
    head = next(i for i, r in enumerate(rows) if r[0] == "Date")
    assert rows[head][:9] == ("Date", "Opening Balance", "Volume", "Purchase Rate", "Closing Balance", "Selling Rate", "Profit Margin", "Volume Sold", "Gross Profit")
    assert rows[head + 1][1:9] == (333, 10008, 1.335, 10341, 1.53, None, None, None)
    assert rows[head + 3][1:9] == (10008, None, 1.335, 5882, 1.53, 0.195, 4126, 804.57)
    only = load_workbook(io.BytesIO(owner.get("/api/reports/fuel/export/", {"month": "2026-03", "fuel": "DIESEL"}).content))
    assert only.sheetnames == ["Summary", "Diesel"]


def test_only_the_owner_and_only_with_the_module(march):
    start(march)
    for path in ("/api/reports/fuel/", "/api/reports/fuel/export/"):
        for role in (Role.MANAGER, Role.ATTENDANT):
            assert client_for(march[role]).get(path, {"month": "2026-03"}).status_code == 403
        assert client_for(march["other"][Role.OWNER]).get(path, {"month": "2026-03"}).status_code == 403  # no module
    assert client_for(march[Role.MANAGER]).post("/api/reports/fuel/start/", {}, format="json").status_code == 403
    switch(march["other"]["tenant"])
    other = client_for(march["other"][Role.OWNER])
    assert other.get("/api/reports/fuel/", {"month": "2026-03", "station": str(march["fc"].station.pk)}).json()["ledgers"] == []
    assert other.post("/api/reports/fuel/start/", {"month": "2026-03", "rates": [{"tank": str(march["fc"].tank.pk), "rate": "9"}]}, format="json").status_code == 400
    switch(march["tenant"], on=False)
    assert client_for(march[Role.OWNER]).get("/api/reports/fuel/", {"month": "2026-03"}).status_code == 403


def test_bad_requests_say_what_is_wrong(march):
    owner = client_for(march[Role.OWNER])
    for q in ({"month": "March"}, {"month": "2099-01"}, {"month": "2026-03", "station": "nope"}):
        assert owner.get("/api/reports/fuel/", q).status_code == 400, q
    assert start(march, rate="0").status_code == 400 and start(march, month="2099-01").status_code == 400
    assert start(march).status_code == 200
    with db_context(tenant_id=march["tenant"].id):
        assert AuditLog.objects.filter(action="fuel_report_start_set").count() == 1


def test_a_manager_records_the_rate_with_the_delivery_and_a_phone_without_it_is_not_refused(march):
    mgr = client_for(march[Role.MANAGER])
    body = {"tank": str(march["fc"].tank.pk), "litres": "1000", "purchase_rate": "1.41", "delivered_at": "2026-03-10T08:00:00Z"}
    made = mgr.post("/api/deliveries/", body, format="json")
    assert made.status_code == 201 and (made.json()["purchase_rate"], made.json()["value"]) == ("1.4100", "1410.00")
    assert mgr.post("/api/deliveries/", {**body, "purchase_rate": "-1"}, format="json").status_code == 400
    op = {"op_id": str(uuid.uuid4()), "kind": "delivery", "payload": {"client_id": str(uuid.uuid4()), "tank": body["tank"], "litres": "500", "delivered_at": "2026-03-11T08:00:00Z"}}
    res = mgr.post("/api/sync/", {"ops": [op]}, format="json")
    assert res.status_code == 200, res.content
    with db_context(tenant_id=march["tenant"].id):
        assert Delivery.objects.get(litres_received=500).purchase_rate is None


def test_the_missing_delivery_form_takes_the_rate():
    from .test_missing_delivery import missing_delivery

    a, fc, mgr, alert, *_ = missing_delivery()
    form = alert["delivery_form"]
    res = mgr.post(f"/api/alerts/{alert['id']}/record-delivery/", {"tank": form["tank"], "litres": form["litres"], "delivered_at": form["delivered_at"], "purchase_rate": "1.40"}, format="json")
    assert res.status_code == 200, res.content
    with db_context(tenant_id=a["tenant"].id):
        d = Delivery.objects.get()
        assert (d.purchase_rate, d.value) == (D("1.4"), D("8400.00"))


def test_the_current_month_is_so_far(march):
    from django.utils import timezone

    start(march)
    r = report(march, month=(timezone.now() - timedelta(hours=1)).strftime("%Y-%m"))
    assert r["status"] in ("so_far", "final") and r["ledgers"][0]["totals"]["litres"] == "0.000"
