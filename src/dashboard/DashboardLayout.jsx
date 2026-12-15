import { useState } from "react";
import { Outlet, useLocation } from "react-router-dom";
import { DesktopSidebar, MobileSidebar } from "./Sidebar";
import Header from "./Header";
import {
  DemoModeConfirmModal,
  GlobalOperatingModeBanner,
} from "./components/OperatingModeIndicator";

const PAGE_META = {
  "/dashboard": {
    title: "Overview",
    subtitle: "Live snapshot of current ER demand and operational risk",
  },
  "/dashboard/orchestrator": {
    title: "Operations Command Center",
    subtitle: "Prioritized interventions and persistent operational action queue",
  },
  "/dashboard/forecast": {
    title: "Patient Forecast",
    subtitle: "Predicted patient arrivals and calibrated intervals across horizons",
  },
  "/dashboard/waiting-time": {
    title: "Waiting Time",
    subtitle: "Current and projected waiting times by triage level",
  },
  "/dashboard/crowding-risk": {
    title: "Crowding Risk",
    subtitle: "Department crowding risk score and contributing factors",
  },
  "/dashboard/flow-patterns": {
    title: "Flow Patterns",
    subtitle: "Detected demand patterns and typical patient flow stages",
  },
  "/dashboard/surge-detection": {
    title: "Surge Detection",
    subtitle: "Multi-signal surge monitoring for unexpected patient volume",
  },
  "/dashboard/scenario-simulator": {
    title: "Scenario Simulator",
    subtitle: "Isolated what-if stress testing without mutating live operational state",
  },
  "/dashboard/monitoring": {
    title: "Model Monitoring",
    subtitle: "Inference telemetry, latency performance, and input drift diagnostics",
  },
  "/dashboard/reports": {
    title: "Operations Reports",
    subtitle: "Exportable operational summaries and risk assessments",
  },
  "/dashboard/ai-assistant": {
    title: "Operations Assistant",
    subtitle: "Operational questions, predictions, and ER triage guidance",
  },
  "/dashboard/users": {
    title: "User Management",
    subtitle: "Approve registrations, assign clinical roles, and manage hospital user access",
  },
  "/dashboard/admin": {
    title: "Facility & Access Governance",
    subtitle: "Role assignments, facility capacity configuration, and audit events",
  },
};

export default function DashboardLayout() {
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const location = useLocation();

  const meta = PAGE_META[location.pathname] || PAGE_META["/dashboard"];

  return (
    <div className="aqua-page-bg flex min-h-svh w-full">
      <DesktopSidebar collapsed={collapsed} onToggleCollapsed={() => setCollapsed((v) => !v)} />
      <MobileSidebar open={mobileOpen} onClose={() => setMobileOpen(false)} />

      <div className="flex min-w-0 flex-1 flex-col">
        <Header
          title={meta.title}
          mobileMenuOpen={mobileOpen}
          onOpenMobileSidebar={() => setMobileOpen(true)}
          onToggleDesktopSidebar={() => setCollapsed((v) => !v)}
          sidebarCollapsed={collapsed}
        />
        <main className="min-w-0 flex-1 px-4 py-6 sm:px-6 sm:py-7 lg:px-9 lg:py-8">
          <div className="dashboard-content mx-auto w-full max-w-[1440px]">
            <GlobalOperatingModeBanner />
            <div className="dashboard-page">
              <Outlet />
            </div>
          </div>
        </main>
      </div>

      <DemoModeConfirmModal />
    </div>
  );
}
