import type { User } from "./types";

/** Screens an owner or manager can tick for a site supervisor (backend accounts/permissions.SCREENS). The server refuses
 *  anything not ticked; these helpers only keep the other screens out of the way. */
export type Screen = "today" | "dips" | "reports" | "alerts" | "approvals" | "expenses" | "pumps" | "prices" | "setup" | "shift" | "team";

/** Does this person see the screen? Owners and managers see every manager screen; attendants only work a shift. */
export function hasScreen(user: Pick<User, "role" | "screens"> | null | undefined, screen: Screen): boolean {
  if (!user) return false;
  if (user.role === "owner" || user.role === "manager") return screen !== "shift";
  if (user.role === "attendant") return screen === "shift";
  return user.role === "supervisor" && (user.screens ?? []).includes(screen);
}

/** A supervisor's menu, in the same order as a manager's. "/" is Today when ticked, else their shift. */
export function supervisorNav(user: Pick<User, "role" | "screens">, expenses: boolean): [string, string][] {
  const has = (s: Screen) => hasScreen(user, s);
  const nav: [string, string][] = [];
  if (has("today")) nav.push(["/", "Today"]);
  if (has("shift")) nav.push([has("today") ? "/shift" : "/", "Shift"]);
  if (has("dips")) nav.push(["/dip", "Dip & delivery"], ["/dip-history", "Dip history"]);
  if (has("expenses") && expenses) nav.push(["/expenses", "Expenses"]);
  if (has("reports")) nav.push(["/reports", "Reports"]);
  if (has("alerts")) nav.push(["/alerts", "Alerts"]);
  if (has("approvals")) nav.push(["/approvals", "Approvals"]);
  if (has("prices")) nav.push(["/prices", "Prices"]);
  if (has("pumps")) nav.push(["/pumps", "Pumps"]);
  if (has("setup")) nav.push(["/setup", "Setup"]);
  nav.push(["/settings", has("team") ? "Team" : "My account"]);
  return nav;
}
