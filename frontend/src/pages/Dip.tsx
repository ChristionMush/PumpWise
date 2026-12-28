import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, errorMessage } from "../api";
import { useModule } from "../auth";
import { ErrorNote } from "../components";
import { enqueue, uuid } from "../offline";
import { chartOf, litresFromChart, offChart, type Chart } from "../dipChart";
import { loadPrefill, type StationInfo } from "./Shift";

interface CloseCard { id: string; day: string; closed_at: string; closed_by: string | null }
interface CloseStatus {
  station: string; day: string; closed: CloseCard | null; recent: CloseCard[];
  latest: (CloseCard & { dips: { tank: string; dip_mm: string | null; litres: string }[]; meters: { nozzle: string; reading: string }[] }) | null;
}

const dayName = (iso: string) => new Date(`${iso}T12:00:00`).toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });
// PETROL → Petrol, DIESEL → Diesel: the heading of each fuel's pump meters
const fuelName = (code: string) => code.charAt(0) + code.slice(1).toLowerCase();
const time = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

const OffChartNote = () => <span className="warn"> · this height is off the chart</span>;

/** Managers: close the trading day with the day's dip, once a day at the time the business dips (every tank's dip and
 * every pump's meter in one go), record fuel
 * deliveries, and take a spot dip if needed. The day close is what the daily figures and the daily report run on. */
export default function Dip() {
  const [stations, setStations] = useState<StationInfo[]>([]);
  const [stationId, setStationId] = useState("");
  const [status, setStatus] = useState<CloseStatus[]>([]);
  const [dips, setDips] = useState<Record<string, { mm: string; litres: string }>>({});
  const [meters, setMeters] = useState<Record<string, string>>({});
  const [note, setNote] = useState("");
  const [correcting, setCorrecting] = useState(false); // correcting the latest day close (a manager's mistake)
  const [busy, setBusy] = useState(false);
  const [tankId, setTankId] = useState("");
  const [litres, setLitres] = useState("");
  const [dipMm, setDipMm] = useState("");
  const [delivered, setDelivered] = useState({ fuel: "", tank: "", litres: "", supplier: "", note: "", value: "", rate: "" });
  const asksRate = Boolean(useModule("fuel_report")); // the purchase rate per litre instead of the invoice total
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadStatus = () => api<CloseStatus[]>("/api/day-close/").then(setStatus).catch(() => undefined);
  useEffect(() => {
    void loadPrefill().then((s) => { setStations(s); setStationId(s[0]?.id ?? ""); setTankId(s[0]?.tanks?.[0]?.id ?? ""); });
    void loadStatus();
  }, []);
  const station = stations.find((s) => s.id === stationId);
  const stationTanks = station?.tanks ?? [];
  const nozzles = (station?.pumps ?? []).flatMap((p) => p.nozzles.map((n) => ({ ...n, pump: p })));
  const today = status.find((s) => s.station === stationId);
  const tanks = stations.flatMap((s) => (s.tanks ?? []).map((t) => ({ ...t, station: s.name })));
  const tank = tanks.find((t) => t.id === tankId);

  // a tank dipped above or below its chart, with no litres typed: the litres cannot be worked out, so say which tank
  const offChartDip = () => {
    const t = stationTanks.find((t) => offChart(t, dips[t.id]?.mm ?? "") && !dips[t.id]?.litres);
    return t ? `${t.name}: ${dips[t.id].mm} mm is off the dip chart. Check the dip, or enter the litres.` : null;
  };
  const closeDay = async (e: FormEvent) => {
    e.preventDefault();
    if (!station) return;
    // every tank: the dip height in mm first, then the litres (from the chart when the tank has one)
    const latest = today?.latest;
    if (correcting && latest) return correctClose(latest.id);
    const missingDip = stationTanks.filter((t) => !dips[t.id]?.mm || (!dips[t.id]?.litres && !t.has_calibration));
    const missingMeter = nozzles.filter((n) => !meters[n.id]);
    const unread = offChartDip();
    if (unread) return setError(unread);
    if (missingDip.length || missingMeter.length) {
      return setError(`Enter every tank's dip and every pump's meter. Missing: ${[...missingDip.map((t) => t.name), ...missingMeter.map((n) => `${n.pump.name} ${n.label}`)].join(", ")}.`);
    }
    setBusy(true); setError(null); setMsg(null);
    try {
      await api("/api/day-close/", { method: "POST", body: {
        station: station.id, note,
        dips: stationTanks.map((t) => ({ tank: t.id, dip_mm: dips[t.id].mm, ...(dips[t.id].litres ? { litres: dips[t.id].litres } : {}) })),
        meters: nozzles.map((n) => ({ nozzle: n.id, reading: meters[n.id] })),
      } });
      setDips({}); setMeters({}); setNote("");
      setMsg(`${station.name}: the day is closed.`);
      await loadStatus();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  // open the latest close with its numbers filled in, to change only what was wrong
  const startCorrecting = () => {
    const latest = today?.latest;
    if (!latest) return;
    setDips(Object.fromEntries(latest.dips.map((d) => [d.tank, { mm: d.dip_mm ?? "", litres: d.litres }])));
    setMeters(Object.fromEntries(latest.meters.map((m) => [m.nozzle, m.reading])));
    setNote(""); setError(null); setMsg(null); setCorrecting(true);
  };
  const stopCorrecting = () => { setCorrecting(false); setDips({}); setMeters({}); setNote(""); };
  const correctClose = async (id: string) => {
    const noMm = stationTanks.find((t) => dips[t.id]?.litres && !dips[t.id]?.mm);
    if (noMm) return setError(`${noMm.name}: enter the dip height in mm first.`);
    const unread = offChartDip();
    if (unread) return setError(unread);
    setBusy(true); setError(null); setMsg(null);
    try {
      await api(`/api/day-close/${id}/`, { method: "PATCH", body: {
        note,
        dips: stationTanks.filter((t) => dips[t.id]?.mm).map((t) => ({ tank: t.id, dip_mm: dips[t.id].mm, ...(dips[t.id].litres ? { litres: dips[t.id].litres } : {}) })),
        meters: nozzles.filter((n) => meters[n.id]).map((n) => ({ nozzle: n.id, reading: meters[n.id] })),
      } });
      stopCorrecting();
      setMsg(`${station!.name}: the day close is corrected. Its sales, fuel check and report are recalculated, and the correction is in Dip history.`);
      await loadStatus();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const saveDip = async (e: FormEvent) => {
    e.preventDefault();
    if (!dipMm) return setError("Enter the dip height in mm first.");
    if (!litres && !tank?.has_calibration) return setError("This tank has no calibration chart yet. Enter the litres too.");
    if (!litres && offChart(tank, dipMm)) return setError(`${dipMm} mm is off this tank's dip chart. Check the dip, or enter the litres.`);
    // client_id: made on the phone, so a retry can never record the same dip twice (rule 8)
    await enqueue("tank_dip", { client_id: uuid(), tank: tankId, at: new Date().toISOString(), ...(litres ? { litres } : {}), ...(dipMm ? { dip_mm: dipMm } : {}) });
    setLitres(""); setDipMm(""); setError(null); setMsg("Dip saved.");
  };
  // typing the mm reads the litres off that tank's chart; a tank without one keeps the litres typed by hand
  const setTankMm = (t: { id: string; calibration?: Chart }, mm: string) =>
    setDips({ ...dips, [t.id]: { mm, litres: chartOf(t) ? litresFromChart(chartOf(t), mm) : dips[t.id]?.litres ?? "" } });
  const setTankLitres = (id: string, value: string) => setDips({ ...dips, [id]: { mm: dips[id]?.mm ?? "", litres: value } });
  const pickSpotTank = (id: string) => {
    setTankId(id);
    // never carry one tank's litres over to another: read the new tank's chart, or start the litres empty
    setLitres(litresFromChart(chartOf(tanks.find((t) => t.id === id)), dipMm));
  };
  const setSpotMm = (mm: string) => { setDipMm(mm); if (chartOf(tank)) setLitres(litresFromChart(chartOf(tank), mm)); };
  const fuels = [...new Set(tanks.map((t) => t.fuel_code))];
  const fuelTanks = tanks.filter((t) => t.fuel_code === delivered.fuel);
  const deliveryTank = fuelTanks.length === 1 ? fuelTanks[0].id : delivered.tank;
  const deliveryCurrency = stations.find((st) => (st.tanks ?? []).some((t) => t.id === deliveryTank))?.pricing_currency ?? station?.pricing_currency ?? "USD";
  const saveDelivery = async (e: FormEvent) => {
    e.preventDefault();
    if (!delivered.fuel) return setError("Choose the fuel being received.");
    if (!deliveryTank) return setError("Choose the tank the fuel goes into.");
    if (!delivered.litres) return setError("Enter the litres received.");
    if (asksRate && !(Number(delivered.rate) > 0)) return setError("Enter the purchase rate per litre.");
    await enqueue("delivery", { client_id: uuid(), tank: deliveryTank, fuel_code: delivered.fuel, litres: delivered.litres, delivered_at: new Date().toISOString(),
      supplier: delivered.supplier, note_number: delivered.note, ...(asksRate ? { purchase_rate: delivered.rate } : { value: delivered.value || null }) });
    setDelivered({ fuel: "", tank: "", litres: "", supplier: "", note: "", value: "", rate: "" }); setError(null); setMsg("Delivery saved.");
  };

  return (
    <>
      <div className="row between"><h1>Day close, dips and deliveries</h1><Link to="/dip-history">See dip history</Link></div>
      {stations.length > 1 && <label>Station<select value={stationId} onChange={(e) => setStationId(e.target.value)}>{stations.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>}

      <form onSubmit={closeDay} className="card form" aria-label="Close the day">
        <h2>{correcting && today?.latest ? `Correct the day close of ${dayName(today.latest.day)}` : `Close the day${today ? `: ${dayName(today.day)}` : ""}`}</h2>
        {!correcting && today?.closed && <p className="ok-note">Closed at {time(today.closed.closed_at)}{today.closed.closed_by ? ` by ${today.closed.closed_by}` : ""}.</p>}
        {correcting && today?.latest ? (
          <div className="row gap">
            <p className="muted" style={{ flex: "1 1 220px" }}>Closed at {time(today.latest.closed_at)}{today.latest.closed_by ? ` by ${today.latest.closed_by}` : ""}. Change only what was wrong. Each change is recorded in Dip history.</p>
            <button type="button" className="btn" onClick={stopCorrecting}>Cancel</button>
          </div>
        ) : today?.latest && <button type="button" className="btn" onClick={startCorrecting}>Correct the last close ({dayName(today.latest.day)})</button>}
        {(correcting || !today?.closed) && (<>
          {!correcting && <p className="muted">The dip is recorded once a day: pause the pumps, dip every tank and read every pump's meter, then close the day. The day's sales, fuel check and report run from one close to the next.</p>}
          <h3>Tank dips</h3>
          {stationTanks.map((t) => (
            <div key={t.id} className="row gap">
              <strong>{t.name} <span className="muted">· {t.fuel_code}</span></strong>
              <label>Dip (mm)<input inputMode="decimal" value={dips[t.id]?.mm ?? ""} onChange={(e) => setTankMm(t, e.target.value)} /></label>
              <label>{t.has_calibration ? "Litres (from the dip chart)" : "Litres"}{offChart(t, dips[t.id]?.mm ?? "") && <OffChartNote />}<input inputMode="decimal" value={dips[t.id]?.litres ?? ""} onChange={(e) => setTankLitres(t.id, e.target.value)} /></label>
            </div>
          ))}
          <h3>Pump meters</h3>
          {[...new Set(nozzles.map((n) => n.fuel_code))].map((fuel) => (
            <fieldset key={fuel} className="fuel-group" aria-label={`${fuelName(fuel)} pump meters`}>
              <legend>{fuelName(fuel)}</legend>
              {nozzles.filter((n) => n.fuel_code === fuel).map((n) => (
                <label key={n.id}>{n.pump.name} · {n.label}{n.last_reading && !correcting ? <span className="muted"> (last {n.last_reading})</span> : null}
                  <input inputMode="decimal" value={meters[n.id] ?? ""} onChange={(e) => setMeters({ ...meters, [n.id]: e.target.value.replace(",", ".") })} />
                </label>
              ))}
            </fieldset>
          ))}
          <label>{correcting ? "What was wrong (optional)" : "Note (optional)"}<input value={note} onChange={(e) => setNote(e.target.value)} /></label>
          <button className="btn primary" disabled={busy}>{correcting ? "Save the correction" : "Close the day"}</button>
          <p className="muted">Needs signal. Attendants on shift keep working their pumps: their part and their cash are not affected.</p>
        </>)}
        {today && today.recent.length > 0 && (
          <details><summary className="muted">Last closes</summary>
            <ul className="plain">{today.recent.map((c) => <li key={c.id}>{dayName(c.day)}: {time(c.closed_at)}{c.closed_by ? ` · ${c.closed_by}` : ""}</li>)}</ul></details>
        )}
      </form>

      <form onSubmit={saveDelivery} className="card form"><h2>Fuel delivery received</h2>
        <label>Fuel received<select value={delivered.fuel} onChange={(e) => setDelivered({ ...delivered, fuel: e.target.value, tank: "" })}>
          <option value="">Choose the fuel</option>{fuels.map((f) => <option key={f} value={f}>{f}</option>)}</select></label>
        {fuelTanks.length > 1 && (
          <label>Into tank<select value={delivered.tank} onChange={(e) => setDelivered({ ...delivered, tank: e.target.value })}>
            <option value="">Choose the tank</option>{fuelTanks.map((t) => <option key={t.id} value={t.id}>{t.station} · {t.name}</option>)}</select></label>
        )}
        {fuelTanks.length === 1 && <p className="muted">Goes into {fuelTanks[0].station} · {fuelTanks[0].name}.</p>}
        <label>Litres received<input inputMode="decimal" value={delivered.litres} onChange={(e) => setDelivered({ ...delivered, litres: e.target.value })} /></label>
        <label>Supplier<input value={delivered.supplier} onChange={(e) => setDelivered({ ...delivered, supplier: e.target.value })} /></label>
        <label>Delivery note no.<input value={delivered.note} onChange={(e) => setDelivered({ ...delivered, note: e.target.value })} /></label>
        {asksRate ? <RateField currency={deliveryCurrency} rate={delivered.rate} litres={delivered.litres} onChange={(rate) => setDelivered({ ...delivered, rate })} />
          : <label>{`Value (${deliveryCurrency})`}
            <input inputMode="decimal" value={delivered.value} onChange={(e) => setDelivered({ ...delivered, value: e.target.value.replace(",", ".") })} placeholder="Invoice total" /></label>}
        <p className="muted">{`Supplier${asksRate ? "" : ", value"} and note number can be added later if you do not have them yet.`}</p>
        <button className="btn">Save delivery</button></form>

      <PendingDeliveries />

      <details className="card form"><summary><strong>Spot dip</strong> <span className="muted">· a dip outside the day close</span></summary>
        <form onSubmit={saveDip} className="form">
          <label>Tank<select value={tankId} onChange={(e) => pickSpotTank(e.target.value)}>{tanks.map((t) => <option key={t.id} value={t.id}>{t.station} · {t.name} ({t.fuel_code})</option>)}</select></label>
          <label>Dip height (mm)<input inputMode="decimal" value={dipMm} onChange={(e) => setSpotMm(e.target.value)} /></label>
          <label>{tank?.has_calibration ? "Litres (from the dip chart)" : "Litres"}{offChart(tank, dipMm) && <OffChartNote />}<input inputMode="decimal" value={litres} onChange={(e) => setLitres(e.target.value)} /></label>
          <button className="btn">Save dip</button></form>
      </details>
      <ErrorNote message={error} />{msg && <p role="status" className="ok-note">{msg}</p>}
    </>
  );
}

/** What the fuel cost per litre, with the total it makes, so a slip in the decimals shows before it is saved. */
export function RateField({ currency, rate, litres, onChange }: { currency: string; rate: string; litres: string; onChange: (rate: string) => void }) {
  const total = Number(rate) * Number(litres.replace(",", "."));
  return (<>
    <label>{`Purchase rate per litre (${currency})`}
      <input inputMode="decimal" value={rate} onChange={(e) => onChange(e.target.value.replace(",", "."))} placeholder="For example 1.335" /></label>
    {total > 0 && <p className="muted">{`Invoice total: ${currency} ${total.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`}</p>}
  </>);
}

interface PendingDelivery {
  id: string; tank_name: string; station_name: string; delivered_at: string; litres_received: string; supplier: string; note_number: string;
  value: string | null; station_currency: string;
}

/** Deliveries saved without their supplier, value or delivery note number (from an alert, or before the note arrived):
 *  add them here. The litres and time stay as recorded. */
function PendingDeliveries() {
  const [rows, setRows] = useState<PendingDelivery[] | null>(null);
  const asksRate = useModule("fuel_report");
  const load = () => api<PendingDelivery[]>("/api/deliveries/?pending=1").then(setRows).catch(() => setRows([]));
  useEffect(() => { void load(); }, []);
  if (!rows?.length) return null;
  return (
    <section className="card form" aria-label="Deliveries waiting for details">
      <h2>Deliveries waiting for details</h2>
      <p className="muted">{`Add the supplier, ${asksRate ? "purchase rate" : "value"} and delivery note number when you have them.`}</p>
      {rows.map((r) => <PendingRow key={r.id} row={r} saved={load} />)}
    </section>
  );
}

function PendingRow({ row, saved }: { row: PendingDelivery; saved: () => Promise<void> }) {
  const [d, setD] = useState({ supplier: row.supplier, value: row.value ?? "", note: row.note_number, rate: "" });
  const needsRate = Boolean(useModule("fuel_report")) && row.value === null; // one with a value has its rate from it
  const [error, setError] = useState<string | null>(null);
  const save = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    const body = { supplier: d.supplier.trim(), note_number: d.note.trim(), ...(needsRate ? (d.rate ? { purchase_rate: d.rate } : {}) : d.value ? { value: d.value } : {}) };
    try { await api(`/api/deliveries/${row.id}/`, { method: "PATCH", body }); await saved(); } catch (err) { setError(errorMessage(err)); }
  };
  const when = new Date(row.delivered_at).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  return (
    <form onSubmit={save} className="form" aria-label={`Delivery ${row.station_name} ${row.tank_name} ${when}`}>
      <h3>{`${row.station_name} · ${row.tank_name} · ${Number(row.litres_received).toLocaleString()} L · ${when}`}</h3>
      <label>Supplier<input value={d.supplier} placeholder="Pending" onChange={(e) => setD({ ...d, supplier: e.target.value })} /></label>
      {needsRate ? <RateField currency={row.station_currency} rate={d.rate} litres={row.litres_received} onChange={(rate) => setD({ ...d, rate })} />
        : <label>{`Value (${row.station_currency})`}<input inputMode="decimal" value={d.value} placeholder="Pending" onChange={(e) => setD({ ...d, value: e.target.value.replace(",", ".") })} /></label>}
      <label>Delivery note no.<input value={d.note} placeholder="Pending" onChange={(e) => setD({ ...d, note: e.target.value })} /></label>
      <button className="btn">Save details</button>
      <ErrorNote message={error} />
    </form>
  );
}
