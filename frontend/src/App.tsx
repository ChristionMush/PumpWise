import type { ReactNode } from "react";
import { useEffect, useState } from "react";
import { Link, Navigate, NavLink, Route, Routes, useLocation } from "react-router-dom";
import { api } from "./api";
import { hasScreen, supervisorNav, type Screen } from "./screens";
import { useAuth, useModule } from "./auth";
import { Footer } from "./components";
import { SyncBadge, Tutorial } from "./components2";
import { startAutoSync } from "./offline";
import Alerts from "./pages/Alerts";
import Approvals from "./pages/Approvals";
import Dashboard from "./pages/Dashboard";
import DayLog from "./pages/DayLog";
import Dip from "./pages/Dip";
import Expenses from "./pages/Expenses";
import FuelReport from "./pages/FuelReport";
import Import from "./pages/Import";
import DipHistory from "./pages/DipHistory";
import Prices from "./pages/Prices";
import Pumps from "./pages/Pumps";
import Reports from "./pages/Reports";
import Settings from "./pages/Settings";
import Setup from "./pages/Setup";
import Shift from "./pages/Shift";
import { t } from "./i18n";
import ChangePassword from "./pages/ChangePassword";
import CreateTenant from "./pages/CreateTenant";
import PlatformMarks from "./pages/PlatformMarks";
import PlatformReadings from "./pages/PlatformReadings";
import PlatformSupport from "./pages/PlatformSupport";
import Home from "./pages/Home";
import Login from "./pages/Login";
import PlatformTenants from "./pages/PlatformTenants";
import TenantDetail from "./pages/TenantDetail";

// Attendants record meters and their own cash only. Dips and deliveries (PLAN.md rule 11) and assigning pumps are for
// managers and owners; the server refuses attendants anyway, this just keeps the screens out of their way.
const NAV: Record<string, [string, string][]> = {
  owner: [["/", "Today"], ["/dip", "Dip & delivery"], ["/dip-history", "Dip history"], ["/reports", "Reports"], ["/alerts", "Alerts"], ["/approvals", "Approvals"], ["/prices", "Prices"], ["/pumps", "Pumps"], ["/setup", "Setup"], ["/import", "Import"], ["/settings", "Settings"]],
  manager: [["/", "Today"], ["/dip", "Dip & delivery"], ["/dip-history", "Dip history"], ["/reports", "Reports"], ["/alerts", "Alerts"], ["/approvals", "Approvals"], ["/prices", "Prices"], ["/pumps", "Pumps"], ["/setup", "Setup"], ["/settings", "Team"]],
  attendant: [["/", "Shift"]],
};

/** A business with expenses: the Expenses screen, before Reports. */
function withExpenses(nav: [string, string][]): [string, string][] {
  const at = nav.findIndex(([to]) => to === "/reports");
  const item: [string, string] = ["/expenses", "Expenses"];
  return at < 0 ? [...nav, item] : [...nav.slice(0, at), item, ...nav.slice(at)];
}

/** The owner of a business with the Fuel report: its screen, after Reports. */
function withFuelReport(nav: [string, string][]): [string, string][] {
  const at = nav.findIndex(([to]) => to === "/reports") + 1;
  return [...nav.slice(0, at), ["/fuel-report", "Fuel report"], ...nav.slice(at)];
}

/** Alerts needing attention (and, for the owner, resolutions to review), refreshed when the page changes. */
function useAlertCount(enabled: boolean) {
  const [count, setCount] = useState(0);
  const { pathname } = useLocation();
  useEffect(() => {
    if (!enabled) return;
    api<{ open: number; awaiting_approval: number; to_review: number }>("/api/alerts/summary/")
      .then((s) => setCount(s.open + s.awaiting_approval + s.to_review)).catch(() => undefined);
  }, [enabled, pathname]);
  return count;
}

/** Ends of shift to approve (and, for the owner, undo requests to answer), refreshed when the page changes and every minute. */
function useApprovalCount(enabled: boolean) {
  const [count, setCount] = useState(0);
  const { pathname } = useLocation();
  useEffect(() => {
    if (!enabled) return;
    const load = () => void api<{ ends: number; undos: number }>("/api/approvals/summary/").then((s) => setCount(s.ends + s.undos)).catch(() => undefined);
    load();
    const timer = setInterval(load, 60000); // someone may be standing at the pump waiting for a yes
    return () => clearInterval(timer);
  }, [enabled, pathname]);
  return count;
}

function Shell({ children }: { children: ReactNode }) {
  const { user, tenant, branding, billing, logout } = useAuth();
  const expenses = useModule("expenses");
  const fuelReport = useModule("fuel_report");
  const [tutorial, setTutorial] = useState(() => user?.role === "attendant" && !localStorage.getItem("fs_tutorial_done"));
  useEffect(() => (user && user.role !== "platform_admin" ? startAutoSync() : undefined), [user]);
  const name = branding?.display_name || tenant?.name || t("appName");
  const base = user ? NAV[user.role] : undefined;
  // attendants add their expenses at the end of their shift; managers and owners record theirs on the Expenses screen
  const menu = user?.role === "supervisor" ? supervisorNav(user, Boolean(expenses))
    : base && expenses && user?.role !== "attendant" ? withExpenses(base) : base;
  const nav = menu && fuelReport && user?.role === "owner" ? withFuelReport(menu) : menu;
  const alertCount = useAlertCount(hasScreen(user, "alerts"));
  const approvalCount = useApprovalCount(hasScreen(user, "approvals"));
  const counts: Record<string, number> = { "/alerts": alertCount, "/approvals": approvalCount };
  return (
    <div className="app">
      <header className="header">
        <img className="logo" src={branding?.logo_url || "/icon-192.png"} alt="" />
        <Link to="/" className="brand">{name}</Link>
        {user && user.role !== "platform_admin" && <SyncBadge />}
        <span className="who">{user?.full_name}</span>
        <button className="link" onClick={() => void logout()}>{t("common.signOut")}</button>
      </header>
      {tenant?.is_demo && <div className="banner demo" role="status">Demo data{tenant.trial_expires_at ? ` · trial until ${tenant.trial_expires_at}` : ""}. Nothing here is a real business.</div>}
      {billing && billing.level !== "info" && <div className={`banner ${billing.level}`} role="status">{billing.message}</div>}
      {nav && <nav className="nav" aria-label="Main">{nav.map(([to, label]) => <NavLink key={to} to={to} end={to === "/"}>{label}{counts[to] ? <span className="count" aria-label={`${counts[to]} to look at`}>{counts[to]}</span> : null}</NavLink>)}</nav>}
      <main className="main">{children}</main>
      <Footer />
      {tutorial && <Tutorial onDone={() => { localStorage.setItem("fs_tutorial_done", "1"); setTutorial(false); }} />}
    </div>
  );
}

/** `managers`: owners and managers only. `screen`: owners, managers, and site supervisors given that screen. */
function Private({ children, platform = false, managers = false, screen }: { children: ReactNode; platform?: boolean; managers?: boolean; screen?: Screen }) {
  const { user, loading } = useAuth();
  const { pathname } = useLocation();
  if (loading) return <p className="center muted">{t("common.loading")}</p>;
  if (!user) return <Navigate to="/login" replace />;
  if (user.must_change_password && pathname !== "/change-password") return <Navigate to="/change-password" replace />;
  if (platform && user.role !== "platform_admin") return <Navigate to="/" replace />;
  if (managers && user.role !== "owner" && user.role !== "manager") return <Navigate to="/" replace />;
  if (screen && !hasScreen(user, screen)) return <Navigate to="/" replace />;
  return <Shell>{children}</Shell>;
}

export default function App() {
  const { user } = useAuth();
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/change-password" element={<Private><ChangePassword /></Private>} />
      <Route path="/dashboard" element={<Private><Dashboard /></Private>} />
      <Route path="/shift" element={<Private><Shift /></Private>} />
      <Route path="/dip" element={<Private screen="dips"><Dip /></Private>} />
      <Route path="/dip-history" element={<Private screen="dips"><DipHistory /></Private>} />
      <Route path="/expenses" element={<Private><Expenses /></Private>} />
      <Route path="/pumps" element={<Private screen="pumps"><Pumps /></Private>} />
      <Route path="/reports" element={<Private screen="reports"><Reports /></Private>} />
      <Route path="/fuel-report" element={<Private managers><FuelReport /></Private>} />
      <Route path="/day-log" element={<Private managers><DayLog /></Private>} />
      <Route path="/alerts" element={<Private screen="alerts"><Alerts /></Private>} />
      <Route path="/approvals" element={<Private screen="approvals"><Approvals /></Private>} />
      <Route path="/prices" element={<Private screen="prices"><Prices /></Private>} />
      <Route path="/setup" element={<Private screen="setup"><Setup /></Private>} />
      <Route path="/settings" element={<Private><Settings /></Private>} />
      <Route path="/import" element={<Private><Import /></Private>} />
      <Route path="/platform" element={<Private platform><PlatformTenants /></Private>} />
      <Route path="/platform/new" element={<Private platform><CreateTenant /></Private>} />
      <Route path="/platform/marks" element={<Private platform><PlatformMarks /></Private>} />
      <Route path="/platform/tenants/:id" element={<Private platform><TenantDetail /></Private>} />
      <Route path="/platform/tenants/:id/support" element={<Private platform><PlatformSupport /></Private>} />
      <Route path="/platform/tenants/:id/readings" element={<Private platform><PlatformReadings /></Private>} />
      <Route
        path="/"
        element={user?.role === "platform_admin" ? <Navigate to="/platform" replace /> : <Private><Home /></Private>}
      />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
