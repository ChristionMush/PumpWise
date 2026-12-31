import { useEffect, useState } from "react";
import { api, errorMessage } from "../api";
import { ErrorNote } from "../components";
import type { StationInfo } from "./Shift";

/** They ended a shift less than 8 hours ago: another one needs a manager's permission (module second_shift_approval).
 *  until: from then on they may start without it. */
export interface Again { end_id: string; until: string; ended_at: string; station: string; status: "" | "pending" | "allowed" | "refused" | "used"; note: string }

const clock = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
export const SHORT_BREAK_MS = 8 * 3600e3; // the server's rule (services.SHORT_BREAK), for a phone with no signal

/** `again` null: ended just now on this phone with no signal since, so the manager cannot be asked yet. */
export default function SecondShift({ again, onChanged }: { again: Again | null; onChanged: () => void }) {
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const status = again?.status;

  // waiting for the manager: look for the answer every half minute
  useEffect(() => {
    if (status !== "pending") return;
    const timer = setInterval(() => {
      void api<{ stations: StationInfo[] }>("/api/shifts/prefill/").then((r) => {
        const answered = r.stations.some((s) => { const g = s.my_stage; return g && "again" in g && g.again && g.again.status !== "pending"; });
        if (answered) onChanged();
      }).catch(() => undefined);
    }, 30000);
    return () => clearInterval(timer);
  }, [status, onChanged]);

  const ask = async () => {
    if (!reason.trim()) return setError("Say why you are working again so soon, so your manager can decide.");
    setBusy(true); setError(null);
    try { await api(`/api/shift-ends/${again!.end_id}/undo/`, { method: "POST", body: { kind: "restart", reason: reason.trim() } }); onChanged(); }
    catch (e) { setError(errorMessage(e)); setBusy(false); }
  };

  return (
    <section className="card form" role="alert">
      <h1>{status === "pending" ? "Waiting for your manager" : "You just worked a shift"}</h1>
      {again && <p>You ended a shift at {again.station} at {clock(again.ended_at)}. From {clock(again.until)} you can start without asking.</p>}
      {!again ? (<>
        <p>Another shift less than 8 hours after your last one needs your manager's permission. Connect to the internet to ask.</p>
        <button className="btn" onClick={onChanged}>Try again</button>
      </>) : status === "pending" ? (<>
        <p>Your manager was asked to allow another shift. You can start once they say yes.</p>
        <button className="btn" onClick={onChanged}>Check for an answer</button>
      </>) : (<>
        {status === "refused" && <p className="warn">Your manager said no{again.note ? `: ${again.note}` : "."}</p>}
        <p>Starting sooner needs your manager's permission.</p>
        <label>Why are you working again so soon?<textarea value={reason} onChange={(e) => setReason(e.target.value)} /></label>
        <ErrorNote message={error} />
        <button className="btn primary big" disabled={busy} onClick={() => void ask()}>{status === "refused" ? "Ask again" : "Ask my manager"}</button>
      </>)}
    </section>
  );
}
