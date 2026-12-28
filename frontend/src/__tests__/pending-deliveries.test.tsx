import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { mockApi, renderApp, signedIn } from "./helpers";

const manager = { id: "m", role: "manager", full_name: "Tatenda", email: null, phone: null, must_change_password: false, tenant_id: "t" };
const tanks = [{ id: "k1", name: "Tank 1", fuel_code: "PETROL", has_calibration: false, calibration: [] }];
const routes = {
  "GET /api/auth/me/": { body: { user: manager, tenant: { id: "t", name: "Msasa", slug: "m", status: "active" } } },
  "GET /api/shifts/prefill/": { body: { stations: [{ id: "s1", name: "Msasa Road", pricing_currency: "USD", pumps: [], prices: [], open_shift_id: null, tanks }] } },
  "GET /api/day-close/": { body: [] },
};

describe("deliveries waiting for details", () => {
  it("lists a delivery saved without its supplier, purchase rate and note number, and adds them", async () => {
    const user = userEvent.setup();
    signedIn();
    let pending = [{ id: "d1", tank_name: "Tank 1", station_name: "Msasa Road", delivered_at: "2026-11-14T09:59:00Z", litres_received: "6000.000",
      supplier: "", note_number: "", value: null, purchase_rate: null, station_currency: "USD" }];
    const { calls } = mockApi({
      ...routes,
      "GET /api/deliveries/": () => ({ body: pending }),
      "PATCH /api/deliveries/d1/": () => { pending = []; return { body: {} }; },
    });
    renderApp("/dip");
    const list = await screen.findByRole("region", { name: "Deliveries waiting for details" });
    const row = within(list).getByRole("form");
    expect(row).toHaveTextContent(/Msasa Road · Tank 1 · 6\D?000 L/); // thousands separator per locale
    await user.type(within(row).getByLabelText("Supplier"), "Kariba Fuel Supplies");
    await user.type(within(row).getByLabelText("Purchase rate per litre (USD)"), "1,41");
    expect(row).toHaveTextContent(/Invoice total: USD 8\D?460\D00/);
    await user.type(within(row).getByLabelText("Delivery note no."), "KFS-20431");
    await user.click(within(row).getByRole("button", { name: "Save details" }));
    await waitFor(() => expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({ supplier: "Kariba Fuel Supplies", note_number: "KFS-20431", purchase_rate: "1.41" }));
    await waitFor(() => expect(screen.queryByRole("region", { name: "Deliveries waiting for details" })).not.toBeInTheDocument());
  });

  it("always asks for the rate, showing what was entered before as the value, or the rate already there", async () => {
    signedIn();
    const row = { tank_name: "Tank 1", station_name: "Msasa Road", delivered_at: "2026-11-14T09:59:00Z", litres_received: "6000.000", station_currency: "USD" };
    mockApi({ ...routes, "GET /api/deliveries/": { body: [{ ...row, id: "d1", supplier: "Zuva", note_number: "", value: "1.79", purchase_rate: null },
      { ...row, id: "d2", supplier: "", note_number: "7", value: "8460.00", purchase_rate: "1.4100" }] } });
    renderApp("/dip");
    const [old, rated] = within(await screen.findByRole("region", { name: "Deliveries waiting for details" })).getAllByRole("form");
    expect(within(old).getByLabelText("Purchase rate per litre (USD)")).toHaveValue("");
    expect(old).toHaveTextContent("Entered before as the value: USD 1.79");
    expect(within(rated).getByLabelText("Purchase rate per litre (USD)")).toHaveValue("1.41");
    expect(rated).not.toHaveTextContent("Entered before");
  });

  it("the delivery form asks for the purchase rate, which can wait without the Fuel report", async () => {
    const user = userEvent.setup();
    signedIn();
    const { calls } = mockApi({ ...routes, "GET /api/deliveries/": { body: [] },
      "POST /api/sync/": (b) => ({ body: { results: b.ops.map((o: any) => ({ op_id: o.op_id, status: "applied", result: {} })) } }) });
    renderApp("/dip");
    await user.selectOptions(await screen.findByLabelText("Fuel received"), "PETROL");
    await user.type(screen.getByLabelText("Litres received"), "1000");
    expect(screen.getByLabelText("Purchase rate per litre (USD)")).toHaveValue("");
    expect(screen.queryByLabelText("Value (USD)")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save delivery" }));
    await waitFor(() => expect(calls.find((c) => c.path === "/api/sync/")?.body.ops[0].payload).toMatchObject({ litres: "1000", purchase_rate: null }));
  });
});
