"""The Fuel Report (module "fuel_report"): each month's gross profit per station and fuel.

Every delivery is a batch with its own purchase rate, and the oldest fuel sells first: a litre's profit is its selling
price less what its own batch cost. A tank holding fuel bought at two rates sells the older until it is finished, then
the newer. A month's table has one row per delivery, and one per stretch of sales with the same batch and selling price,
so a new row starts when the price changes, when a batch finishes, at a delivery and at a new month.

Months are the station's trading days (tradingday.Calendar), and sales, deliveries and dips are the ones every other
report uses, so the litres and the sales agree with the Sales report. Tanks joined through a nozzle are one stock
(stations/pools.py), as in the fuel check.

The records say what should be in the tank; the dip says what is. At the end of each month the difference becomes a
stock loss (or gain) at what that fuel cost, kept apart from the gross profit, and the next month opens from the dip.

Nothing here is saved: the figures are worked out from the records each time, from the starting month the owner set
(Tank.cost_start_month and cost_start_rate), so a corrected meter, dip or rate shows at once. `walk` does the arithmetic
and touches no database; `fuel_report` gathers the records and shapes the answer.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from django.utils import timezone

from apps.operations import tradingday
from apps.operations.models import Delivery, ShiftAttendant, TankReading, Transaction
from apps.stations.models import Station, Tank
from apps.stations.pools import pools_for
from apps.stations.services import price_at, rate_at

ZERO, Q2, Q3, Q4 = Decimal(0), Decimal("0.01"), Decimal("0.001"), Decimal("0.0001")
HISTORY = 12  # months of profit shown beside the chosen one
LONG_OPEN = timedelta(days=2)  # a part of a shift open this long is holding its sales back


# ---- the arithmetic ----------------------------------------------------------------------------------------------

@dataclass
class Batch:
    """Fuel bought together at one rate (None: not entered yet)."""

    rate: Decimal | None
    bought: Decimal
    at: datetime
    tank: str = ""
    supplier: str = ""
    delivery_id: str | None = None  # None: the fuel already in the tank at the start
    left: Decimal = ZERO
    finished_at: datetime | None = None


@dataclass
class Sale:
    at: datetime
    litres: Decimal
    price: Decimal
    amount: Decimal


@dataclass
class Row:
    kind: str  # "delivery" | "sale" | "stock"
    at: datetime
    until: datetime
    batch: Batch | None = None
    price: Decimal | None = None
    volume: Decimal = ZERO  # litres in (a stock loss is below zero)
    sold: Decimal = ZERO
    amount: Decimal = ZERO  # what the litres sold for
    cost: Decimal | None = ZERO  # what the litres cost; None when a rate is missing
    opening: Decimal = ZERO
    closing: Decimal = ZERO


@dataclass
class Month:
    start: datetime
    end: datetime
    rows: list = field(default_factory=list)
    batches: list = field(default_factory=list)  # (batch, litres left at the end, finished at) for each one held in the month
    opening: Decimal = ZERO
    closing: Decimal = ZERO
    stock_value: Decimal | None = ZERO  # what the fuel left cost; None when a rate is missing
    oversold: Decimal = ZERO  # litres sold beyond what the records had in the tank


def _add(total, litres, rate):
    return None if total is None or rate is None else total + litres * rate


def walk(months, batches, sales, level_at, now):
    """Run the stock through the months. `months`: [(start, end]] in order, one after the other. `batches`: every batch,
    the starting stock first. `sales`: in time order. `level_at(moment)`: litres in the tank by the dips, or None."""
    arriving = sorted(batches, key=lambda b: b.at)
    stock, out, n, s = [], [], 0, 0
    short = ZERO  # sold beyond the records: comes off the next fuel to arrive
    last_rate = None

    def take(litres):
        """Litres out of the oldest batches: [(batch or None, litres, rate)]."""
        nonlocal short, last_rate
        parts = []
        while litres > 0 and stock:
            b = stock[0]
            used = min(litres, b.left)
            b.left -= used
            litres -= used
            last_rate = b.rate
            parts.append((b, used, b.rate))
            if b.left <= 0:
                stock.pop(0)
        if litres > 0:  # the records had less: at the newest rate known, until the next fuel or dip sets it right
            short += litres
            parts.append((None, litres, last_rate))
        return parts

    for start, end in months:
        m = Month(start, end, opening=sum((b.left for b in stock), ZERO) - short)
        held, stretch = list(stock), {}
        while True:
            next_in = arriving[n] if n < len(arriving) and arriving[n].at <= end else None
            next_out = sales[s] if s < len(sales) and sales[s].at <= end else None
            if next_in is None and next_out is None:
                break
            if next_in is not None and (next_out is None or next_in.at <= next_out.at):
                n += 1
                b = next_in
                b.left = b.bought
                covered = min(short, b.left)  # fuel already sold before its delivery was on the records
                b.left -= covered
                short -= covered
                held.append(b)
                if b.left > 0:
                    stock.append(b)
                else:
                    b.finished_at = b.at
                if b.delivery_id is None:
                    m.opening += b.bought  # the starting stock is not a delivery: the first month opens with it
                else:
                    m.rows.append(Row("delivery", b.at, b.at, batch=b, volume=b.bought, cost=None if b.rate is None else ZERO))
                    stretch = {}
                continue
            s += 1
            if next_out.litres <= 0:
                continue
            parts = take(next_out.litres)
            money = next_out.amount
            for i, (b, litres, rate) in enumerate(parts):
                share = money if i == len(parts) - 1 else (next_out.amount * litres / next_out.litres).quantize(Q2)
                money -= share
                if b is not None and b.left <= 0:
                    b.finished_at = next_out.at
                if b is None:
                    m.oversold += litres
                    b = held[-1] if held else None
                key = (id(b), next_out.price)
                row = stretch.get(key)
                if row is None:
                    row = stretch[key] = Row("sale", next_out.at, next_out.at, batch=b, price=next_out.price)
                    m.rows.append(row)
                row.until = next_out.at
                row.sold += litres
                row.amount += share
                row.cost = _add(row.cost, litres, rate)
        if end <= now:
            level = level_at(end)
            book = sum((b.left for b in stock), ZERO) - short
            gap = (level - book).quantize(Q3) if level is not None else ZERO
            if gap < 0:
                row = Row("stock", end, end, volume=gap)
                before = short
                for b, litres, rate in take(-gap):
                    row.cost = _add(row.cost, litres, rate)
                    if b is not None and b.left <= 0:
                        b.finished_at = end
                    row.batch = b
                short = before  # the dip is the level now
                m.rows.append(row)
            elif gap > 0:
                newest = stock[-1] if stock else (held[-1] if held else None)
                rate = newest.rate if newest else last_rate
                row = Row("stock", end, end, batch=newest, volume=gap, cost=_add(ZERO, -gap, rate))
                back = min(short, gap)
                short -= back
                if gap > back:
                    if not stock:
                        newest = Batch(rate, gap - back, end, tank=newest.tank if newest else "", supplier=newest.supplier if newest else "",
                                       delivery_id=newest.delivery_id if newest else None)
                        stock.append(newest)
                    newest.left += gap - back
                m.rows.append(row)
        level = m.opening
        for row in m.rows:
            row.opening = level
            level = row.closing = level + row.volume - row.sold
        m.closing = level
        m.batches = [(b, b.left, b.finished_at) for b in held]
        value = ZERO
        for b in stock:
            value = _add(value, b.left, b.rate)
        m.stock_value = _add(value, -short, last_rate) if short else value
        out.append(m)
    return out


# ---- the records --------------------------------------------------------------------------------------------------

def month_after(m):
    return (m.replace(day=28) + timedelta(days=4)).replace(day=1)


def month_span(m, cal):
    """(start, end] of a month's trading days."""
    return cal.bounds(m)[0], cal.bounds(month_after(m) - timedelta(days=1))[1]


class _Stock:
    """One pool's records from its starting month on: dips, deliveries and sales, all read at once."""

    def __init__(self, pool, sales, deliveries):
        self.pool, self.currency = pool, pool.station.pricing_currency
        self.sales, self.deliveries = sales, deliveries
        self.dips = {t.pk: [] for t in pool.tanks}
        for t, at, litres in TankReading.objects.filter(tank__in=pool.ids).order_by("reading_at").values_list("tank_id", "reading_at", "litres"):
            self.dips[t].append((at, litres))

    def dips_at(self, at):
        """{tank: (when, litres)}: each tank's latest dip up to then, or None if one was never dipped."""
        out = {t: next((d for d in reversed(rows) if d[0] <= at), None) for t, rows in self.dips.items()}
        return None if any(d is None for d in out.values()) else out

    def first_dip(self, start, end):
        firsts = [next((d[0] for d in rows if start < d[0] <= end), None) for rows in self.dips.values()]
        return None if any(f is None for f in firsts) else max(firsts)

    def level_at(self, at):
        """The dips' level, carried to this moment by what was delivered and sold since."""
        dips = self.dips_at(at)
        if dips is None:
            return None
        since = max(d[0] for d in dips.values())
        return (sum((d[1] for d in dips.values()), ZERO) + sum((d.litres_received for d in self.deliveries if since < d.delivered_at <= at), ZERO)
                - sum((t["litres"] for t in self.sales if since < t["occurred_at"] <= at), ZERO))


def _by_pool(station, pools):
    """[(pool, sales, deliveries)]. A sale or delivery goes to the pool its nozzle or tank is in; one whose nozzle or
    tank has been removed or moved since goes to the first pool of its fuel, so the month still adds up."""
    first, by_nozzle, by_tank = {}, {}, {}
    for p in pools:
        first.setdefault(p.fuel_type_id, p)
        by_nozzle.update({n: p for n in p.nozzle_ids})
        by_tank.update({t: p for t in p.ids})
    sales, deliveries = defaultdict(list), defaultdict(list)
    for t in Transaction.objects.filter(station=station).order_by("occurred_at", "pk").values("nozzle_id", "fuel_type_id", "occurred_at", "litres", "price_per_litre", "amount", "currency"):
        p = by_nozzle.get(t["nozzle_id"])
        p = p if p is not None and p.fuel_type_id == t["fuel_type_id"] else first.get(t["fuel_type_id"])
        if p is not None:
            sales[p.pk].append(t)
    for d in Delivery.objects.filter(tank__station=station).select_related("tank").order_by("delivered_at", "pk"):
        p = by_tank.get(d.tank_id) or first.get(d.tank.fuel_type_id)
        if p is not None:
            deliveries[p.pk].append(d)
    return [(p, sales[p.pk], deliveries[p.pk]) for p in pools]


def _started(pool):
    return min((t.cost_start_month for t in pool.tanks if t.cost_start_month), default=None)


def _starting_batches(stock, start, end):
    """What was in the tanks when the report starts, a batch per tank at the owner's starting rate, and when that was:
    the start of the month, or the first dip after it when no dip came before."""
    at = start if stock.dips_at(start) else stock.first_dip(start, end)
    if at is None:
        return [], start, False
    level, dips = max(stock.level_at(at), ZERO), stock.dips_at(at)
    dipped = sum((d[1] for d in dips.values()), ZERO)
    out, left = [], level
    for i, t in enumerate(stock.pool.tanks):
        litres = left if i == len(stock.pool.tanks) - 1 else (level * dips[t.pk][1] / dipped if dipped else level / len(stock.pool.tanks)).quantize(Q3)
        left -= litres
        if litres > 0:
            out.append(Batch(t.cost_start_rate, litres, at, tank=t.name))
    return sorted(out, key=lambda b: b.tank.lower()), at, True


def _held_back(station, end, now):
    """People whose part of a shift is still open though it began before the month ended (or days ago): their sales are
    not in the figures until it is ended."""
    before = end if end <= now else now - LONG_OPEN
    return (ShiftAttendant.objects.filter(shift__station=station, shift__status="open", left_at__isnull=True, cash_submitted_at__isnull=True, approval="",
                                          joined_at__lte=before).select_related("user").order_by("joined_at"))


# ---- the answer -----------------------------------------------------------------------------------------------------

def _s(value, places=Q2):
    return None if value is None else str(value.quantize(places))


def _day(at, cal):
    return cal.day_of(at).isoformat()


def _money(m):
    """A month's totals. Each row is rounded to cents first, so the table adds up to them."""
    sales = [r for r in m.rows if r.kind == "sale"]
    sold, amount = sum((r.sold for r in sales), ZERO), sum((r.amount for r in sales), ZERO)
    known = all(r.cost is not None for r in sales)
    cost = sum((r.cost.quantize(Q2) for r in sales), ZERO) if known else None
    changes = [r for r in m.rows if r.kind == "stock"]
    lost = None if any(r.cost is None for r in changes) else sum((r.cost.quantize(Q2) for r in changes), ZERO)
    return {"bought": sum((r.volume for r in m.rows if r.kind == "delivery"), ZERO), "litres": sold, "sales": amount, "cost": cost,
            "profit": None if cost is None else amount - cost, "stock_litres": m.closing, "stock_value": m.stock_value,
            "stock_change": sum((r.volume for r in changes), ZERO), "stock_loss_value": lost}


def _shown(t):
    margin = None if t["profit"] is None or not t["litres"] else t["profit"] / t["litres"]
    return {**{k: _s(v, Q3 if k in ("bought", "litres", "stock_litres", "stock_change") else Q2) for k, v in t.items()}, "margin": _s(margin, Q4)}


def _row(r, cal, pool):
    rate, price = r.batch.rate if r.batch else None, r.price
    if r.kind == "delivery":
        p = price_at(pool.station_id, pool.fuel_type_id, pool.station.pricing_currency, r.at)
        price = p.price_per_litre if p else None
    sale = r.kind == "sale"
    return {"kind": r.kind, "date": _day(r.at, cal), "until": _day(r.until, cal), "opening": _s(r.opening, Q3), "volume": _s(r.volume, Q3) if r.volume else None,
            "purchase_rate": _s(rate, Q4), "closing": _s(r.closing, Q3), "selling_rate": _s(price, Q4),
            "margin": _s(price - rate, Q4) if sale and rate is not None else None, "sold": _s(r.sold, Q3) if sale else None,
            "sales": _s(r.amount) if sale else None, "profit": _s(r.amount - r.cost.quantize(Q2)) if sale and r.cost is not None else None,
            "stock_loss_value": _s(r.cost) if r.kind == "stock" else None, "supplier": r.batch.supplier if r.batch else ""}


def _convert(amount, currency, to, at):
    if currency == to or not currency:
        return amount
    rate = rate_at(currency, to, at)
    return None if rate is None else amount * rate


def _pool_months(station, pool, sales, deliveries, cal, last, now):
    """[(month, Month)] from the pool's starting month to `last`, with what is wrong with the records it ran on."""
    first = _started(pool)
    if first is None or first > last:
        return None
    stock = _Stock(pool, sales, deliveries)
    names, m = [], first
    while m <= last:
        names.append(m)
        m = month_after(m)
    spans = [month_span(m, cal) for m in names]
    opening, begins, dipped = _starting_batches(stock, *spans[0])
    batches = [*opening, *(Batch(_convert(d.purchase_rate, d.currency, stock.currency, d.delivered_at) if d.purchase_rate is not None else None, d.litres_received, d.delivered_at,
                                 tank=d.tank.name, supplier=d.supplier, delivery_id=str(d.pk))
                           for d in deliveries if begins < d.delivered_at <= spans[-1][1])]
    sold, unpriced = [], []
    for t in sales:
        if not begins < t["occurred_at"] <= spans[-1][1]:
            continue
        amount = _convert(t["amount"], t["currency"], stock.currency, t["occurred_at"])
        price = _convert(t["price_per_litre"], t["currency"], stock.currency, t["occurred_at"])
        if t["litres"] > 0 and not price:
            unpriced.append((t["occurred_at"], t["litres"]))
        sold.append(Sale(t["occurred_at"], t["litres"], price or ZERO, (amount or ZERO).quantize(Q2)))
    months = walk(spans, batches, sold, stock.level_at, now)
    return stock, list(zip(names, months, strict=True)), begins, dipped, unpriced


def _issues(m, now, begins, dipped, unpriced, held_back, cal):
    """What stops the month from being final (blocks: true), and what is only worth knowing."""
    out = []

    def add(kind, text, blocks=True, **extra):
        out.append({"kind": kind, "text": text, "blocks": blocks, **extra})

    if not dipped:
        add("no_dip", "No dip to start from: dip the tank so the fuel already in it can be counted.")
    elif begins > m.start:
        add("starts_late", f"Starts from the first dip, on {cal.day_of(begins):%d %b}. Sales before it are not counted.", blocks=False)
    for b, _, _ in m.batches:
        if b.rate is None:
            when = f"{cal.day_of(b.at):%d %b}"
            if b.delivery_id:
                add("rate", f"Purchase rate missing: {b.bought:,.0f} L into {b.tank} on {when}.", delivery=b.delivery_id)
            else:
                add("start_rate", f"Starting rate missing for the fuel in {b.tank}.")
    if litres := sum((q for at, q in unpriced if m.start < at <= m.end), ZERO):
        add("price", f"{litres:,.0f} L sold with no selling price (or no exchange rate) set.")
    for p in held_back:
        add("open_shift", f"{p.user.full_name}'s shift from {timezone.localtime(p.joined_at):%d %b} is still open: its sales are not in yet.")
    if m.oversold >= 1:
        add("oversold", f"{m.oversold:,.0f} L more sold than the records had in the tank: costed at the newest rate. Check for a delivery not recorded.", blocks=False)
    return out


def _status(statuses):
    """One status for several tanks: the month still running, then anything not final, then final."""
    return next((s for s in ("so_far", "not_final", "final") if s in statuses), None)


def fuel_report(*, station_ids, month, fuel=None):
    """The chosen month per station and fuel (by_station: its totals there, all tanks of that fuel), its
    totals per fuel and currency, each fuel's profit in the months before it, and where each tank's report starts. Fuels are
    never added together. Call inside the tenant's database context."""
    now = timezone.now()
    stations = Station.objects.filter(status="active").order_by("name")
    if station_ids is not None:
        stations = stations.filter(pk__in=station_ids)
    ledgers, setup, totals, history, by_station = [], [], {}, {}, {}
    earliest = month
    for _ in range(HISTORY - 1):
        earliest = (earliest - timedelta(days=1)).replace(day=1)
    for station in stations:
        cal = tradingday.Calendar(station.pk)
        pools = pools_for(Tank.objects.filter(station=station).select_related("fuel_type", "station").order_by("name"))
        held_back = None
        for pool, sales, deliveries in sorted(_by_pool(station, pools), key=lambda x: (x[0].fuel_type.name, x[0].name)):
            if fuel and pool.fuel_type.code != fuel:
                continue
            for t in pool.tanks:
                setup.append({"station": str(station.pk), "station_name": station.name, "tank": str(t.pk), "tank_name": t.name, "fuel": pool.fuel_type.name,
                              "currency": station.pricing_currency, "month": t.cost_start_month.strftime("%Y-%m") if t.cost_start_month else None,
                              "rate": _s(t.cost_start_rate, Q4)})
            ran = _pool_months(station, pool, sales, deliveries, cal, month, now)
            if ran is None:
                continue
            _, months, begins, dipped, unpriced = ran
            currency, code = station.pricing_currency, pool.fuel_type.code
            for name, m in months:
                if name >= earliest:
                    t = _money(m)
                    line = history.setdefault((name, currency), {})
                    line[code] = None if t["profit"] is None or line.get(code, ZERO) is None else line.get(code, ZERO) + t["profit"]
            m = months[-1][1]
            if held_back is None:
                held_back = list(_held_back(station, m.end, now))
            issues = _issues(m, now, begins, dipped, unpriced, held_back, cal)
            money = _money(m)
            here = by_station.setdefault((station.pk, code), {"station": str(station.pk), "station_name": station.name, "fuel": pool.fuel_type.name, "fuel_code": code,
                                                              "currency": currency, "sums": {}})
            for into in (totals.setdefault((currency, code), {}), here["sums"]):
                for k, v in money.items():
                    into[k] = v if k not in into else None if v is None or into[k] is None else into[k] + v
            blocked = any(i["blocks"] for i in issues)
            ledgers.append({
                "station": str(station.pk), "station_name": station.name, "fuel": pool.fuel_type.name, "fuel_code": code, "tank": pool.name, "currency": currency,
                "status": "so_far" if m.end > now else "not_final" if blocked else "final", "issues": issues,
                "opening": _s(m.opening, Q3), "closing": _s(m.closing, Q3), "rows": [_row(r, cal, pool) for r in m.rows], "totals": _shown(money),
                "batches": [{"delivery": b.delivery_id, "date": _day(b.at, cal), "tank": b.tank, "supplier": b.supplier, "rate": _s(b.rate, Q4), "bought": _s(b.bought, Q3),
                             "left": _s(left, Q3), "finished": _day(done, cal) if done and left <= 0 else None} for b, left, done in m.batches],
            })
    return {
        "month": month.strftime("%Y-%m"), "status": _status({g["status"] for g in ledgers}),
        "by_station": [{**{k: v for k, v in s.items() if k != "sums"}, **_shown(s["sums"]),
                        "status": _status({g["status"] for g in ledgers if (g["station"], g["fuel_code"]) == (s["station"], s["fuel_code"])})} for s in by_station.values()],
        "totals": [{"currency": c, "fuel_code": f, **_shown(t)} for (c, f), t in sorted(totals.items())],
        "ledgers": ledgers, "setup": setup,
        "history": [{"month": n.strftime("%Y-%m"), "currency": c, "by_fuel": {f: _s(p) for f, p in sorted(line.items())}}
                    for (n, c), line in sorted(history.items(), key=lambda x: (-x[0][0].toordinal(), x[0][1]))],
    }


def set_start(*, user, month, rates, request=None):
    """The owner says where the report starts: the month, and what the fuel then in each tank cost per litre.
    rates: [(tank, rate)]."""
    from apps.audit import services as audit

    for tank, rate in rates:
        before = {"month": tank.cost_start_month, "rate": tank.cost_start_rate}
        tank.cost_start_month, tank.cost_start_rate = date(month.year, month.month, 1), rate
        tank.save(update_fields=["cost_start_month", "cost_start_rate", "updated_at"])
        audit.log("fuel_report_start_set", actor=user, obj=tank, request=request,
                  changes=audit.diff({k: str(v) if v is not None else None for k, v in before.items()}, {"month": str(tank.cost_start_month), "rate": str(rate)}))
