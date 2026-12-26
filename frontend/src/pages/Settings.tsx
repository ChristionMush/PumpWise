import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, errorMessage } from "../api";
import { useAuth, useModule } from "../auth";
import { ErrorNote, PasswordInput } from "../components";
import { hasScreen } from "../screens";

interface SupportRow { at: string; who: string; what: string; detail?: string }
interface ScreenOption { key: string; label: string; help: string }

/** Tick boxes for a site supervisor's screens (the list comes from the server: accounts/permissions.SCREENS). */
function ScreenPicker({ catalog, value, onChange, name }: { catalog: ScreenOption[]; value: string[]; onChange: (v: string[]) => void; name: string }) {
  return (
    <fieldset className="screens" aria-label={`Screens for ${name}`}>
      <legend>Screens they can open</legend>
      {catalog.map((sc) => (
        <label key={sc.key} className="row gap">
          <input type="checkbox" checked={value.includes(sc.key)}
            onChange={(e) => onChange(e.target.checked ? [...value, sc.key] : value.filter((k) => k !== sc.key))} />
          <span>{sc.label} <span className="muted small">{sc.help}</span></span>
        </label>
      ))}
    </fieldset>
  );
}

export default function Settings() {
  const { user } = useAuth();
  const owner = user?.role === "owner";
  const team = hasScreen(user, "team"); // owners, managers, and supervisors given the Team screen
  // the owner and managers add site supervisors and choose their screens, where the business has them
  const setsScreens = Boolean(useModule("site_supervisors")) && (owner || user?.role === "manager");
  // the owner edits anyone; a manager edits the people below them (attendants and site supervisors)
  const canEdit = (u: any) => owner || (user?.role === "manager" && (u.role === "attendant" || u.role === "supervisor"));
  const [catalog, setCatalog] = useState<ScreenOption[]>([]);
  const [editScreens, setEditScreens] = useState<{ id: string; screens: string[] } | null>(null);
  const [editing, setEditing] = useState<string | null>(null); // the team member being edited
  const [s, setS] = useState<any>(null);
  const [exports, setExports] = useState<any[]>([]);
  const [support, setSupport] = useState<SupportRow[]>([]); // what PumpWise staff looked at or changed
  const [users, setUsers] = useState<any[]>([]);
  const [stations, setStations] = useState<any[]>([]);
  const [nu, setNu] = useState({ full_name: "", phone: "", role: "attendant", password: "", station: "", screens: [] as string[] });
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  // managers see the team (and their own account) only; the business settings and data exports are the owner's
  const load = async () => {
    if (team) {
      const [c, d] = await Promise.all([api<any>("/api/users/"), api<any>("/api/stations/")]);
      setUsers(c.results); setStations(d.results);
      if (setsScreens) setCatalog(await api<ScreenOption[]>("/api/users/screens/").catch(() => []));
    }
    if (owner) {
      const [a, b, c2] = await Promise.all([api("/api/settings/"), api<any[]>("/api/exports/"), api<SupportRow[]>("/api/support-activity/").catch(() => [])]);
      setS(a); setExports(b); setSupport(Array.isArray(c2) ? c2 : []);
    } else setS({});
  };
  // One manager per station: a manager runs one station. Attendants work at one station or all of them.
  const setStation = (u: any, station: string) => api(`/api/users/${u.id}/stations/`, { method: "PUT", body: { station_ids: station ? [station] : [] } });
  const managerOf = (stationId: string) => users.find((u) => u.role === "manager" && u.station_ids?.includes(stationId));
  useEffect(() => { void load().catch((e) => setError(errorMessage(e))); }, []);
  const wrap = (fn: () => Promise<any>, ok: string) => async () => { try { await fn(); setMsg(ok); setError(null); await load(); } catch (e) { setError(errorMessage(e)); } };
  if (!s) return <ErrorNote message={error} />;
  const field = (k: string, label: string) => <label>{label}<input value={s[k] ?? ""} onChange={(e) => setS({ ...s, [k]: e.target.value })} /></label>;
  const download = async (id: string) => { const r = await api<{ url: string }>(`/api/exports/${id}/link/`, { method: "POST" }); window.location.href = r.url; };
  return (
    <>
      <h1>{owner ? "Settings" : team ? "Team" : "My account"}</h1><ErrorNote message={error} />{msg && <p role="status" className="ok-note">{msg}</p>}
      {owner && <section className="card form"><h2>Daily message to the owner</h2>
        {field("summary_phone", "Phone number")}
        <label>Send by<select value={s.summary_channel} onChange={(e) => setS({ ...s, summary_channel: e.target.value })}><option value="sms">SMS</option><option value="whatsapp">WhatsApp</option><option value="none">Off</option></select></label>
        {field("display_name", "Business name shown in the app")}
        <h2>When to warn me</h2>
        {field("loss_threshold_litres", "Fuel loss above (litres)")}{field("loss_threshold_pct", "or above (% of fuel sold)")}
        {field("cash_variance_amount", "Cash difference above (amount)")}{field("cash_variance_pct", "or above (% of sales)")}
        {field("low_stock_days", "Low stock when days left is")}{field("refill_lead_days", "Order this many days before empty")}
        <button className="btn primary" onClick={wrap(() => api("/api/settings/", { method: "PATCH", body: { ...s, logo_url: undefined } }), "Saved.")}>Save settings</button></section>}
      {team && <section className="card form">{owner && <h2>Team</h2>}
        {users.map((u) => (
          <div key={u.id} className="member">
          <div className="row between gap member-head"><span>{u.full_name}<br /><span className="muted small">{u.role === "supervisor" ? "site supervisor" : u.role} · {u.phone ?? u.email}</span></span>
            {canEdit(u) && editing !== u.id && <button type="button" className="link" onClick={() => setEditing(u.id)}>Edit</button>}
          </div>
            {u.role === "supervisor" && editScreens?.id !== u.id && (
              <p className="muted small">Screens: {(u.screens ?? []).map((k: string) => catalog.find((c) => c.key === k)?.label ?? k).join(", ") || "none"}
                {setsScreens && <> · <button type="button" className="link" onClick={() => setEditScreens({ id: u.id, screens: u.screens ?? [] })}>Change screens</button></>}</p>
            )}
            {editScreens?.id === u.id && (
              <div className="card form">
                <ScreenPicker catalog={catalog} value={editScreens?.screens ?? []} onChange={(v) => setEditScreens({ id: u.id, screens: v })} name={u.full_name} />
                <div className="row gap">
                  <button type="button" className="btn primary" onClick={wrap(async () => {
                    await api(`/api/users/${u.id}/screens/`, { method: "POST", body: { screens: editScreens?.screens ?? [] } });
                    setEditScreens(null);
                  }, `${u.full_name}: screens saved.`)}>Save screens</button>
                  <button type="button" className="link" onClick={() => setEditScreens(null)}>Cancel</button>
                </div>
              </div>
            )}
            {/* managers: tick which attendants work at their own station(s); the owner places everyone */}
            {!owner && (u.role === "attendant" || u.role === "supervisor") && stations.map((st) => (
              <label key={st.id} className="row gap"><input type="checkbox" aria-label={`${u.full_name} works at ${st.name}`}
                checked={!u.station_ids?.length || u.station_ids.includes(st.id)}
                onChange={(e) => void wrap(() => api(`/api/users/${u.id}/stations/`, { method: "PUT", body: {
                  station_ids: stations.filter((x) => (x.id === st.id ? e.target.checked : !u.station_ids?.length || u.station_ids.includes(x.id))).map((x) => x.id) } }),
                `${u.full_name}: ${e.target.checked ? "added to" : "taken off"} ${st.name}.`)()} />{st.name}</label>
            ))}
            {owner && (u.role === "manager" || u.role === "attendant" || u.role === "supervisor") && (
              <select aria-label={`Station of ${u.full_name}`} value={u.station_ids?.length === 1 ? u.station_ids[0] : ""}
                onChange={(e) => void wrap(() => setStation(u, e.target.value), `${u.full_name}: station saved.`)()}>
                <option value="">{u.role === "manager" ? "No station yet" : u.station_ids?.length > 1 ? "Several stations" : "All stations"}</option>
                {stations.map((st) => {
                  const other = u.role === "manager" ? managerOf(st.id) : undefined;
                  return <option key={st.id} value={st.id} disabled={Boolean(other && other.id !== u.id)}>{st.name}{other && other.id !== u.id ? ` (managed by ${other.full_name})` : ""}</option>;
                })}
              </select>
            )}
          {canEdit(u) && editing === u.id && (
            <MemberEditor member={u} self={u.id === user?.id} catalog={setsScreens ? catalog : []} onClose={() => setEditing(null)}
              onSaved={(text) => { setEditing(null); setMsg(text); setError(null); void load(); }} />
          )}
          </div>
        ))}
        <label>Name<input value={nu.full_name} onChange={(e) => setNu({ ...nu, full_name: e.target.value })} /></label>
        <label>Phone<input inputMode="tel" value={nu.phone} onChange={(e) => setNu({ ...nu, phone: e.target.value })} /></label>
        {(owner || setsScreens) && <label>Role<select value={nu.role} onChange={(e) => setNu({ ...nu, role: e.target.value })}>
          <option value="attendant">Attendant</option>{owner && <option value="manager">Manager</option>}{setsScreens && <option value="supervisor">Site supervisor</option>}
        </select></label>}
        {nu.role === "supervisor" && <ScreenPicker catalog={catalog} value={nu.screens} onChange={(v) => setNu({ ...nu, screens: v })} name="the new supervisor" />}
        <label>Password<PasswordInput value={nu.password} onChange={(e) => setNu({ ...nu, password: e.target.value })} autoComplete="new-password" /></label>
        {owner ? <label>Station<select value={nu.station} onChange={(e) => setNu({ ...nu, station: e.target.value })}>
          <option value="">{nu.role === "manager" ? "Choose later" : "All stations"}</option>
          {stations.map((st) => <option key={st.id} value={st.id} disabled={nu.role === "manager" && Boolean(managerOf(st.id))}>{st.name}{nu.role === "manager" && managerOf(st.id) ? ` (managed by ${managerOf(st.id).full_name})` : ""}</option>)}
        </select></label>
          : <p className="muted">A new {nu.role === "supervisor" ? "supervisor" : "attendant"} works at your station. They choose their own password when they first sign in.</p>}
        <button className="btn" onClick={wrap(async () => {
          const { station, screens, ...person } = nu;
          const created = await api<any>("/api/users/", { method: "POST", body: { ...person, phone: person.phone || null, ...(person.role === "supervisor" ? { screens } : {}) } });
          if (owner && station) await setStation(created, station);
          setNu({ full_name: "", phone: "", role: "attendant", password: "", station: "", screens: [] });
        }, "User added.")}>{owner ? "Add user" : setsScreens ? "Add person" : "Add attendant"}</button></section>}
      <section className="card form"><h2>Your account</h2>
        <p className="muted">Signed in as {user?.full_name}{user?.phone || user?.email ? ` (${user?.phone ?? user?.email})` : ""}.</p>
        <Link className="btn" to="/change-password">Change my password</Link></section>
      {owner && <section className="card form"><h2>Your data</h2><p className="muted">Download everything we hold for your business (CSV and JSON). The link works for 24 hours.</p>
        <button className="btn" onClick={wrap(() => api("/api/exports/", { method: "POST" }), "Preparing your export. Refresh in a minute.")}>Export my data</button>
        {exports.map((e) => <div key={e.id} className="row between"><span>{new Date(e.created_at).toLocaleString()} · {e.status}</span>{e.status === "ready" && <button className="btn" onClick={() => void download(e.id)}>Download</button>}</div>)}</section>}
      {owner && <section className="card"><h2>PumpWise support activity</h2>
        <p className="muted">When you ask PumpWise for help, our staff can see who is stuck and why, but never your litres, cash, prices or sales. Everything they look at or change is listed here.</p>
        {support.length === 0 ? <p className="muted">Nothing yet.</p> : (
          <ul className="plain">{support.map((r, i) => <li key={i}>{r.what}<span className="muted"> · {r.who}, {new Date(r.at).toLocaleString()}</span>{r.detail && <><br /><span className="muted">{r.detail}</span></>}</li>)}</ul>
        )}</section>}
    </>
  );
}

/** Owner: change a team member's details, set a new password for them (they choose their own at their next sign-in),
 * or remove them. The owner changes their own password under "Your account", with their current password. */
function MemberEditor({ member, self, catalog, onClose, onSaved }: { member: any; self: boolean; catalog: ScreenOption[]; onClose: () => void; onSaved: (msg: string) => void }) {
  const [form, setForm] = useState({ full_name: member.full_name ?? "", phone: member.phone ?? "", email: member.email ?? "", role: member.role, password: "" });
  const [screens, setScreens] = useState<string[]>(member.screens ?? []);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: keyof typeof form) => (e: any) => setForm({ ...form, [k]: e.target.value });
  const run = async (fn: () => Promise<unknown>, msg: string) => {
    setBusy(true); setError(null);
    try { await fn(); onSaved(msg); } catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  };
  const save = () => run(() => api(`/api/users/${member.id}/`, { method: "PATCH", body: {
    full_name: form.full_name, phone: form.phone || null, email: form.email || null,
    ...(self ? {} : { role: form.role }), ...(form.password ? { password: form.password } : {}),
    ...(form.role === "supervisor" ? { screens } : {}),
  } }), form.password ? `${form.full_name}: saved. They choose their own password at their next sign-in.` : `${form.full_name}: saved.`);
  const remove = () => {
    if (!window.confirm(`Remove ${member.full_name}? They can no longer sign in. Their past shifts stay.`)) return;
    void run(() => api(`/api/users/${member.id}/`, { method: "DELETE" }), `${member.full_name} removed.`);
  };
  return (
    <div className="card form" aria-label={`Edit ${member.full_name}`} role="group">
      <label>Name<input value={form.full_name} onChange={set("full_name")} /></label>
      <label>Phone<input inputMode="tel" value={form.phone} onChange={set("phone")} /></label>
      <label>Email<input type="email" value={form.email} onChange={set("email")} /></label>
      {!self && member.role !== "owner" && (
        <label>Role<select value={form.role} onChange={set("role")}><option value="attendant">Attendant</option><option value="manager">Manager</option>
          {(catalog.length > 0 || member.role === "supervisor") && <option value="supervisor">Site supervisor</option>}</select></label>
      )}
      {!self && form.role === "supervisor" && catalog.length > 0 && <ScreenPicker catalog={catalog} value={screens} onChange={setScreens} name={member.full_name} />}
      {!self && (
        <label>New password (leave empty to keep theirs)<PasswordInput value={form.password} onChange={set("password")} autoComplete="new-password" /></label>
      )}
      {self && <p className="muted">To change your own password, use "Change my password" under Your account.</p>}
      <ErrorNote message={error} />
      <div className="row gap">
        <button type="button" className="btn primary" disabled={busy} onClick={() => void save()}>Save</button>
        <button type="button" className="link" onClick={onClose}>Cancel</button>
        {!self && member.role !== "owner" && <button type="button" className="btn danger" disabled={busy} onClick={remove}>Remove</button>}
      </div>
    </div>
  );
}
