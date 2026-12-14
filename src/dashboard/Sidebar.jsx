import { NavLink } from "react-router-dom";
import {
  Activity,
  AlertTriangle,
  Bot,
  Clock,
  FileText,
  LayoutDashboard,
  PanelLeftClose,
  PanelLeftOpen,
  Server,
  Shield,
  TrendingUp,
  UserCog,
  Waves,
  X,
  Zap,
} from "lucide-react";
import { useAuth } from "../context/AuthContext";

export const NAV_ITEMS = [
  { to: "/dashboard", label: "Overview", icon: LayoutDashboard, end: true, requiredPermission: "dashboard:view" },
  { to: "/dashboard/orchestrator", label: "Operations Command Center", icon: Zap, requiredPermission: "action_queue:view" },
  { to: "/dashboard/forecast", label: "Patient Forecast", icon: TrendingUp, requiredPermission: "forecast:view" },
  { to: "/dashboard/waiting-time", label: "Waiting Time", icon: Clock, requiredPermission: "predictions:read" },
  { to: "/dashboard/crowding-risk", label: "Crowding Risk", icon: AlertTriangle, requiredPermission: "predictions:read" },
  { to: "/dashboard/flow-patterns", label: "Flow Patterns", icon: Activity, requiredPermission: "flow_patterns:view" },
  { to: "/dashboard/surge-detection", label: "Surge Detection", icon: Waves, requiredPermission: "surge:view" },
  { to: "/dashboard/scenario-simulator", label: "Scenario Simulator", icon: Zap, requiredPermission: "simulator:use" },
  { to: "/dashboard/monitoring", label: "Model Monitoring", icon: Server, requiredAnyPermissions: ["monitoring:view", "monitoring:admin_view"] },
  { to: "/dashboard/reports", label: "Operations Reports", icon: FileText, requiredPermission: "reports:view" },
  { to: "/dashboard/ai-assistant", label: "Operations Assistant", icon: Bot, requiredPermission: "chatbot:access" },
  { to: "/dashboard/users", label: "User Management", icon: UserCog, requiredPermission: "users:manage" },
  { to: "/dashboard/admin", label: "Facility & Access", icon: Shield, requiredAnyPermissions: ["facilities:configure", "system_settings:manage", "monitoring:admin_view", "users:manage"] },
];

function Logo({ collapsed }) {
  return (
    <div className={`flex items-center gap-2.5 px-1 ${collapsed ? "justify-center" : ""}`}>
      <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-blue text-white shadow-soft">
        <Activity className="h-4.5 w-4.5" strokeWidth={2.25} aria-hidden="true" />
      </span>
      {!collapsed && (
        <div className="leading-tight">
          <p className="text-[14.5px] font-bold tracking-tight text-white">ERFlow</p>
          <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-white/50">
            Clinical Operations
          </p>
        </div>
      )}
    </div>
  );
}

function NavItems({ collapsed, onNavigate }) {
  const { hasPermission, hasAnyPermission } = useAuth();
  const visibleItems = NAV_ITEMS.filter((item) => {
    if (item.requiredPermission && !hasPermission(item.requiredPermission)) return false;
    if (item.requiredAnyPermissions && !hasAnyPermission(item.requiredAnyPermissions)) return false;
    return true;
  });

  return (
    <nav aria-label="Primary navigation">
    <ul className="flex flex-col gap-1">
      {visibleItems.map(({ to, label, icon: Icon, end }) => (
        <li key={to}>
          <NavLink
            to={to}
            end={end}
            onClick={onNavigate}
            title={collapsed ? label : undefined}
            className={({ isActive }) =>
              `group flex min-h-[42px] lg:min-h-0 items-center gap-2.5 rounded-md px-2.5 py-2.5 lg:py-2 text-[13.5px] font-medium transition-colors ${
                collapsed ? "justify-center" : ""
              } ${
                isActive
                  ? "bg-white/12 text-white font-semibold shadow-xs"
                  : "text-white/65 hover:bg-white/6 hover:text-white"
              }`
            }
          >
            {({ isActive }) => (
              <>
                <span
                  className={`flex h-5 w-5 shrink-0 items-center justify-center ${
                    isActive ? "text-blue-tint" : "text-white/60 group-hover:text-white"
                  }`}
                >
                  <Icon className="h-4 w-4" strokeWidth={2} aria-hidden="true" />
                </span>
                {!collapsed && <span className="truncate">{label}</span>}
                {isActive && !collapsed && (
                  <span className="ml-auto h-1.5 w-1.5 shrink-0 rounded-full bg-blue" />
                )}
              </>
            )}
          </NavLink>
        </li>
      ))}
    </ul>
    </nav>
  );
}

// Desktop / tablet sidebar — collapsible, always present in layout flow.
export function DesktopSidebar({ collapsed, onToggleCollapsed }) {
  return (
    <aside
      className={`sticky top-0 hidden h-svh shrink-0 flex-col justify-between overflow-y-auto border-r border-white/10 bg-navy px-2.5 py-4 transition-[width] duration-200 lg:flex ${
        collapsed ? "w-[72px]" : "w-60"
      }`}
    >
      <div>
        <div className="mb-5 px-1">
          <Logo collapsed={collapsed} />
        </div>
        <NavItems collapsed={collapsed} />
      </div>

      <button
        type="button"
        onClick={onToggleCollapsed}
        aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
        className={`flex items-center gap-2.5 rounded-md px-2.5 py-2 text-[13px] font-medium text-white/60 transition-colors hover:bg-white/6 hover:text-white ${
          collapsed ? "justify-center" : ""
        }`}
      >
        {collapsed ? (
          <PanelLeftOpen className="h-4 w-4" strokeWidth={2} aria-hidden="true" />
        ) : (
          <>
            <PanelLeftClose className="h-4 w-4" strokeWidth={2} aria-hidden="true" />
            Collapse
          </>
        )}
      </button>
    </aside>
  );
}

// Mobile sidebar — slides in as an overlay drawer.
export function MobileSidebar({ open, onClose }) {
  return (
    <>
      <div
        className={`fixed inset-0 z-40 bg-navy/40 transition-opacity lg:hidden ${
          open ? "opacity-100" : "pointer-events-none opacity-0"
        }`}
        style={{ backdropFilter: open ? "blur(1px)" : undefined }}
        onClick={onClose}
        aria-hidden="true"
      />
      <aside
        className={`fixed inset-y-0 left-0 z-50 flex h-svh w-64 max-w-[85vw] flex-col justify-between overflow-y-auto bg-navy px-3 py-4 shadow-lift transition-transform duration-200 lg:hidden ${
          open ? "translate-x-0" : "-translate-x-full"
        }`}
        aria-hidden={!open}
        inert={!open}
        aria-label="Mobile primary navigation"
      >
        <div>
          <div className="mb-5 flex items-center justify-between px-1">
            <Logo collapsed={false} />
            <button
              type="button"
              onClick={onClose}
              aria-label="Close menu"
              className="flex h-10 w-10 items-center justify-center rounded-md text-white/75 hover:bg-white/10 hover:text-white"
            >
              <X className="h-5 w-5" aria-hidden="true" />
            </button>
          </div>
          <NavItems collapsed={false} onNavigate={onClose} />
        </div>
      </aside>
    </>
  );
}
