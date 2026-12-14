import { useEffect, useRef, useState } from "react";
import { Building2, RefreshCw, Shield, Users } from "lucide-react";
import PageHeader from "../components/PageHeader";
import PageCard from "../components/PageCard";
import { LoadingState, EmptyState, ErrorState } from "../components/OperationalStates";
import { canTriggerManualRetry } from "../utils/uiStates";
import { erflowApi } from "../../services/api";
import { isAbortError } from "../../services/apiError";
import { useAuth } from "../../context/AuthContext";

const AVAILABLE_ROLES = [
  "SUPER_ADMIN",
  "HOSPITAL_ADMIN",
  "ER_MANAGER",
  "DOCTOR",
  "NURSE",
  "DATA_ANALYST",
  "VIEWER",
];

export default function AccessGovernance() {
  const { user, hasPermission, isSuperAdmin, refreshUser } = useAuth();
  const canManageUsers = hasPermission("users:manage");
  const canAssignRoles = hasPermission("roles:assign");
  const canConfigFacilities = hasPermission("facilities:configure");
  const canViewAudit = hasPermission("monitoring:admin_view");
  const assignableRoles = isSuperAdmin
    ? AVAILABLE_ROLES
    : ["ER_MANAGER", "DOCTOR", "NURSE", "DATA_ANALYST", "VIEWER"];

  const [facilities, setFacilities] = useState([]);
  const [users, setUsers] = useState([]);
  const [auditEvents, setAuditEvents] = useState([]);
  const [loading, setLoading] = useState(true);
  const [message, setMessage] = useState(null);
  const [error, setError] = useState(null);
  const [consecutiveRetries, setConsecutiveRetries] = useState(0);
  const [bedEdits, setBedEdits] = useState({});
  const controllerRef = useRef(null);

  const loadData = async () => {
    if (controllerRef.current) {
      controllerRef.current.abort();
    }
    const controller = new AbortController();
    controllerRef.current = controller;
    setLoading(true);
    setError(null);
    try {
      const [facs, uList, logs] = await Promise.all([
        erflowApi.getFacilities({ signal: controller.signal }),
        canManageUsers ? erflowApi.adminListUsers({ signal: controller.signal }) : Promise.resolve(null),
        canViewAudit ? erflowApi.adminListAuditEvents(20, { signal: controller.signal }) : Promise.resolve(null),
      ]);
      if (controller.signal.aborted) return;

      setFacilities(Array.isArray(facs) ? facs : []);
      const map = {};
      (facs || []).forEach((f) => {
        map[f.id] = f.total_beds != null ? String(f.total_beds) : "";
      });
      setBedEdits(map);

      if (canManageUsers) {
        setUsers(Array.isArray(uList) ? uList : []);
      }
      if (canViewAudit) {
        setAuditEvents(Array.isArray(logs) ? logs : []);
      }
      setConsecutiveRetries(0);
    } catch (err) {
      if (isAbortError(err) || controller.signal.aborted) return;
      setError(err);
    } finally {
      if (!controller.signal.aborted) {
        setLoading(false);
      }
    }
  };

  useEffect(() => {
    loadData();
    return () => {
      if (controllerRef.current) {
        controllerRef.current.abort();
      }
    };
  }, [canManageUsers, canViewAudit]);

  const handleSaveBeds = async (facilityId) => {
    setMessage(null);
    setError(null);
    try {
      const val = Number(bedEdits[facilityId]);
      if (!Number.isFinite(val) || val <= 0) {
        setError("Total ER beds must be a positive number.");
        return;
      }
      await erflowApi.updateFacilityConfig(facilityId, { total_beds: val });
      setMessage(`Updated capacity for facility '${facilityId}'.`);
      await loadData();
      await refreshUser();
    } catch (err) {
      setError(err?.message || "Could not update facility configuration.");
    }
  };

  const handleRoleChange = async (userId, nextRole) => {
    setMessage(null);
    setError(null);
    try {
      await erflowApi.adminUpdateUserRole(userId, nextRole);
      setMessage(`Updated role to ${nextRole}.`);
      await loadData();
    } catch (err) {
      setError(err?.message || "Role update rejected.");
    }
  };

  const handleStatusToggle = async (targetUser) => {
    setMessage(null);
    setError(null);
    const next = targetUser.account_status === "ACTIVE" ? "DISABLED" : "ACTIVE";
    try {
      await erflowApi.adminUpdateUserStatus(targetUser.id, next);
      setMessage(`Updated ${targetUser.email} status to ${next}.`);
      await loadData();
    } catch (err) {
      setError(err?.message || "Account status update rejected.");
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Facility & Access Governance"
        subtitle={`Signed in as ${user?.full_name || "Operator"} (${user?.role || ""}) — Backend RBAC & facility isolation enforced`}
        action={
          <button
            type="button"
            onClick={loadData}
            disabled={loading}
            className="inline-flex items-center gap-2 rounded-lg border border-border bg-surface px-3.5 py-2 text-xs font-semibold text-navy hover:bg-bg"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} aria-hidden="true" />
            Refresh
          </button>
        }
      />

      {message && (
        <div className="rounded-lg border border-green/30 bg-green-tint px-4 py-2.5 text-sm font-medium text-green">
          {message}
        </div>
      )}
      {error && (
        <ErrorState
          error={error}
          title="Governance Operation Failed"
          onRetry={() => {
            if (!canTriggerManualRetry({ loading, consecutiveRetries })) return;
            setConsecutiveRetries((c) => c + 1);
            loadData();
          }}
          retryDisabled={!canTriggerManualRetry({ loading, consecutiveRetries })}
          retryLabel={consecutiveRetries >= 3 ? "Retry Limit Reached" : "Retry Load"}
        />
      )}

      <PageCard
        title="Authorized Facilities"
        subtitle="Configure ER operational bounds within explicitly authorized facilities"
        icon={Building2}
      >
        {loading && facilities.length === 0 ? (
          <LoadingState
            showSkeleton
            skeletonVariant="list"
            message="Loading authorized facilities and permissions..."
          />
        ) : facilities.length === 0 ? (
          <EmptyState
            title="No authorized facilities"
            description="No facility grants are assigned to your account yet."
          />
        ) : (
          <div className="divide-y divide-border">
            {facilities.map((fac) => (
              <div key={fac.id} className="flex flex-wrap items-center justify-between gap-4 py-3">
                <div>
                  <p className="text-sm font-semibold text-navy">
                    {fac.name} <span className="font-mono text-xs text-navy-soft">({fac.code})</span>
                  </p>
                  <p className="text-xs text-navy-soft">
                    ID: {fac.id} · Tolerance: ±{fac.occupancy_tolerance_pct}% · Acuity: {fac.severity_min}–{fac.severity_max}
                  </p>
                </div>
                {canConfigFacilities && (
                  <div className="flex items-center gap-2">
                    <label htmlFor={`beds-${fac.id}`} className="text-xs font-medium text-navy-muted">
                      Total Beds
                    </label>
                    <input
                      id={`beds-${fac.id}`}
                      type="number"
                      min="1"
                      value={bedEdits[fac.id] ?? ""}
                      onChange={(e) => setBedEdits((prev) => ({ ...prev, [fac.id]: e.target.value }))}
                      className="w-24 rounded-md border border-border bg-bg px-2.5 py-1.5 text-xs text-navy"
                    />
                    <button
                      type="button"
                      onClick={() => handleSaveBeds(fac.id)}
                      className="rounded-md bg-blue px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-dark"
                    >
                      Save
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </PageCard>

      {canManageUsers && (
        <PageCard title="User Roles & Status" subtitle="Manage operator RBAC role assignments and account state" icon={Users}>
          <div className="-mx-2 overflow-x-auto px-2">
            <table className="min-w-[580px] w-full text-left text-xs">
              <thead>
                <tr className="border-b border-border text-navy-soft uppercase">
                  <th className="py-2 pr-3">Operator</th>
                  <th className="py-2 pr-3">Role</th>
                  <th className="py-2 pr-3">Facilities</th>
                  <th className="py-2 pr-3">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {users.map((u) => (
                  <tr key={u.id}>
                    <td className="py-2.5 pr-3">
                      <p className="font-semibold text-navy">{u.full_name}</p>
                      <p className="text-navy-soft">{u.email}</p>
                    </td>
                    <td className="py-2.5 pr-3">
                      {canAssignRoles ? (
                        <select
                          value={u.role}
                          onChange={(e) => handleRoleChange(u.id, e.target.value)}
                          className="rounded border border-border bg-bg px-2 py-1 text-xs font-semibold text-navy"
                        >
                          {AVAILABLE_ROLES.map((r) => (
                            <option
                              key={r}
                              value={r}
                              disabled={!assignableRoles.includes(r) && u.role !== r}
                            >
                              {r}
                            </option>
                          ))}
                        </select>
                      ) : (
                        <span className="font-semibold text-navy">{u.role}</span>
                      )}
                    </td>
                    <td className="py-2.5 pr-3 text-navy-soft">
                      {(u.facilities || []).map((f) => f.id).join(", ") || "None"}
                    </td>
                    <td className="py-2.5 pr-3">
                      <button
                        type="button"
                        onClick={() => handleStatusToggle(u)}
                        className={`rounded px-2.5 py-1 text-[11px] font-bold uppercase ${
                          u.account_status === "ACTIVE"
                            ? "bg-green-tint text-green"
                            : "bg-red/10 text-red"
                        }`}
                      >
                        {u.account_status}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </PageCard>
      )}

      {canViewAudit && (
        <PageCard title="Authorization Audit Log" subtitle="Recent RBAC & facility access control events" icon={Shield}>
          {loading && auditEvents.length === 0 ? (
            <LoadingState compact message="Loading authorization audit log..." />
          ) : auditEvents.length === 0 ? (
            <EmptyState
              title="No audit events recorded"
              description="Authorization and access-control audit events will appear here when actions occur."
            />
          ) : (
            <div className="max-h-72 overflow-y-auto divide-y divide-border text-xs">
              {auditEvents.map((ev) => (
                <div key={ev.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                  <div>
                    <span className={`mr-2 font-bold ${ev.outcome === "DENIED" ? "text-red" : "text-green"}`}>
                      [{ev.outcome}]
                    </span>
                    <span className="font-semibold text-navy">{ev.event_type}</span>
                    {ev.details ? <span className="text-navy-soft"> — {ev.details}</span> : null}
                  </div>
                  <span className="font-mono text-[11px] text-navy-soft">{ev.actor_email || ev.actor_role || "system"}</span>
                </div>
              ))}
            </div>
          )}
        </PageCard>
      )}
    </div>
  );
}
