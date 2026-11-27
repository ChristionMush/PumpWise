import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, errorMessage } from "../api";
import { Badge, CredentialsCard, ErrorNote } from "../components";
import type { Credentials } from "../types";

interface Held { state: string; station: string; since: string | null }
interface Person {
  id: string; full_name: string; role: string; login: string; is_active: boolean; must_change_password: boolean;
  last_login: string | null; stations: string[]; last_sync_at: string | null; rejected_recently: number; held: Held | null;
}
interface OpenShift {
  id: string; station: string; started_at: string; hours_open: number; close_requested_at: string | null; flags: string[];
  people: { name: string; is_lead: boolean; state: string; since: string | null }[];
}
interface Support {
  tenant: { id: string; name: string; status: string };
  people: Person[];
  open_shifts: OpenShift[];
  waiting_ends: { person: string; station: string; state: string; since: string | null; shift_started_at: string }[];
  undo_requests: { person: string; station: string; kind: string; since: string }[];
  sync_problems: { at: string; person: string; kind: string; reason: string }[];
  lookback_days: number;
}

const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "never");
const flagWords = (f: string) => f.replace(/_/g, " ");

/** Platform staff helping a business. Shows who, when and what is stuck; never litres, cash, prices or sales.
 *  Opening this page and every fix here is shown to the business owner. */
export default function PlatformSupport() {
  const { id } = useParams();
  const [data, setData] = useState<Support | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [credentials, setCredentials] = useState<Credentials | null>(null);
  const [search, setSearch] = useState("");

  const load = useCallback(async () => {
    try { setData(await api<Support>(`/api/platform/tenants/${id}/support/`)); } catch (e) { setError(errorMessage(e)); }
  }, [id]);
  useEffect(() => { void load(); }, [load]);

  const act = async (p: Person, action: "reset-password" | "sign-out") => {
    const question = action === "reset-password"
      ? `Give ${p.full_name} a new temporary password? Their old password and every signed-in phone stop working. The owner sees this.`
      : `Sign ${p.full_name} out of every phone? Entries waiting on the phone stay there and send after they sign in again. The owner sees this.`;
    if (!window.confirm(question)) return;
    setError(null); setNotice(null); setCredentials(null);
    try {
      const res = await api<{ credentials?: Credentials; signed_out?: string }>(`/api/platform/tenants/${id}/support/users/${p.id}/${action}/`, { method: "POST" });
      if (res.credentials) setCredentials(res.credentials);
      if (res.signed_out) setNotice(`${res.signed_out} is signed out of every phone.`);
      await load();
    } catch (e) { setError(errorMessage(e)); }
  };

  if (!data) return error ? <ErrorNote message={error} /> : <p className="muted center">Loading…</p>;
  const q = search.trim().toLowerCase();
  const people = data.people.filter((p) => !q || p.full_name.toLowerCase().includes(q) || p.login.toLowerCase().includes(q));
  const stuck = data.open_shifts.length + data.waiting_ends.length + data.undo_requests.length;

  return (
    <>
      <p><Link to={`/platform/tenants/${id}`}>← {data.tenant.name}</Link></p>
      <div className="row between">
        <h1>Support</h1>
        <Badge kind={data.tenant.status}>{data.tenant.status}</Badge>
      </div>
      <p className="muted">Who is stuck and why, without the business's litres, cash, prices or sales. The owner sees that you opened this page and every fix you make here.</p>
      <ErrorNote message={error} />
      {notice && <p role="status" className="ok-note">{notice}</p>}
      {credentials && <CredentialsCard credentials={credentials} title="New temporary password" />}

      <section className="card">
        <h2>People ({data.people.length})</h2>
        <label>Find a person<input id="support-search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Name or phone" /></label>
        <table className="report table">
          <thead><tr><th>Person</th><th>Signed in</th><th>Phone synced</th><th>Now</th><th></th></tr></thead>
          <tbody>
            {people.map((p) => (
              <tr key={p.id}>
                <td>
                  <strong>{p.full_name}</strong> <span className="muted">{p.role}</span><br />
                  <span className="muted">{p.login}{p.role !== "owner" && ` · ${p.stations.length ? p.stations.join(", ") : "all stations"}`}</span>
                </td>
                <td>{when(p.last_login)}{p.must_change_password && <><br /><span className="muted">must change password</span></>}</td>
                <td>{p.role === "owner" ? <span className="muted">—</span> : when(p.last_sync_at)}
                  {p.rejected_recently > 0 && <><br /><Badge kind="past_due">{`${p.rejected_recently} refused`}</Badge></>}</td>
                <td>
                  {!p.is_active && <Badge kind="cancelled">switched off by owner</Badge>}
                  {p.held && <>{p.held.state}<br /><span className="muted">{p.held.station}, since {when(p.held.since)}</span></>}
                  {p.is_active && !p.held && <span className="muted">OK</span>}
                </td>
                <td>
                  {p.is_active && (
                    <div className="row gap">
                      <button className="btn" onClick={() => void act(p, "reset-password")}>Reset password</button>
                      <button className="btn" onClick={() => void act(p, "sign-out")}>Sign out everywhere</button>
                    </div>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="card">
        <h2>Shifts {stuck ? `(${stuck} to look at)` : ""}</h2>
        {data.open_shifts.length === 0 && <p className="muted">No shift is open.</p>}
        {data.open_shifts.map((s) => (
          <div key={s.id} className="card">
            <div className="row between"><strong>{s.station}</strong><span className="muted">open {s.hours_open} h, since {when(s.started_at)}</span></div>
            {s.close_requested_at && <p className="muted">The lead asked to close at {when(s.close_requested_at)}; it closes once everyone has handed in.</p>}
            <ul className="plain">
              {s.people.map((p) => <li key={p.name}>{p.name}{p.is_lead ? " (lead)" : ""}: {p.state}<span className="muted"> · {when(p.since)}</span></li>)}
            </ul>
            {s.flags.length > 0 && <p className="muted">Flags: {s.flags.map(flagWords).join(", ")}</p>}
          </div>
        ))}
        {data.waiting_ends.length > 0 && <>
          <h3>Ends of shift not finished</h3>
          <p className="muted">The person cannot start a new shift until a manager approves (or they hand in their cash, or fix what was sent back).</p>
          <ul className="plain">
            {data.waiting_ends.map((w, i) => <li key={i}><strong>{w.person}</strong> at {w.station}: {w.state}<span className="muted"> · since {when(w.since)}</span></li>)}
          </ul>
        </>}
        {data.undo_requests.length > 0 && <>
          <h3>Undo requests waiting for the owner</h3>
          <ul className="plain">
            {data.undo_requests.map((u, i) => <li key={i}><strong>{u.person}</strong> at {u.station}: {u.kind}<span className="muted"> · since {when(u.since)}</span></li>)}
          </ul>
        </>}
      </section>

      <section className="card">
        <h2>Entries refused (last {data.lookback_days} days)</h2>
        {data.sync_problems.length === 0 ? <p className="muted">None. Every entry sent from the phones was accepted.</p> : (
          <table className="report table">
            <thead><tr><th>When</th><th>Person</th><th>Entry</th><th>Reason</th></tr></thead>
            <tbody>
              {data.sync_problems.map((s, i) => <tr key={i}><td>{when(s.at)}</td><td>{s.person}</td><td>{flagWords(s.kind)}</td><td>{s.reason || "—"}</td></tr>)}
            </tbody>
          </table>
        )}
        <p className="muted">Figures in a reason show as #.</p>
      </section>
    </>
  );
}
