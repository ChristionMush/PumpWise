import { type FormEvent, useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, errorMessage } from "../api";
import { ErrorNote } from "../components";
import { ImportShifts } from "./Import";

interface MeterRow { id: string; reading: string; reading_at: string; source: string; corrected: boolean; by: string | null; flags: string[] }
interface ShiftNozzle { nozzle: string; start: MeterRow[]; checkpoints: MeterRow[]; end: MeterRow[] }
interface ShiftRow { id: string; started_at: string; ended_at: string | null; status: string; flags: string[]; people: string[]; nozzles: ShiftNozzle[] }
interface Dip { id: string; tank: string; dip_mm: string | null; litres: string; reading_at: string; source: string; by: string | null; day_close: string | null }
interface Close { id: string; day: string; closed_at: string; note: string; meters: { nozzle: string; reading: string }[] }
interface Data {
  tenant: { id: string; name: string };
  stations: { id: string; name: string }[];
  station: string | null; from: string; to: string;
  nozzles: { id: string; name: string; fuel: string }[];
  tanks: { id: string; name: string; fuel: string; capacity_litres: string }[];
  shifts: ShiftRow[]; dips: Dip[]; day_closes: Close[];
}

/** What is being changed, shown as a small form where it was clicked. */
type Edit =
  | { type: "meter-fix"; row: MeterRow; label: string; shift: string }
  | { type: "meter-add"; shift: ShiftRow; nozzle: string; kind: "start" | "end"; label: string }
  | { type: "dip-fix"; dip: Dip }
  | { type: "dip-add" }
  | { type: "close-fix"; close: Close };

const TZ = "Africa/Harare"; // the businesses' time: what the server takes a time without a zone to be
const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString([], { timeZone: TZ, dateStyle: "medium", timeStyle: "short" }) : "—");
const toInput = (iso: string) => new Date(iso).toLocaleString("sv-SE", { timeZone: TZ }).slice(0, 16).replace(" ", "T");
const daysAgo = (n: number) => new Date(Date.now() - n * 864e5).toLocaleDateString("sv-SE", { timeZone: TZ });
const who = (r: { source: string; by: string | null }) => (r.source === "platform" ? "Platform" : r.by ?? (r.source === "import" ? "Import" : "Someone"));

/** Platform staff: check and correct a business's meter and dip numbers, add missing or old ones, import old shifts.
 *  Unlike the support page this shows the business's numbers, so each look and each change (with its reason) is in
 *  the owner's support activity. */
export default function PlatformReadings() {
  const { id } = useParams();
  const base = `/api/platform/tenants/${id}`;
  const [station, setStation] = useState("");
  const [from, setFrom] = useState(daysAgo(6));
  const [to, setTo] = useState(daysAgo(0));
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [edit, setEdit] = useState<Edit | null>(null);

  const load = useCallback(async () => {
    setError(null);
    const q = new URLSearchParams({ from, to, ...(station ? { station } : {}) });
    try {
      const d = await api<Data>(`${base}/readings/?${q}`);
      setData(d);
      if (!station && d.station) setStation(d.station);
    } catch (e) { setError(errorMessage(e)); }
  }, [base, from, to, station]);
  useEffect(() => { void load(); }, [load]);

  const saved = async (message: string) => { setEdit(null); setNotice(message); await load(); };

  if (!data) return error ? <ErrorNote message={error} /> : <p className="muted center">Loading…</p>;
  const nozzleName = (nid: string) => data.nozzles.find((n) => n.id === nid)?.name ?? "Pump";
  const tankName = (tid: string) => data.tanks.find((t) => t.id === tid)?.name ?? "Tank";
  const editor = (key: string) => edit && editKey(edit) === key && (
    <Editor edit={edit} base={base} data={data} onCancel={() => setEdit(null)} onSaved={saved} />
  );

  return (
    <>
      <p><Link to={`/platform/tenants/${id}`}>← {data.tenant.name}</Link></p>
      <h1>Meter and dip readings</h1>
      <p className="muted">Correct a wrong number, add one that was never entered, or bring in old shifts. Sales, the cash check, the next
        person's start, day closes and tank levels are worked out again. The owner sees that you looked, and every change with its reason.</p>
      <ErrorNote message={error} />
      {notice && <p role="status" className="ok-note">{notice}</p>}

      <section className="card form">
        <div className="row gap">
          <label>Station
            <select value={station} onChange={(e) => setStation(e.target.value)}>
              {data.stations.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
            </select>
          </label>
          <label>From<input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
          <label>To<input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></label>
        </div>
        <p className="muted">Up to 31 days at a time. Times are Zimbabwe time.</p>
      </section>

      {data.station && <>
        <section className="card">
          <h2>Shifts ({data.shifts.length})</h2>
          {data.shifts.length === 0 && <p className="muted">No shift in these days.</p>}
          {data.shifts.map((s) => (
            <div key={s.id} className="card">
              <div className="row between">
                <strong>{when(s.started_at)} to {s.ended_at ? when(s.ended_at) : "now"}</strong>
                <span className="muted">{s.status}{s.people.length ? ` · ${s.people.join(", ")}` : ""}</span>
              </div>
              {s.flags.length > 0 && <p className="muted">Flags: {s.flags.map((f) => f.split(":")[0].replace(/_/g, " ")).join(", ")}</p>}
              <table className="report table">
                <thead><tr><th>Pump</th><th>Start</th><th>Handovers</th><th>End</th></tr></thead>
                <tbody>
                  {s.nozzles.map((n) => {
                    const used = n.start.length + n.checkpoints.length + n.end.length > 0;
                    const label = nozzleName(n.nozzle);
                    const cell = (rows: MeterRow[], kind: "start" | "end") => rows.length ? rows.map((r) => (
                      <MeterCell key={r.id} row={r} onEdit={() => { setNotice(null); setEdit({ type: "meter-fix", row: r, label: `${label} ${kind}`, shift: s.id }); }} />
                    )) : (kind === "start" || n.start.length > 0) && !(kind === "end" && s.status === "open")
                      ? <button className="btn" onClick={() => { setNotice(null); setEdit({ type: "meter-add", shift: s, nozzle: n.nozzle, kind, label: `${label} ${kind}` }); }}>
                          {kind === "end" ? "Missing: add" : "Add"}</button>
                      : <span className="muted">—</span>;
                    return (
                      <tr key={n.nozzle} className={used ? "" : "muted"}>
                        <td>{label}<br /><span className="muted">{data.nozzles.find((x) => x.id === n.nozzle)?.fuel}</span></td>
                        <td>{cell(n.start, "start")}</td>
                        <td>{n.checkpoints.length ? n.checkpoints.map((r) => (
                          <MeterCell key={r.id} row={r} onEdit={() => { setNotice(null); setEdit({ type: "meter-fix", row: r, label: `${label} handover`, shift: s.id }); }} />
                        )) : <span className="muted">—</span>}</td>
                        <td>{cell(n.end, "end")}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              {editor(`shift:${s.id}`)}
            </div>
          ))}
        </section>

        <section className="card">
          <div className="row between">
            <h2>Dips ({data.dips.length})</h2>
            <button className="btn" onClick={() => { setNotice(null); setEdit({ type: "dip-add" }); }}>Add a missing dip</button>
          </div>
          {editor("dip-add")}
          {data.dips.length === 0 ? <p className="muted">No dip in these days.</p> : (
            <table className="report table">
              <thead><tr><th>When</th><th>Tank</th><th>mm</th><th>Litres</th><th>By</th><th></th></tr></thead>
              <tbody>
                {data.dips.map((d) => (
                  <tr key={d.id}>
                    <td>{when(d.reading_at)}{d.day_close && <><br /><span className="muted">day close {d.day_close}</span></>}</td>
                    <td>{tankName(d.tank)}</td>
                    <td>{d.dip_mm ?? "—"}</td>
                    <td>{Number(d.litres).toLocaleString()}</td>
                    <td>{who(d)}</td>
                    <td><button className="btn" onClick={() => { setNotice(null); setEdit({ type: "dip-fix", dip: d }); }}>Correct</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {data.dips.map((d) => <div key={d.id}>{editor(`dip:${d.id}`)}</div>)}
        </section>

        <section className="card">
          <h2>Day closes ({data.day_closes.length})</h2>
          {data.day_closes.length === 0 && <p className="muted">No day close in these days.</p>}
          {data.day_closes.map((c) => (
            <div key={c.id} className="card">
              <div className="row between">
                <strong>{c.day}</strong>
                <span className="muted">closed {when(c.closed_at)}{c.note ? ` · ${c.note}` : ""}</span>
              </div>
              <p>{c.meters.map((m) => `${nozzleName(m.nozzle)}: ${m.reading}`).join(" · ")}</p>
              <button className="btn" onClick={() => { setNotice(null); setEdit({ type: "close-fix", close: c }); }}>Correct this close</button>
              {editor(`close:${c.id}`)}
            </div>
          ))}
          <p className="muted">A close's dips are corrected here or in Dips. A close made at a shift change copies the shift's end numbers: correcting that end corrects the close too.</p>
        </section>
      </>}

      <section className="card">
        <h2>Import old shifts</h2>
        <p className="muted">The owner's import, done for them: whole past shifts from the templates, checked first, all or nothing.</p>
        <ImportShifts base={`${base}/import/`} needsReason />
      </section>
    </>
  );
}

function editKey(e: Edit): string {
  switch (e.type) {
    case "meter-fix": return `shift:${e.shift}`;
    case "meter-add": return `shift:${e.shift.id}`;
    case "dip-fix": return `dip:${e.dip.id}`;
    case "dip-add": return "dip-add";
    case "close-fix": return `close:${e.close.id}`;
  }
}

function MeterCell({ row, onEdit }: { row: MeterRow; onEdit: () => void }) {
  const title = `${when(row.reading_at)} · ${who(row)}${row.flags.length ? ` · ${row.flags.join(", ")}` : ""}`;
  return (
    <div>
      <button className="link" title={title} onClick={onEdit}>{row.reading}</button>
      {row.corrected && <span className="muted"> (corrected)</span>}
      <br /><span className="muted">{who(row)}</span>
    </div>
  );
}

function Editor({ edit, base, data, onCancel, onSaved }: {
  edit: Edit; base: string; data: Data; onCancel: () => void; onSaved: (message: string) => Promise<void>;
}) {
  const close = edit.type === "close-fix" ? edit.close : null;
  const [reading, setReading] = useState(edit.type === "meter-fix" ? edit.row.reading : "");
  const [at, setAt] = useState(edit.type === "meter-add" ? toInput((edit.kind === "start" ? edit.shift.started_at : edit.shift.ended_at) ?? edit.shift.started_at)
    : edit.type === "dip-fix" ? toInput(edit.dip.reading_at) : "");
  const [tank, setTank] = useState(edit.type === "dip-fix" ? edit.dip.tank : data.tanks[0]?.id ?? "");
  const [mm, setMm] = useState(edit.type === "dip-fix" ? edit.dip.dip_mm ?? "" : "");
  const [litres, setLitres] = useState(edit.type === "dip-fix" ? edit.dip.litres : "");
  const [meters, setMeters] = useState<Record<string, string>>(Object.fromEntries((close?.meters ?? []).map((m) => [m.nozzle, m.reading])));
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async (call: () => Promise<unknown>, message: string) => {
    if (!reason.trim()) return setError("Say why: the owner sees it beside the change.");
    setBusy(true); setError(null);
    try { await call(); await onSaved(message); } catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  };
  const dipBody = () => ({ dip_mm: mm || null, litres: litres || null, reason: reason.trim() });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    switch (edit.type) {
      case "meter-fix":
        return void run(() => api(`${base}/readings/meters/${edit.row.id}/`, { method: "PATCH", body: { reading, reason: reason.trim() } }),
          `${edit.label} corrected from ${edit.row.reading} to ${reading}.`);
      case "meter-add":
        return void run(() => api(`${base}/readings/meters/`, { method: "POST", body: {
          shift: edit.shift.id, nozzle: edit.nozzle, kind: edit.kind, reading, reading_at: at, reason: reason.trim() } }), `${edit.label} ${reading} added.`);
      case "dip-add":
        return void run(() => api(`${base}/readings/dips/`, { method: "POST", body: { tank, reading_at: at, ...dipBody() } }), "Dip added.");
      case "dip-fix":
        return void run(() => api(`${base}/readings/dips/${edit.dip.id}/`, { method: "PATCH", body: {
          ...dipBody(), ...(edit.dip.day_close ? {} : { reading_at: at }) } }), "Dip corrected.");
      case "close-fix": {
        const changed = edit.close.meters.filter((m) => meters[m.nozzle] !== m.reading).map((m) => ({ nozzle: m.nozzle, reading: meters[m.nozzle] }));
        return void run(() => api(`${base}/readings/day-closes/${edit.close.id}/`, { method: "PATCH", body: { meters: changed, reason: reason.trim() } }),
          `Day close of ${edit.close.day} corrected.`);
      }
    }
  };
  const remove = () => {
    if (edit.type !== "dip-fix") return;
    if (!window.confirm("Remove this dip? It stays in the history and the owner sees it was removed.")) return;
    void run(() => api(`${base}/readings/dips/${edit.dip.id}/remove/`, { method: "POST", body: { reason: reason.trim() } }), "Dip removed.");
  };

  const title = edit.type === "meter-fix" ? `Correct ${edit.label} (${edit.row.reading})`
    : edit.type === "meter-add" ? `Add ${edit.label} number`
    : edit.type === "dip-add" ? "Add a missing dip"
    : edit.type === "dip-fix" ? `Correct the dip of ${when(edit.dip.reading_at)}`
    : `Correct the day close of ${edit.close.day}`;

  return (
    <form className="card form" onSubmit={submit}>
      <h3>{title}</h3>
      <ErrorNote message={error} />
      {(edit.type === "meter-fix" || edit.type === "meter-add") && (
        <label>Meter number<input inputMode="decimal" value={reading} onChange={(e) => setReading(e.target.value)} autoFocus /></label>
      )}
      {edit.type === "meter-add" && <label>Taken at<input type="datetime-local" value={at} onChange={(e) => setAt(e.target.value)} /></label>}
      {edit.type === "dip-add" && (
        <label>Tank<select value={tank} onChange={(e) => setTank(e.target.value)}>
          {data.tanks.map((t) => <option key={t.id} value={t.id}>{t.name} ({t.fuel})</option>)}
        </select></label>
      )}
      {(edit.type === "dip-add" || edit.type === "dip-fix") && <>
        <div className="row gap">
          <label>Dip (mm)<input inputMode="decimal" value={mm} onChange={(e) => { setMm(e.target.value); setLitres(""); }} /></label>
          <label>Litres<input inputMode="decimal" value={litres} onChange={(e) => setLitres(e.target.value)} placeholder="from the tank chart" /></label>
        </div>
        <p className="muted">Enter the mm and leave litres empty to work them out from the tank's chart, or enter the litres.</p>
        {!(edit.type === "dip-fix" && edit.dip.day_close) && <label>Taken at<input type="datetime-local" value={at} onChange={(e) => setAt(e.target.value)} /></label>}
      </>}
      {close && close.meters.map((m) => (
        <label key={m.nozzle}>{data.nozzles.find((n) => n.id === m.nozzle)?.name}
          <input inputMode="decimal" value={meters[m.nozzle] ?? ""} onChange={(e) => setMeters({ ...meters, [m.nozzle]: e.target.value })} /></label>
      ))}
      <label>Why (the owner sees this)<input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. owner sent a photo of the pump" /></label>
      <div className="row gap">
        <button className="btn primary" disabled={busy}>{busy ? "Saving…" : "Save"}</button>
        <button type="button" className="btn" onClick={onCancel}>Cancel</button>
        {edit.type === "dip-fix" && !edit.dip.day_close && <button type="button" className="btn danger" disabled={busy} onClick={remove}>Remove this dip</button>}
      </div>
    </form>
  );
}
