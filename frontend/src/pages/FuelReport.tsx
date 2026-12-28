import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Navigate } from "react-router-dom";
import { api, downloadFile, errorMessage } from "../api";
import { useAuth, useModule } from "../auth";
import { ErrorNote } from "../components";

type Num = string | null;
interface Totals { bought: string; litres: string; sales: string; cost: Num; profit: Num; margin: Num; stock_litres: string; stock_value: Num; stock_change: string; stock_loss_value: Num }
interface Row {
  kind: "delivery" | "sale" | "stock"; date: string; until: string; opening: string; volume: Num; purchase_rate: Num; closing: string; selling_rate: Num;
  margin: Num; sold: Num; sales: Num; profit: Num; stock_loss_value: Num; supplier: string;
}
interface Batch { delivery: string | null; date: string; tank: string; supplier: string; rate: Num; bought: string; left: string; finished: string | null }
interface Issue { kind: string; text: string; blocks: boolean; delivery?: string }
interface Ledger {
  station: string; station_name: string; fuel: string; fuel_code: string; tank: string; currency: string; status: Status; issues: Issue[];
  opening: string; closing: string; rows: Row[]; totals: Totals; batches: Batch[];
}
type StationFuel = Totals & { station: string; station_name: string; fuel: string; fuel_code: string; currency: string; status: Status };
type Status = "so_far" | "not_final" | "final";
interface SetupTank { station: string; station_name: string; tank: string; tank_name: string; fuel: string; currency: string; month: string | null; rate: Num }
interface Report {
  month: string; status: Status | null; by_station: StationFuel[]; totals: (Totals & { currency: string; fuel_code: string })[]; ledgers: Ledger[]; setup: SetupTank[];
  history: { month: string; currency: string; by_fuel: Record<string, Num> }[];
}

const STATUS: Record<Status, string> = { so_far: "So far", not_final: "Not final", final: "Final" };
const num = (v: Num, digits: number, least = digits) => (v === null ? "–" : Number(v).toLocaleString(undefined, { minimumFractionDigits: least, maximumFractionDigits: digits }));
const litres = (v: Num) => num(v, 3, 0);
const rate = (v: Num) => num(v, 4, 2);
const money = (v: Num) => num(v, 2);
const day = (iso: string) => new Date(`${iso}T12:00:00`).toLocaleDateString([], { day: "numeric", month: "short" });
const monthName = (m: string) => new Date(`${m}-01T12:00:00`).toLocaleDateString([], { month: "long", year: "numeric" });
const thisMonth = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`; };
const fuelName = (code: string) => code.charAt(0) + code.slice(1).toLowerCase();

/** The owner's Fuel report (module "fuel_report"): the month's gross profit per station and fuel. Each delivery is a batch
 *  with its own purchase rate, the oldest sells first; the server works it all out (backend reports/fuel_ledger.py). */
export default function FuelReport() {
  const { user } = useAuth();
  const on = useModule("fuel_report");
  const [month, setMonth] = useState(thisMonth());
  const [station, setStation] = useState("");
  const [fuel, setFuel] = useState("");
  const [stations, setStations] = useState<{ id: string; name: string }[]>([]);
  const [fuels, setFuels] = useState<{ code: string; name: string }[]>([]);
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const allowed = user?.role === "owner" && Boolean(on);
  const query = `month=${month}${station ? `&station=${station}` : ""}${fuel ? `&fuel=${encodeURIComponent(fuel)}` : ""}`;

  useEffect(() => {
    if (!allowed) return;
    api<{ results: { id: string; name: string }[] }>("/api/stations/").then((r) => setStations(r.results)).catch(() => undefined);
    api<{ results: { code: string; name: string }[] }>("/api/fuel-types/").then((r) => setFuels(r.results)).catch(() => undefined);
  }, [allowed]);

  const load = useCallback(async (still: () => boolean = () => true) => {
    if (!/^\d{4}-\d{2}$/.test(month)) return; // the month box was cleared
    try {
      const r = await api<Report>(`/api/reports/fuel/?${query}`);
      if (still()) { setReport(r); setError(null); }
    } catch (e) {
      if (still()) { setReport(null); setError(errorMessage(e)); }
    }
  }, [month, query]);
  useEffect(() => {
    if (!allowed) return;
    let current = true; // a slower answer for an earlier choice never replaces this one
    setReport(null);
    void load(() => current);
    return () => { current = false; };
  }, [allowed, load]);

  if (!allowed) return <Navigate to="/" replace />;
  const download = async () => {
    setBusy(true); setError(null);
    const where = stations.find((s) => s.id === station)?.name ?? "All stations";
    try { await downloadFile(`/api/reports/fuel/export/?${query}`, `Fuel report - ${where}${fuel ? ` - ${fuelName(fuel)}` : ""} - ${month}.xlsx`); }
    catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  };
  const byFuel = [...new Set(report?.ledgers.map((g) => g.fuel_code))];
  return (
    <>
      <h1>Fuel report</h1>
      <section className="card">
        <div className="filters fuel-filters">
          <label>Month<input type="month" value={month} max={thisMonth()} onChange={(e) => setMonth(e.target.value)} /></label>
          <label>Fuel<select value={fuel} onChange={(e) => setFuel(e.target.value)}><option value="">All fuels</option>
            {fuels.map((f) => <option key={f.code} value={f.code}>{f.name}</option>)}</select></label>
          <label className="station">Station<select value={station} onChange={(e) => setStation(e.target.value)}><option value="">All stations</option>
            {stations.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
        </div>
        <button className="btn" disabled={busy || !report?.ledgers.length} onClick={() => void download()}>{busy ? "Preparing…" : "Download Excel"}</button>
      </section>
      <ErrorNote message={error} />
      {!report && !error && <p className="muted center">Loading…</p>}
      {report && (<>
        {[...new Set(report.by_station.map((t) => t.station))].map((id) => <Summary key={id} fuels={report.by_station.filter((t) => t.station === id)} month={report.month} />)}
        {report.ledgers.length === 0 && <p className="muted center">{report.setup.some((s) => s.month) ? `The report starts after ${monthName(report.month)}.` : "Set where the report starts, below."}</p>}
        {byFuel.map((code) => (
          <section key={code} className="card" aria-label={report.ledgers.find((g) => g.fuel_code === code)!.fuel}>
            <h2>{report.ledgers.find((g) => g.fuel_code === code)!.fuel}</h2>
            {report.totals.filter((t) => t.fuel_code === code).map((t) => (
              <p key={t.currency}><strong>{`${t.currency} ${money(t.profit)}`}</strong> <span className="muted">{`gross profit · ${litres(t.litres)} L sold · ${rate(t.margin)} per litre`}</span></p>
            ))}
            {report.ledgers.filter((g) => g.fuel_code === code).map((g) => <LedgerView key={`${g.station}-${g.tank}`} g={g} reload={load} />)}
          </section>
        ))}
        <History rows={report.history} />
        <Start key={report.setup.map((s) => `${s.tank}${s.month}${s.rate}`).join()} tanks={report.setup} month={month} saved={load} />
      </>)}
    </>
  );
}

/** A station's month, each fuel with its own figures: fuels are never added together here. */
function Summary({ fuels, month }: { fuels: StationFuel[]; month: string }) {
  return (
    <section className="card" aria-label={`Totals ${fuels[0].station_name}`}>
      <h2>{`${fuels[0].station_name} · ${monthName(month)}`}</h2>
      {fuels.map((t) => <FuelSummary key={t.fuel_code} t={t} />)}
    </section>
  );
}

function FuelSummary({ t }: { t: StationFuel }) {
  const change = Number(t.stock_change);
  return (
    <section aria-label={`Totals ${t.station_name} ${t.fuel}`}>
      <div className="row between"><h3>{t.fuel}</h3><strong className={t.status === "not_final" ? "warn" : "muted"}>{STATUS[t.status]}</strong></div>
      <div className="grid">
        <div className="stat"><span className="muted">Gross profit</span><br /><strong>{t.profit === null ? "Not known yet" : `${t.currency} ${money(t.profit)}`}</strong></div>
        <div className="stat"><span className="muted">Litres sold</span><br /><strong>{litres(t.litres)}</strong></div>
      </div>
      <dl>
        <dt>Sales</dt><dd>{`${t.currency} ${money(t.sales)}`}</dd>
        <dt>Cost of fuel sold</dt><dd>{t.cost === null ? "Waiting for a purchase rate" : `${t.currency} ${money(t.cost)}`}</dd>
        <dt>Average margin</dt><dd>{t.margin === null ? "–" : `${t.currency} ${rate(t.margin)} per litre`}</dd>
        <dt>Fuel bought</dt><dd>{`${litres(t.bought)} L`}</dd>
        <dt>Stock left</dt><dd>{`${litres(t.stock_litres)} L${t.stock_value === null ? "" : ` · ${t.currency} ${money(t.stock_value)}`}`}</dd>
        {change !== 0 && <><dt>{change < 0 ? "Stock loss" : "Stock gain"}</dt>
          <dd>{`${litres(String(Math.abs(change)))} L${t.stock_loss_value === null ? "" : ` · ${t.currency} ${money(String(Math.abs(Number(t.stock_loss_value))))}`} at the month-end dip, not in gross profit`}</dd></>}
      </dl>
    </section>
  );
}

const COLUMNS = ["Date", "Opening balance", "Volume", "Purchase rate", "Closing balance", "Selling rate", "Profit margin", "Volume sold", "Gross profit"];

/** A row's figures, after its date. On a phone each row is a card (styles.css, .ledger): every figure carries its column's
 *  name, `lead` goes on top, and the ones with nothing to say are left out. */
function Cells({ values, lead }: { values: string[]; lead: string }) {
  return <>{values.map((v, i) => {
    const label = COLUMNS[i + 1];
    return <td key={label} role="cell" data-label={label} className={v === "" || v === "–" ? "none" : label === lead ? "lead" : undefined}>{v}</td>;
  })}</>;
}

function LedgerView({ g, reload }: { g: Ledger; reload: () => Promise<void> }) {
  return (
    <section aria-label={`${g.station_name} ${g.tank}`}>
      <h3>{`${g.station_name} · ${g.tank}`} <span className={g.status === "not_final" ? "warn" : "muted"}>{`· ${STATUS[g.status]}`}</span></h3>
      {g.issues.length > 0 && <ul className="plain">{g.issues.map((i) => <li key={i.text} className={i.blocks ? "warn" : "muted"}>{i.text}</li>)}</ul>}
      {g.rows.length === 0 ? <p className="muted">{`Nothing sold or delivered. ${litres(g.closing)} L in stock.`}</p> : (
        <table className="table fuel ledger" role="table" aria-label={`Fuel report ${g.station_name} ${g.tank}`}>
          <thead role="rowgroup"><tr role="row">{COLUMNS.map((c) => <th key={c} role="columnheader">{c}</th>)}</tr></thead>
          <tbody role="rowgroup">
            {g.rows.map((r, i) => {
              const sale = r.kind === "sale";
              return (
                <tr key={i} role="row" className={r.kind}>
                  <td role="cell">{day(r.date)}{r.until !== r.date && ` – ${day(r.until)}`}
                    {r.kind === "delivery" && <small>{`Delivery${r.supplier ? ` · ${r.supplier}` : ""}`}</small>}
                    {r.kind === "stock" && <small>{Number(r.volume) < 0 ? "Stock loss at the dip" : "Stock gain at the dip"}</small>}</td>
                  <Cells values={[litres(r.opening), litres(r.volume), rate(r.purchase_rate), litres(r.closing), rate(r.selling_rate), rate(r.margin), litres(r.sold),
                    sale && r.profit === null ? "Not known yet" : money(r.profit)]} lead={sale ? "Gross profit" : "Volume"} />
                </tr>
              );
            })}
          </tbody>
          <tfoot role="rowgroup"><tr role="row"><th role="rowheader">Total</th>
            <Cells values={[litres(g.opening), litres(g.totals.bought), "", litres(g.closing), "", rate(g.totals.margin), litres(g.totals.litres),
              g.totals.profit === null ? "Not known yet" : money(g.totals.profit)]} lead="Gross profit" /></tr></tfoot>
        </table>
      )}
      {g.batches.length > 0 && (
        <details open={g.batches.some((b) => b.rate === null && b.delivery !== null)}><summary>{`Fuel by purchase (${g.batches.length})`}</summary>
          <ul className="plain">{g.batches.map((b, i) => <BatchLine key={b.delivery ?? `start-${i}`} b={b} currency={g.currency} reload={reload} />)}</ul>
        </details>
      )}
    </section>
  );
}

/** One delivery (or the fuel in the tank at the start): what it cost, what is left, and its rate to add or correct. */
function BatchLine({ b, currency, reload }: { b: Batch; currency: string; reload: () => Promise<void> }) {
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState(b.rate ? String(Number(b.rate)) : "");
  const [error, setError] = useState<string | null>(null);
  const save = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    try { await api(`/api/deliveries/${b.delivery}/`, { method: "PATCH", body: { purchase_rate: value } }); setEditing(false); await reload(); } catch (err) { setError(errorMessage(err)); }
  };
  const name = b.delivery ? `${day(b.date)}${b.supplier ? ` · ${b.supplier}` : ""}` : "In the tank at the start";
  return (
    <li>
      <div className="row between"><span><strong>{name}</strong>{` · ${b.tank}`}</span>
        {b.delivery && !editing && <button className="link" onClick={() => setEditing(true)} aria-label={`${b.rate ? "Change" : "Add"} rate ${name}`}>{b.rate ? "Change rate" : "Add rate"}</button>}</div>
      <span className="muted">{`${litres(b.bought)} L at ${b.rate ? `${currency} ${rate(b.rate)}` : "a rate not entered yet"} · ${b.finished ? `finished ${day(b.finished)}` : `${litres(b.left)} L left`}`}</span>
      {editing && (
        <form className="row gap" onSubmit={save}>
          <label>{`Purchase rate per litre (${currency})`}<input inputMode="decimal" value={value} onChange={(e) => setValue(e.target.value.replace(",", "."))} required /></label>
          <button className="btn primary" disabled={!(Number(value) > 0)}>Save rate</button><button type="button" className="btn" onClick={() => setEditing(false)}>Cancel</button>
        </form>
      )}
      <ErrorNote message={error} />
    </li>
  );
}

function History({ rows }: { rows: Report["history"] }) {
  if (!rows.length) return null;
  const codes = [...new Set(rows.flatMap((r) => Object.keys(r.by_fuel)))].sort();
  return (
    <section className="card"><h2>Gross profit by month</h2>
      <table className="table fuel ledger" role="table" aria-label="Gross profit by month">
        <thead role="rowgroup"><tr role="row"><th role="columnheader">Month</th>{codes.map((c) => <th key={c} role="columnheader">{fuelName(c)}</th>)}</tr></thead>
        <tbody role="rowgroup">{rows.map((r) => (
          <tr key={`${r.month}${r.currency}`} role="row"><td role="cell">{monthName(r.month)}</td>{codes.map((c) => (
            <td key={c} role="cell" data-label={fuelName(c)}>{!(c in r.by_fuel) ? "–" : r.by_fuel[c] === null ? "Not known yet" : `${r.currency} ${money(r.by_fuel[c])}`}</td>))}</tr>
        ))}</tbody>
      </table>
    </section>
  );
}

/** Where the report starts: the first month, and what the fuel then in each tank cost per litre. */
function Start({ tanks, month, saved }: { tanks: SetupTank[]; month: string; saved: () => Promise<void> }) {
  const waiting = tanks.some((t) => !t.month);
  const [from, setFrom] = useState(tanks.find((t) => t.month)?.month ?? month);
  const [rates, setRates] = useState<Record<string, string>>(() => Object.fromEntries(tanks.map((t) => [t.tank, t.rate ? String(Number(t.rate)) : ""])));
  const [error, setError] = useState<string | null>(null);
  if (!tanks.length) return null;
  const filled = tanks.filter((t) => Number(rates[t.tank]) > 0);
  const save = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await api("/api/reports/fuel/start/", { method: "POST", body: { month: from, rates: filled.map((t) => ({ tank: t.tank, rate: rates[t.tank] })) } });
      await saved();
    } catch (err) { setError(errorMessage(err)); }
  };
  return (
    <details className="card" open={waiting}><summary><strong>Where the report starts</strong></summary>
      <form className="form" onSubmit={save} aria-label="Where the report starts">
        <p className="muted">The first month to report on, and what the fuel already in each tank at its start cost per litre. Rates after that come from the deliveries.</p>
        <label>First month<input type="month" value={from} max={thisMonth()} onChange={(e) => setFrom(e.target.value)} required /></label>
        {tanks.map((t) => (
          <label key={t.tank}>{`${t.station_name} · ${t.tank_name} · ${t.fuel} (${t.currency} per litre)`}
            <input inputMode="decimal" value={rates[t.tank]} onChange={(e) => setRates({ ...rates, [t.tank]: e.target.value.replace(",", ".") })} /></label>
        ))}
        <button className="btn primary" disabled={!filled.length || !from}>Save the start</button>
        <ErrorNote message={error} />
      </form>
    </details>
  );
}
