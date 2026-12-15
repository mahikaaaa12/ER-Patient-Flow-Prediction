import { useEffect, useRef, useState } from "react";
import { Bell, Building2, ChevronDown, LogOut, Menu, PanelLeftOpen, Shield, UserCheck } from "lucide-react";
import { NOTIFICATIONS } from "./mockData";
import { useAuth } from "../context/AuthContext";
import { useMode } from "../context/ModeContext";
import { useModelMetadata } from "../context/ModelMetadataContext";
import { getAccountStatusMeta, getRoleDisplayMeta } from "./utils/rbac";

function NotificationsMenu() {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  const unreadCount = NOTIFICATIONS.filter((n) => n.unread).length;

  useEffect(() => {
    function onClick(e) {
      if (ref.current && !ref.current.contains(e.target)) setOpen(false);
    }
    document.addEventListener("mousedown", onClick);
    return () => document.removeEventListener("mousedown", onClick);
  }, []);

  return (
    <div className="relative" ref={ref}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-label="Notifications"
        aria-expanded={open}
        className="relative flex h-10 w-10 sm:h-9 sm:w-9 items-center justify-center rounded-xl border border-border bg-white/75 text-navy-muted transition-colors hover:bg-white hover:text-navy"
      >
        <Bell className="h-[18px] w-[18px]" strokeWidth={2.25} aria-hidden="true" />
        {unreadCount > 0 && (
          <span className="absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-red px-1 text-[10px] font-semibold text-white">
            {unreadCount}
          </span>
        )}
      </button>

      {open && (
        <div className="absolute right-0 z-30 mt-2 w-[calc(100vw-2rem)] max-w-[340px] rounded-xl border border-border bg-surface shadow-lift">
          <div className="border-b border-border px-4 py-3">
            <p className="text-[14px] font-semibold text-navy">Notifications</p>
          </div>
          <ul className="max-h-80 overflow-y-auto">
            {NOTIFICATIONS.map((n) => (
              <li key={n.id} className="border-b border-border px-4 py-3 last:border-b-0">
                <div className="flex items-start gap-2.5">
                  <span
                    className={`mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full ${
                      n.unread ? "bg-blue" : "bg-border-strong"
                    }`}
                  />
                  <div>
                    <p className="text-[13.5px] font-semibold text-navy">{n.title}</p>
                    <p className="mt-0.5 text-[12.5px] leading-relaxed text-navy-muted">{n.detail}</p>
                    <p className="mt-1 text-[11px] font-medium text-navy-soft">{n.time}</p>
                  </div>
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

function SystemStatus() {
  const { requestToggleMode, isRealMode } = useMode();
  const { health, loading, error, manifestVerified } = useModelMetadata();

  let status = { ok: false, label: "Model Status Unknown" };
  if (loading && !health) {
    status = { ok: true, label: "Checking ML System..." };
  } else if (error && !health) {
    status = { ok: false, label: "Backend Offline" };
  } else if (manifestVerified === false) {
    status = { ok: false, label: "Artifact Validation Failed" };
  } else if (health?.status === "healthy" && health?.artifacts_loaded && manifestVerified === true) {
    const anyDegraded = Object.values(health?.model_health || {}).some((s) => s !== "AVAILABLE");
    status = anyDegraded
      ? { ok: false, label: "Model Health Degraded" }
      : { ok: true, label: "Backend & Models Verified" };
  } else if (health) {
    status = { ok: false, label: "Backend Degraded" };
  }

  return (
    <div className="flex items-center gap-2">
      <button
        type="button"
        onClick={requestToggleMode}
        title={
          isRealMode
            ? "REAL Mode (Real-Data Pathway active). Click to switch to DEMO Mode (requires confirmation)."
            : "DEMO Mode (Simulated data active). Click to return to REAL Mode."
        }
        data-testid="mode-indicator-pill"
        className={`inline-flex min-h-9 sm:min-h-0 items-center gap-1.5 rounded-md px-2.5 py-1.5 sm:py-1 text-[11px] font-bold uppercase tracking-wider transition-all focus:outline-none focus:ring-1 focus:ring-blue ${
          isRealMode
            ? "border border-border-strong bg-bg text-navy hover:bg-surface"
            : "border border-amber/60 bg-amber-tint text-amber-dark hover:bg-amber/15"
        }`}
      >
        <span className={`h-2 w-2 rounded-full ${isRealMode ? "bg-navy" : "bg-amber"}`} />
        {isRealMode ? "REAL" : "DEMO"}
      </button>

      <span
        role="status"
        aria-label={`Backend and model health: ${status.label}`}
        title={`Backend and model health: ${status.label}`}
        className="inline-flex h-9 items-center gap-2 rounded-md px-1.5 text-[11px] font-medium text-navy-muted sm:px-2"
      >
        <span className={`h-2 w-2 shrink-0 rounded-full ${loading && !health ? "bg-blue animate-pulse" : status.ok ? "bg-green" : "bg-amber"}`} />
        <span className="hidden md:inline">{status.ok ? "Models loaded" : "Needs attention"}</span>
      </span>
    </div>
  );
}

function UserProfileMenu({ user, facilities, permissions, onLogout }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  const roleMeta = getRoleDisplayMeta(user?.role);
  const statusMeta = getAccountStatusMeta(user?.account_status);

  useEffect(() => {
    function onClick(e) {
      if (ref.current && !ref.current.contains(e.target)) setOpen(false);
    }
    document.addEventListener("mousedown", onClick);
    return () => document.removeEventListener("mousedown", onClick);
  }, []);

  return (
    <div className="relative flex items-center gap-1.5 sm:gap-2 border-l border-border pl-1.5 sm:pl-3" ref={ref}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-label="User profile and assigned role"
        aria-expanded={open}
        className="flex items-center gap-1.5 rounded-md bg-bg px-2 sm:px-2.5 py-1.5 sm:py-1 text-xs transition-colors hover:bg-surface border border-transparent hover:border-border"
      >
        <UserCheck className="h-3.5 w-3.5 text-blue shrink-0" aria-hidden="true" />
        <span className="max-w-[78px] sm:max-w-[120px] xl:max-w-[160px] truncate font-semibold text-navy">{user.full_name}</span>
        <span className={`whitespace-nowrap rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${roleMeta.badgeClass}`}>
          {roleMeta.label}
        </span>
        <ChevronDown className="hidden sm:block h-3 w-3 text-navy-soft" aria-hidden="true" />
      </button>

      {open && (
        <div className="absolute right-0 top-full z-40 mt-2 w-[min(320px,calc(100vw-1.5rem))] rounded-xl border border-border bg-surface p-4 shadow-lift">
          <div className="border-b border-border pb-3">
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <p className="truncate text-sm font-bold text-navy">{user.full_name}</p>
                <p className="truncate font-mono text-[11px] text-navy-soft">{user.email}</p>
              </div>
              <span className={`shrink-0 rounded px-2 py-0.5 text-[10px] font-bold uppercase ${statusMeta.badgeClass}`}>
                {statusMeta.label}
              </span>
            </div>
            {user.designation && (
              <p className="mt-1.5 text-xs font-medium text-navy-muted">Designation: {user.designation}</p>
            )}
          </div>

          <details className="mt-3 rounded-md border border-border">
            <summary className="cursor-pointer px-3 py-2 text-xs font-semibold text-navy-muted">
              Access details · {roleMeta.label}
            </summary>
            <div className="space-y-2.5 border-t border-border px-3 py-3 text-xs">
            <div>
              <span className="text-[10.5px] font-bold uppercase tracking-wider text-navy-soft block">
                Assigned RBAC Role
              </span>
              <div className="mt-1 flex items-center gap-2">
                <span className={`inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] font-bold uppercase ${roleMeta.badgeClass}`}>
                  <Shield className="h-3 w-3" aria-hidden="true" />
                  {roleMeta.label} ({roleMeta.code})
                </span>
              </div>
              <p className="mt-1 text-[11px] leading-relaxed text-navy-soft">{roleMeta.description}</p>
            </div>

            <div>
              <span className="text-[10.5px] font-bold uppercase tracking-wider text-navy-soft block">
                Authorized Hospitals ({facilities.length})
              </span>
              {facilities.length === 0 ? (
                <p className="mt-0.5 text-[11px] text-navy-muted">No hospital facilities assigned yet.</p>
              ) : (
                <div className="mt-1 flex flex-wrap gap-1">
                  {facilities.map((fac) => (
                    <span
                      key={fac.id}
                      className="rounded border border-border bg-bg px-2 py-0.5 font-mono text-[10.5px] font-semibold text-navy"
                    >
                      {fac.name} ({fac.code})
                    </span>
                  ))}
                </div>
              )}
            </div>

            <div>
              <span className="text-[10.5px] font-bold uppercase tracking-wider text-navy-soft block">
                Backend-Enforced Permissions ({permissions.length})
              </span>
              <div className="mt-1 flex max-h-20 flex-wrap gap-1 overflow-y-auto">
                {permissions.map((perm) => (
                  <span key={perm} className="rounded bg-bg px-1.5 py-0.5 font-mono text-[10px] text-navy-muted">
                    {perm}
                  </span>
                ))}
              </div>
            </div>
            </div>
          </details>
        </div>
      )}

      <button
        type="button"
        onClick={onLogout}
        aria-label="Sign out"
        title="Sign out of ERFlow"
        className="inline-flex h-10 sm:h-9 items-center gap-1.5 rounded-lg border border-border px-2.5 text-xs font-semibold text-navy-muted transition-colors hover:bg-bg hover:text-red"
      >
        <LogOut className="h-4 w-4 sm:h-3.5 sm:w-3.5" aria-hidden="true" />
        <span className="hidden sm:inline">Sign Out</span>
      </button>
    </div>
  );
}

export default function Header({ title, mobileMenuOpen = false, onOpenMobileSidebar, onToggleDesktopSidebar, sidebarCollapsed }) {
  const { user, facilities, permissions, activeFacilityId, setActiveFacilityId, logout } = useAuth();

  return (
    <header className="sticky top-0 z-20 flex flex-wrap items-center justify-between gap-2 border-b border-border bg-white/70 px-3 py-3 backdrop-blur-xl sm:gap-3 sm:px-6 sm:py-3.5">
      <div className="flex min-w-0 flex-1 items-center gap-2.5 sm:gap-3">
        <button
          type="button"
          onClick={onOpenMobileSidebar}
          aria-label="Open menu"
          aria-expanded={mobileMenuOpen}
          className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-border bg-white/75 text-navy-muted hover:bg-white lg:hidden"
        >
          <Menu className="h-5 w-5" strokeWidth={1.9} aria-hidden="true" />
        </button>

        {sidebarCollapsed && (
          <button
            type="button"
            onClick={onToggleDesktopSidebar}
            aria-label="Expand sidebar"
            className="hidden h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-border bg-white/75 text-navy-muted hover:bg-white lg:flex"
          >
            <PanelLeftOpen className="h-4 w-4" strokeWidth={1.9} aria-hidden="true" />
          </button>
        )}

        <div className="min-w-0">
          <h1 className="truncate text-[16px] font-bold tracking-tight text-navy sm:text-[18px]">
            {title}
          </h1>
        </div>
      </div>

      <div className="flex max-w-full flex-wrap items-center justify-end gap-1.5 sm:flex-nowrap sm:gap-2.5">
        <SystemStatus />
        <NotificationsMenu />
        {facilities.length > 0 && (
          <div className="hidden items-center gap-1.5 rounded-xl border border-border bg-white/75 px-2.5 py-1.5 text-xs sm:flex">
            <Building2 className="h-3.5 w-3.5 text-navy-soft" aria-hidden="true" />
            <select
              aria-label="Active facility"
              value={activeFacilityId || ""}
              onChange={(e) => setActiveFacilityId(e.target.value)}
              className="bg-transparent text-xs font-semibold text-navy focus:outline-none max-w-[130px] xl:max-w-[180px]"
            >
              {facilities.map((fac) => (
                <option key={fac.id} value={fac.id}>
                  {fac.name} ({fac.code})
                </option>
              ))}
            </select>
          </div>
        )}
        {user && (
          <UserProfileMenu
            user={user}
            facilities={facilities}
            permissions={permissions}
            onLogout={logout}
          />
        )}
      </div>

      {facilities.length > 0 && (
        <div className="flex w-full items-center gap-2 border-t border-border/60 pt-2 text-xs sm:hidden">
          <Building2 className="h-3.5 w-3.5 shrink-0 text-navy-soft" aria-hidden="true" />
          <select
            aria-label="Active facility mobile"
            value={activeFacilityId || ""}
            onChange={(e) => setActiveFacilityId(e.target.value)}
            className="min-h-9 flex-1 rounded border border-border bg-bg px-2 py-1 text-xs font-semibold text-navy focus:outline-none"
          >
            {facilities.map((fac) => (
              <option key={fac.id} value={fac.id}>
                {fac.name} ({fac.code})
              </option>
            ))}
          </select>
        </div>
      )}
    </header>
  );
}
