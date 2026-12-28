"""The Fuel Report as an Excel workbook, for filing: a summary, then one sheet per fuel in the owner's own layout (date,
opening balance, volume, purchase rate, closing balance, selling rate, profit margin, volume sold, gross profit), with a
block per station and tank. The same figures as the screen: it is written from fuel_ledger.fuel_report's answer."""
import io
import re
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from .accounting import HEAD, HEAD_FILL, LOSS_FILL

COLUMNS = ["Date", "Opening Balance", "Volume", "Purchase Rate", "Closing Balance", "Selling Rate", "Profit Margin", "Volume Sold", "Gross Profit", "Note"]
LITRES, RATE, MONEY, DAY = "#,##0.###", "0.0000", "#,##0.00", "dd-mmm-yy"
FORMATS = [DAY, LITRES, LITRES, RATE, LITRES, RATE, RATE, LITRES, MONEY, None]
STATUS = {"final": "Final", "not_final": "Not final", "so_far": "So far (the month is not over)"}
BOLD = Font(bold=True)


def _n(value):
    return None if value is None else float(value)


def _line(ws, values, formats=(), *, bold=False, head=False, fill=None):
    ws.append(values)
    for i, cell in enumerate(ws[ws.max_row]):
        if head:
            cell.font, cell.fill = HEAD, HEAD_FILL
        elif bold:
            cell.font = BOLD
        if fill:
            cell.fill = fill
        if i < len(formats) and formats[i]:
            cell.number_format = formats[i]


def _widths(ws, widths):
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w


def _note(r, currency):
    if r["kind"] == "delivery":
        return f"Delivery{': ' + r['supplier'] if r['supplier'] else ''}"
    if r["kind"] == "stock":
        value = "cost not known" if r["stock_loss_value"] is None else f"{currency} {abs(float(r['stock_loss_value'])):,.2f}"
        return f"Stock {'loss' if float(r['volume']) < 0 else 'gain'} at the month-end dip ({value}), not in gross profit"
    until = "" if r["until"] == r["date"] else f"to {date.fromisoformat(r['until']):%d %b}"
    return until if r["purchase_rate"] is not None else f"{until} purchase rate missing".strip()


def _ledger(ws, g):
    _line(ws, [f"{g['station_name']} · {g['tank']} ({g['currency']}): {STATUS[g['status']]}"], bold=True)
    for issue in g["issues"]:
        _line(ws, [issue["text"]], fill=LOSS_FILL if issue["blocks"] else None)
    _line(ws, COLUMNS, head=True)
    for r in g["rows"]:
        _line(ws, [date.fromisoformat(r["date"]), _n(r["opening"]), _n(r["volume"]), _n(r["purchase_rate"]), _n(r["closing"]), _n(r["selling_rate"]), _n(r["margin"]),
                   _n(r["sold"]), _n(r["profit"]), _note(r, g["currency"])], FORMATS)
    if not g["rows"]:
        _line(ws, ["Nothing sold or delivered."])
    t = g["totals"]
    _line(ws, ["Total", _n(g["opening"]), _n(t["bought"]), None, _n(g["closing"]), None, _n(t["margin"]), _n(t["litres"]), _n(t["profit"]),
               "" if t["profit"] is not None else "Waiting for a purchase rate"], [None, *FORMATS[1:]], bold=True)
    ws.append([])


def _sheet_name(name, used):
    name = re.sub(r"[\[\]:*?/\\]", " ", name).strip()[:28] or "Fuel"
    out, n = name, 2
    while out.lower() in used:
        out, n = f"{name} {n}", n + 1
    used.add(out.lower())
    return out


def build_fuel_export(report, title):
    """The workbook as .xlsx bytes."""
    period = f"{date.fromisoformat(report['month'] + '-01'):%B %Y}"
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    _line(ws, [f"Fuel report: {title}", period], bold=True)
    ws.append([])
    _line(ws, ["Station", "Tank", "Fuel", "Currency", "Bought (L)", "Sold (L)", "Sales", "Cost of fuel sold", "Gross profit", "Margin per litre", "Stock left (L)",
               "Stock value", "Stock loss (+) / gain (-)", "Status"], head=True)
    money = [None, None, None, None, LITRES, LITRES, MONEY, MONEY, MONEY, RATE, LITRES, MONEY, MONEY, None]

    def figures(t):
        return [_n(t[k]) for k in ("bought", "litres", "sales", "cost", "profit", "margin", "stock_litres", "stock_value", "stock_loss_value")]

    for g in report["ledgers"]:
        _line(ws, [g["station_name"], g["tank"], g["fuel"], g["currency"], *figures(g["totals"]), STATUS[g["status"]]], money)
    names = {g["fuel_code"]: g["fuel"] for g in report["ledgers"]}
    for t in report["totals"]:
        if t["fuel_code"] is None:
            _line(ws, ["Total", "", "All fuels", t["currency"], *figures(t), ""], money, bold=True)
        else:
            _line(ws, ["Total", "", names[t["fuel_code"]], t["currency"], *figures(t), ""], money, bold=True)
    if not report["ledgers"]:
        _line(ws, ["The report has not started for this month."])
    ws.append([])
    codes = sorted({c for h in report["history"] for c in h["by_fuel"]})
    _line(ws, ["Gross profit by month", "Currency", *(names.get(c, c.title()) for c in codes), "Total"], head=True)
    for h in report["history"]:
        _line(ws, [date.fromisoformat(h["month"] + "-01"), h["currency"], *(_n(h["by_fuel"].get(c)) for c in codes), _n(h["profit"])],
              ["mmm yyyy", None, *(MONEY for _ in codes), MONEY])
    _widths(ws, [24, 18, 14, 14, 14, 14, 14, 18, 14, 16, 14, 14, 24, 30])

    used = {"summary"}
    for code in dict.fromkeys(g["fuel_code"] for g in report["ledgers"]):
        ws = wb.create_sheet(_sheet_name(names[code], used))
        _line(ws, [f"{names[code]}: {title}, {period}"], bold=True)
        ws.append([])
        for g in report["ledgers"]:
            if g["fuel_code"] == code:
                _ledger(ws, g)
        _widths(ws, [14, 17, 13, 15, 17, 14, 14, 14, 14, 52])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
