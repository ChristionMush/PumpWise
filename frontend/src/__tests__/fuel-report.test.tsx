import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { mockApi, ownerUser, renderApp, signedIn, type Routes } from "./helpers";

const tenant = (on: boolean) => ({ id: "t1", name: "Msasa", slug: "m", status: "active", modules: { fuel_report: on } });
const manager = { ...ownerUser, id: "m", role: "manager", full_name: "Tatenda" };
const totals = { bought: "10008.000", litres: "5332.000", sales: "8184.15", cost: "7106.56", profit: "1077.59", margin: "0.2021", stock_litres: "5009.000", stock_value: "6687.02",
  stock_change: "0.000", stock_loss_value: "0.00" };
const row = { kind: "sale", date: "2026-03-01", until: "2026-03-01", opening: "10341.000", volume: null, purchase_rate: "1.3000", closing: "10008.000", selling_rate: "1.5300",
  margin: "0.2300", sold: "333.000", sales: "509.49", profit: "76.59", stock_loss_value: null, supplier: "" };
const setup = [{ station: "s1", station_name: "Msasa Road", tank: "k1", tank_name: "Tank 1", fuel: "Petrol", currency: "USD", month: "2026-03", rate: "1.3000" }];
const report = {
  month: "2026-03", status: "final", setup,
  by_station: [{ station: "s1", station_name: "Msasa Road", fuel: "Petrol", fuel_code: "PETROL", currency: "USD", status: "final", ...totals }], totals: [{ currency: "USD", fuel_code: "PETROL", ...totals }],
  ledgers: [{ station: "s1", station_name: "Msasa Road", fuel: "Petrol", fuel_code: "PETROL", tank: "Tank 1", currency: "USD", status: "final", issues: [], opening: "333.000", closing: "5009.000",
    rows: [{ ...row, kind: "delivery", opening: "333.000", volume: "10008.000", closing: "10341.000", purchase_rate: "1.3350", margin: null, sold: null, sales: null, profit: null, supplier: "Zuva" }, row],
    totals, batches: [{ delivery: null, date: "2026-03-01", tank: "Tank 1", supplier: "", rate: "1.3000", bought: "333.000", left: "0.000", finished: "2026-03-01" },
      { delivery: "d1", date: "2026-03-01", tank: "Tank 1", supplier: "Zuva", rate: "1.3350", bought: "10008.000", left: "5009.000", finished: null }] }],
  history: [{ month: "2026-03", currency: "USD", by_fuel: { PETROL: "1077.59", DIESEL: null } }],
};
const routes = (over: Routes = {}, user: unknown = ownerUser, on = true): Routes => ({
  "GET /api/auth/me/": { body: { user, tenant: tenant(on) } },
  "GET /api/stations/": { body: { results: [{ id: "s1", name: "Msasa Road" }] } },
  "GET /api/fuel-types/": { body: { results: [{ code: "PETROL", name: "Petrol" }, { code: "DIESEL", name: "Diesel" }] } },
  "GET /api/reports/fuel/": { body: report }, "GET /api/reports/days/": { body: { days: [] } }, ...over,
});

describe("the Fuel report", () => {
  it("shows the month's profit, the owner's table and the batches, and filters by fuel and station", async () => {
    const user = userEvent.setup();
    signedIn();
    const urls: string[] = [];
    mockApi(routes({ "GET /api/reports/fuel/": (_b, url) => { urls.push(url); return { body: report }; } }));
    renderApp("/fuel-report");
    expect(await screen.findByRole("region", { name: "Totals Msasa Road Petrol" })).toHaveTextContent(/Final.*USD 1\D?077\D59/);
    const table = screen.getByRole("table", { name: "Fuel report Msasa Road Tank 1" });
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Date", "Opening balance", "Volume", "Purchase rate", "Closing balance", "Selling rate",
      "Profit margin", "Volume sold", "Gross profit"]);
    // on a phone each row is a card: the figures carry their names, the profit leads, and empty ones are left out
    const cells = within(within(table).getAllByRole("row")[2]).getAllByRole("cell");
    expect(cells[8]).toHaveAttribute("data-label", "Gross profit");
    expect(cells[8]).toHaveClass("lead");
    expect(cells[2]).toHaveClass("none");
    expect(within(table).getAllByRole("row")[1]).toHaveTextContent(/Delivery · Zuva/);
    expect(within(table).getAllByRole("row")[2]).toHaveTextContent(/1\D30.*1\D53.*0\D23.*333.*76\D59/);
    expect(screen.getByRole("table", { name: "Gross profit by month" })).toHaveTextContent(/Not known yet.*USD 1\D?077\D59/);
    expect(within(screen.getByRole("table", { name: "Gross profit by month" })).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Month", "Diesel", "Petrol"]);
    await user.selectOptions(screen.getByLabelText("Fuel"), "DIESEL");
    await user.selectOptions(screen.getByLabelText("Station"), "s1");
    await waitFor(() => expect(urls[urls.length - 1]).toMatch(/station=s1&fuel=DIESEL$/));
  });

  it("gives each fuel its own figures at each station, never the fuels together", async () => {
    signedIn();
    const [petrol] = report.by_station;
    const by_station = [{ ...petrol, fuel: "Diesel", fuel_code: "DIESEL", profit: "200.00", litres: "1000.000", status: "so_far" }, { ...petrol, profit: "300.00", status: "so_far" },
      { ...petrol, station: "s2", station_name: "Eastview", profit: "50.00", status: "so_far" }];
    mockApi(routes({ "GET /api/reports/fuel/": { body: { ...report, status: "so_far", by_station } } }));
    renderApp("/fuel-report");
    expect(await screen.findByRole("region", { name: "Totals Msasa Road Diesel" })).toHaveTextContent(/So far.*USD 200\D00.*1\D?000/);
    expect(screen.getByRole("region", { name: "Totals Msasa Road Petrol" })).toHaveTextContent(/USD 300\D00/);
    expect(screen.getByRole("region", { name: "Totals Eastview Petrol" })).toHaveTextContent(/USD 50\D00/);
    expect(screen.getAllByRole("region", { name: /^Totals Msasa Road/ })).toHaveLength(3); // the station's card, and one part per fuel
  });

  it("names the delivery whose rate is missing, and saves the rate there", async () => {
    const user = userEvent.setup();
    signedIn();
    const g = report.ledgers[0];
    const waiting = { ...report, status: "not_final", totals: report.totals.map((t) => ({ ...t, profit: null, cost: null, margin: null })),
      by_station: report.by_station.map((t) => ({ ...t, status: "not_final", profit: null, cost: null, margin: null })),
      ledgers: [{ ...g, status: "not_final", issues: [{ kind: "rate", blocks: true, delivery: "d1", text: "Purchase rate missing: 10,008 L into Tank 1 on 01 Mar." }],
        batches: [g.batches[0], { ...g.batches[1], rate: null }] }] };
    let body: unknown = waiting;
    const { calls } = mockApi(routes({ "GET /api/reports/fuel/": () => ({ body }), "PATCH /api/deliveries/d1/": () => { body = report; return { body: {} }; } }));
    renderApp("/fuel-report");
    expect(await screen.findByText(/Purchase rate missing/)).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Totals Msasa Road Petrol" })).toHaveTextContent("Not known yet");
    await user.click(screen.getByRole("button", { name: /^Add rate/ }));
    await user.type(screen.getByLabelText("Purchase rate per litre (USD)"), "1,335");
    await user.click(screen.getByRole("button", { name: "Save rate" }));
    await waitFor(() => expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({ purchase_rate: "1.335" }));
    expect(await screen.findByRole("region", { name: "Totals Msasa Road Petrol" })).toHaveTextContent("Final");
  });

  it("asks where the report starts, once", async () => {
    const user = userEvent.setup();
    signedIn();
    const { calls } = mockApi(routes({ "GET /api/reports/fuel/": { body: { ...report, status: null, totals: [], by_station: [], ledgers: [], history: [], setup: [{ ...setup[0], month: null, rate: null }] } },
      "POST /api/reports/fuel/start/": { body: { month: "2026-03" } } }));
    renderApp("/fuel-report");
    const form = await screen.findByRole("form", { name: "Where the report starts" });
    await user.type(within(form).getByLabelText(/Msasa Road · Tank 1 · Petrol/), "1.30");
    await user.click(within(form).getByRole("button", { name: "Save the start" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toMatchObject({ rates: [{ tank: "k1", rate: "1.30" }] }));
  });

  it("is on the owner's menu only, and only with the module", async () => {
    for (const [who, on, there] of [[ownerUser, true, true], [ownerUser, false, false], [manager, true, false]] as const) {
      signedIn();
      const { calls } = mockApi(routes({}, who, on));
      const { unmount } = renderApp("/reports");
      await screen.findByRole("link", { name: "Reports" });
      expect(screen.queryAllByRole("link", { name: "Fuel report" })).toHaveLength(there ? 1 : 0);
      if (there) expect(within(screen.getByRole("navigation", { name: "Main" })).getAllByRole("link")[1]).toHaveTextContent("Fuel report");
      unmount();
      if (!there) {
        const page = renderApp("/fuel-report");
        await waitFor(() => expect(screen.queryByRole("heading", { name: "Fuel report" })).not.toBeInTheDocument());
        await screen.findByRole("link", { name: "Reports" });
        expect(calls.some((c) => c.path === "/api/reports/fuel/")).toBe(false);
        page.unmount();
      }
    }
  });
});

describe("the purchase rate on a delivery", () => {
  const tanks = [{ id: "k1", name: "Tank 1", fuel_code: "PETROL", has_calibration: false, calibration: [] }];
  const dip = { "GET /api/shifts/prefill/": { body: { stations: [{ id: "s1", name: "Msasa Road", pricing_currency: "USD", pumps: [], prices: [], open_shift_id: null, tanks }] } },
    "GET /api/day-close/": { body: [] }, "GET /api/deliveries/": { body: [] } };

  it("is asked for on the Dip screen, shows the total, and the delivery is not saved without it", async () => {
    const user = userEvent.setup();
    signedIn();
    const { calls } = mockApi(routes({ ...dip, "POST /api/sync/": (b) => ({ body: { results: b.ops.map((o: any) => ({ op_id: o.op_id, status: "applied", result: {} })) } }) }, manager));
    renderApp("/dip");
    await user.selectOptions(await screen.findByLabelText("Fuel received"), "PETROL");
    await user.type(screen.getByLabelText("Litres received"), "1000");
    expect(screen.queryByLabelText("Value (USD)")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save delivery" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Enter the purchase rate per litre.");
    await user.type(screen.getByLabelText("Purchase rate per litre (USD)"), "1,335");
    expect(screen.getByText(/Invoice total: USD 1\D?335\D00/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save delivery" }));
    await waitFor(() => expect(calls.find((c) => c.path === "/api/sync/")).toBeTruthy());
    expect(calls.find((c) => c.path === "/api/sync/")!.body.ops[0].payload).toMatchObject({ litres: "1000", purchase_rate: "1.335" });
  });
});
