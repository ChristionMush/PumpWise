import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { mockApi, platformUser, renderApp, signedIn } from "./helpers";

const BASE = "/api/platform/tenants/t9";
const row = (id: string, reading: string, at: string) => ({ id, reading, reading_at: at, source: "manual", corrected: false, by: "Tafadzwa", flags: [] });
const READINGS = {
  tenant: { id: "t9", name: "Msasa Fuel Services" },
  stations: [{ id: "s1", name: "Msasa Road" }],
  station: "s1", from: "2026-12-20", to: "2026-12-26",
  nozzles: [{ id: "n1", name: "Pump 1 1", fuel: "Petrol" }, { id: "n2", name: "Pump 1 2", fuel: "Diesel" }],
  tanks: [{ id: "k1", name: "Tank 1", fuel: "Petrol", capacity_litres: "10000" }],
  shifts: [{
    id: "sh1", started_at: "2026-12-24T05:00:00Z", ended_at: "2026-12-24T16:00:00Z", status: "closed", flags: ["missing_end:n2"], people: ["Tafadzwa"],
    nozzles: [
      { nozzle: "n1", start: [row("r1", "1000", "2026-12-24T05:00:00Z")], checkpoints: [], end: [row("r2", "1100", "2026-12-24T16:00:00Z")] },
      { nozzle: "n2", start: [row("r3", "500", "2026-12-24T05:00:00Z")], checkpoints: [], end: [] },
    ],
  }],
  dips: [{ id: "d1", tank: "k1", dip_mm: "500", litres: "5000", reading_at: "2026-12-24T05:00:00Z", source: "manual", by: "Rudo", day_close: null }],
  day_closes: [],
};
const routes = {
  "GET /api/auth/me/": { body: { user: platformUser, tenant: null } },
  [`GET ${BASE}/readings/`]: { body: READINGS },
};

describe("platform: meter and dip readings", () => {
  it("corrects a meter number with a reason", async () => {
    signedIn();
    const { calls } = mockApi({ ...routes, [`PATCH ${BASE}/readings/meters/r2/`]: { body: { id: "r2", reading: "1150.00" } } });
    renderApp("/platform/tenants/t9/readings");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "1100" }));
    const input = screen.getByLabelText("Meter number");
    await user.clear(input);
    await user.type(input, "1150");
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/Say why/)).toBeInTheDocument(); // no reason, nothing sent
    expect(calls.some((c) => c.method === "PATCH")).toBe(false);
    await user.type(screen.getByLabelText("Why (the owner sees this)"), "photo of the pump");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await vi.waitFor(() => expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({ reading: "1150", reason: "photo of the pump" }));
    expect(await screen.findByText("Pump 1 1 end corrected from 1100 to 1150.")).toBeInTheDocument();
  });

  it("adds a missing end number at the shift's end", async () => {
    signedIn();
    const { calls } = mockApi({ ...routes, [`POST ${BASE}/readings/meters/`]: { status: 201, body: { id: "r9", reading: "550.00" } } });
    renderApp("/platform/tenants/t9/readings");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Missing: add" }));
    await user.type(screen.getByLabelText("Meter number"), "550");
    await user.type(screen.getByLabelText("Why (the owner sees this)"), "from the book");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await vi.waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toEqual({
      shift: "sh1", nozzle: "n2", kind: "end", reading: "550", reading_at: "2026-12-24T18:00", reason: "from the book" }));
  });

  it("removes a dip after confirming", async () => {
    signedIn();
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const { calls } = mockApi({ ...routes, [`POST ${BASE}/readings/dips/d1/remove/`]: { status: 204 } });
    renderApp("/platform/tenants/t9/readings");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Correct" }));
    await user.type(screen.getByLabelText("Why (the owner sees this)"), "entered twice");
    await user.click(screen.getByRole("button", { name: "Remove this dip" }));
    await vi.waitFor(() => expect(calls.find((c) => c.path.endsWith("/remove/"))?.body).toEqual({ reason: "entered twice" }));
  });
});
