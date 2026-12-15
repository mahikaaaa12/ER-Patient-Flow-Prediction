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
      <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-teal text-white shadow-soft">
        <Activity className="h-4.5 w-4.5" strokeWidth={2.25} aria-hidden="true" />
      </span>
      {!collapsed && (
        <div className="leading-tight">
          <p className="text-[15.5px] font-extrabold tracking-tight text-navy">ERFlow</p>
          <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-navy-soft">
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
              `group flex min-h-[42px] lg:min-h-0 items-center gap-2.5 rounded-xl px-3 py-2.5 lg:py-2.5 text-[13.5px] transition-all ${
                collapsed ? "justify-center" : ""
              } ${
                isActive
                  ? "bg-teal/12 text-[#003C50] font-semibold shadow-xs"
                  : "font-medium text-navy-muted hover:bg-white/75 hover:text-navy"
              }`
            }
          >
            {({ isActive }) => (
              <>
                <span
                  className={`flex h-5 w-5 shrink-0 items-center justify-center transition-colors ${
                    isActive ? "text-teal" : "text-navy-soft group-hover:text-teal"
                  }`}
                >
                  <Icon className="h-[17px] w-[17px]" strokeWidth={1.85} aria-hidden="true" />
                </span>
                {!collapsed && <span className="truncate">{label}</span>}
                {isActive && !collapsed && (
                  <span className="ml-auto h-1.5 w-1.5 shrink-0 rounded-full bg-teal" />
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

// Desktop / tablet sidebar — collapsible light frosted clinical rail.
export function DesktopSidebar({ collapsed, onToggleCollapsed }) {
  return (
    <aside
      className={`sticky top-0 hidden h-svh shrink-0 flex-col justify-between overflow-y-auto border-r border-border bg-white/75 backdrop-blur-xl px-3 py-5 transition-[width] duration-200 lg:flex ${
        collapsed ? "w-[74px]" : "w-[268px]"
      }`}
    >
      <div>
        <div className="mb-6 px-1">
          <Logo collapsed={collapsed} />
        </div>
        <NavItems collapsed={collapsed} />
      </div>

      <button
        type="button"
        onClick={onToggleCollapsed}
        aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
        className={`flex items-center gap-2.5 rounded-xl px-3 py-2.5 text-[13px] font-semibold text-navy-soft transition-colors hover:bg-white/80 hover:text-navy ${
          collapsed ? "justify-center" : ""
        }`}
      >
        {collapsed ? (
          <PanelLeftOpen className="h-4 w-4" strokeWidth={1.9} aria-hidden="true" />
        ) : (
          <>
            <PanelLeftClose className="h-4 w-4" strokeWidth={1.9} aria-hidden="true" />
            Collapse Navigation
          </>
        )}
      </button>
    </aside>
  );
}

// Mobile sidebar — slides in as an accessible frosted overlay drawer.
export function MobileSidebar({ open, onClose }) {
  return (
    <>
      <div
        className={`fixed inset-0 z-40 bg-navy/30 transition-opacity lg:hidden ${
          open ? "opacity-100" : "pointer-events-none opacity-0"
        }`}
        style={{ backdropFilter: open ? "blur(4px)" : undefined }}
        onClick={onClose}
        aria-hidden="true"
      />
      <aside
        className={`fixed inset-y-0 left-0 z-50 flex h-svh w-68 max-w-[85vw] flex-col justify-between overflow-y-auto border-r border-border bg-[#F4FBFB]/95 backdrop-blur-xl px-3.5 py-5 shadow-lift transition-transform duration-200 lg:hidden ${
          open ? "translate-x-0" : "-translate-x-full"
        }`}
        aria-hidden={!open}
        inert={!open}
        aria-label="Mobile primary navigation"
      >
        <div>
          <div className="mb-6 flex items-center justify-between px-1">
            <Logo collapsed={false} />
            <button
              type="button"
              onClick={onClose}
              aria-label="Close menu"
              className="flex h-10 w-10 items-center justify-center rounded-xl border border-border bg-white/75 text-navy-muted hover:bg-white hover:text-navy"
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
