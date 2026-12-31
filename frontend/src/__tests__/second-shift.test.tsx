import "fake-indexeddb/auto";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { kvSet, resetOffline } from "../offline";
import { mockApi, ownerUser, renderApp, signedIn } from "./helpers";

const tenant = { id: "t", name: "Msasa", slug: "m", status: "active", modules: { second_shift_approval: true } };
const attendant = { id: "a", role: "attendant", full_name: "Tendai", must_change_password: false, tenant_id: "t" };
const manager = { ...ownerUser, id: "m1", role: "manager", full_name: "Farai" };
const again = (status: string, note = "") => ({ end_id: "e1", until: new Date(Date.now() + 7 * 3600e3).toISOString(), ended_at: new Date().toISOString(), station: "Main", status, note });
const station = (my_stage: any) => ({ id: "st1", name: "Main", pricing_currency: "USD", open_shift_id: null, pumps: [], prices: [], my_stage });
const phone = (my_stage: any, more = {}) => mockApi({
  "GET /api/auth/me/": { body: { user: attendant, tenant } },
  "GET /api/shifts/prefill/": { body: { stations: [station(my_stage)] } }, ...more,
});

beforeEach(async () => { await resetOffline(); localStorage.clear(); localStorage.setItem("fs_tutorial_done", "1"); signedIn(); });

describe("a second shift after a short break", () => {
  it("asks the manager, with a reason, instead of offering Start shift", async () => {
    const { calls } = phone({ stage: "start", again: again("") }, { "POST /api/shift-ends/e1/undo/": { status: 201, body: { id: "u1", status: "pending" } } });
    renderApp("/");
    const user = userEvent.setup();
    expect(await screen.findByRole("heading", { name: "You just worked a shift" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Start shift" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Ask my manager" }));
    expect(screen.getByText(/Say why you are working again so soon/)).toBeInTheDocument();
    await user.type(screen.getByLabelText("Why are you working again so soon?"), "Covering for Tino");
    await user.click(screen.getByRole("button", { name: "Ask my manager" }));
    await waitFor(() => expect(calls.find((c) => c.path === "/api/shift-ends/e1/undo/")?.body).toEqual({ kind: "restart", reason: "Covering for Tino" }));
  });

  it("shows a refusal with the manager's note", async () => {
    phone({ stage: "start", again: again("refused", "Go and rest") });
    renderApp("/");
    expect(await screen.findByText("Your manager said no: Go and rest")).toBeInTheDocument();
  });

  it("lets them start once allowed", async () => {
    phone({ stage: "start", again: again("allowed") });
    renderApp("/");
    expect(await screen.findByRole("button", { name: "Start shift" })).toBeInTheDocument();
  });

  it("holds the start with no signal after just ending a shift on this phone", async () => {
    await kvSet("phoneUser", "a");
    await kvSet("prefill", [station({ stage: "start" })]);
    await kvSet("lastEnded", { station_id: "st1", at: new Date().toISOString() });
    phone({}, { "GET /api/shifts/prefill/": { status: 503, body: { detail: "down" } } });
    renderApp("/");
    expect(await screen.findByText(/Connect to the internet to ask/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Start shift" })).not.toBeInTheDocument();
  });

  it("puts the request in front of the manager to approve", async () => {
    const { calls } = mockApi({
      "GET /api/auth/me/": { body: { user: manager, tenant } },
      "GET /api/shift-ends/": { body: [] },
      "GET /api/approvals/summary/": { body: { ends: 0, undos: 1 } },
      "GET /api/undo-requests/": { body: [{ id: "u1", kind: "restart", kind_label: "Start another shift after a short break", reason: "Covering for Tino", person: "Tendai", station: "Main", requested_by: "Tendai",
        created_at: new Date().toISOString(), end: { ended_at: new Date().toISOString(), meters: [], cash: [] } }] },
      "GET /api/approvals/log/": { body: [] },
      "POST /api/undo-requests/u1/allow/": { body: {} },
    });
    renderApp("/approvals");
    const user = userEvent.setup();
    expect(await screen.findByRole("heading", { name: "Second shift after a short break" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Undo requests" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/api/undo-requests/u1/allow/")).toBe(true));
  });
});
