import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Building2,
  CheckCircle2,
  RefreshCw,
  Search,
  Shield,
  ShieldAlert,
  UserCheck,
  UserCog,
  UserX,
  Users,
  X,
} from "lucide-react";
import PageHeader from "../components/PageHeader";
import PageCard from "../components/PageCard";
import { EmptyState, ErrorState, LoadingState } from "../components/OperationalStates";
import { useAuth } from "../../context/AuthContext";
import { erflowApi } from "../../services/api";
import { isAbortError } from "../../services/apiError";
import {
  CANONICAL_ROLES,
  canActorManageTargetUser,
  getAccountStatusMeta,
  getAssignableRolesForActor,
  getRoleDisplayMeta,
  normalizeRoleName,
} from "../utils/rbac";

const STATUS_FILTER_OPTIONS = [
  { id: "ALL", label: "All Account Statuses" },
  { id: "ACTIVE", label: "Active" },
  { id: "SUSPENDED", label: "Suspended" },
  { id: "DISABLED", label: "Disabled" },
];

function formatDateShort(iso) {
  if (!iso) return "Never";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export default function UserManagement() {
  const { user, facilities: myFacilities, isSuperAdmin, refreshUser } = useAuth();
  const [users, setUsers] = useState([]);
  const [allFacilities, setAllFacilities] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [bannerMsg, setBannerMsg] = useState(null);
  const [submittingId, setSubmittingId] = useState(null);

  // Directory filters
  const [searchTerm, setSearchTerm] = useState("");
  const [facilityFilter, setFacilityFilter] = useState("ALL");
  const [roleFilter, setRoleFilter] = useState("ALL");
  const [statusFilter, setStatusFilter] = useState("ALL");

  // Modal state for Approve / Edit Role & Hospitals
  const [activeModal, setActiveModal] = useState(null); // { mode: 'edit', target: userObj }
  const [modalRole, setModalRole] = useState("VIEWER");
  const [modalDesignation, setModalDesignation] = useState("");
  const [modalFacilityIds, setModalFacilityIds] = useState([]);

  // Explicit confirmation modal before sensitive operations (Reject, Suspend, Reactivate)
  const [confirmAction, setConfirmAction] = useState(null); // { type: 'suspend' | 'reactivate', target: userObj }
  const [confirmReason, setConfirmReason] = useState("");

  const controllerRef = useRef(null);
  const assignableRoles = useMemo(() => getAssignableRolesForActor(user?.role), [user?.role]);

  const loadUsersAndFacilities = useCallback(async () => {
    if (controllerRef.current) {
      controllerRef.current.abort();
    }
    const controller = new AbortController();
    controllerRef.current = controller;
    setLoading(true);
    setError(null);

    try {
      const [userList, facList] = await Promise.all([
        erflowApi.adminListUsers(
          {
            search: searchTerm.trim() || undefined,
            facility_id: facilityFilter,
            assigned_role: roleFilter,
            account_status: statusFilter,
          },
          { signal: controller.signal }
        ),
        erflowApi.getFacilities({ signal: controller.signal }),
      ]);
      if (controller.signal.aborted) return;
      setUsers(Array.isArray(userList) ? userList : []);
      setAllFacilities(Array.isArray(facList) ? facList : myFacilities || []);
    } catch (err) {
      if (isAbortError(err) || controller.signal.aborted) return;
      setError(err);
    } finally {
      if (!controller.signal.aborted) {
        setLoading(false);
      }
    }
  }, [searchTerm, facilityFilter, roleFilter, statusFilter, myFacilities]);

  useEffect(() => {
    loadUsersAndFacilities();
    return () => {
      if (controllerRef.current) {
        controllerRef.current.abort();
      }
    };
  }, [loadUsersAndFacilities]);

  const summary = useMemo(() => {
    const total = users.length;
    const active = users.filter((u) => u.account_status === "ACTIVE").length;
    const suspendedOrDisabled = users.filter((u) =>
      ["SUSPENDED", "DISABLED"].includes(u.account_status)
    ).length;
    return { total, active, suspendedOrDisabled };
  }, [users]);

  const openEditModal = (target) => {
    const canonTargetRole = normalizeRoleName(target.assigned_role || target.role);
    setModalRole(assignableRoles.includes(canonTargetRole) ? canonTargetRole : assignableRoles[0] || "VIEWER");
    setModalDesignation(target.designation || "");
    setModalFacilityIds((target.facilities || []).map((f) => f.id));
    setActiveModal({ mode: "edit", target });
  };

  const toggleModalFacility = (fid) => {
    setModalFacilityIds((prev) =>
      prev.includes(fid) ? prev.filter((id) => id !== fid) : [...prev, fid]
    );
  };

  const handleConfirmModal = async (e) => {
    e.preventDefault();
    if (!activeModal || submittingId) return;
    const { mode, target } = activeModal;
    setSubmittingId(target.id);
    setError(null);
    setBannerMsg(null);

    try {
      await erflowApi.adminUpdateUserRole(target.id, {
        role: modalRole,
        assigned_role: modalRole,
        designation: modalDesignation.trim() || null,
        facility_ids: modalFacilityIds,
        primary_facility_id: modalFacilityIds[0] || null,
      });
      setBannerMsg(`Updated ${target.full_name} role and hospital access.`);
      setActiveModal(null);
      await loadUsersAndFacilities();
      await refreshUser();
    } catch (err) {
      setError(err);
    } finally {
      setSubmittingId(null);
    }
  };

  const openSensitiveConfirmation = (type, target) => {
    const defaultReason = type === "suspend" ? "Account suspended by administrator." : "Account reactivated by administrator.";
    setConfirmReason(defaultReason);
    setConfirmAction({ type, target });
  };

  const handleExecuteConfirmedAction = async (e) => {
    e.preventDefault();
    if (!confirmAction || submittingId) return;
    const { type, target } = confirmAction;
    const reasonText = confirmReason.trim() || null;

    setSubmittingId(target.id);
    setError(null);
    setBannerMsg(null);
    try {
      if (type === "suspend") {
        await erflowApi.adminSuspendUser(target.id, reasonText);
        setBannerMsg(`Suspended account for ${target.email}.`);
      } else {
        await erflowApi.adminReactivateUser(target.id, reasonText);
        setBannerMsg(`Reactivated account for ${target.email}.`);
      }
      setConfirmAction(null);
      await loadUsersAndFacilities();
    } catch (err) {
      setError(err);
    } finally {
      setSubmittingId(null);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        section="ADMINISTRATION & RBAC"
        title="User Management & Role Assignment"
        subtitle={
          isSuperAdmin
            ? "Global Super Admin console — manage Hospital Admins, assign roles, and audit account status across all hospitals."
            : "Hospital Admin console — assign clinical/operational roles and manage accounts strictly within your authorized hospitals."
        }
        action={
          <button
            type="button"
            onClick={loadUsersAndFacilities}
            disabled={loading}
            className="inline-flex items-center gap-2 rounded-lg border border-border bg-surface px-3.5 py-2 text-xs font-semibold text-navy hover:bg-bg disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} aria-hidden="true" />
            Refresh Directory
          </button>
        }
      />

      {bannerMsg && (
        <div
          role="status"
          aria-live="polite"
          className="flex items-center justify-between gap-2 rounded-lg border border-green/30 bg-green-tint px-4 py-2.5 text-sm font-medium text-green"
        >
          <div className="flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{bannerMsg}</span>
          </div>
          <button type="button" onClick={() => setBannerMsg(null)} aria-label="Dismiss notice">
            <X className="h-4 w-4" />
          </button>
        </div>
      )}

      {error && (
        <ErrorState
          error={error}
          title="User Management Operation Failed"
          onRetry={loadUsersAndFacilities}
        />
      )}

      {/* Summary Cards */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div className="rounded-lg border border-border bg-surface p-4 shadow-soft">
          <div className="flex items-center justify-between text-xs font-bold uppercase tracking-wider text-navy-soft">
            <span>Visible Accounts</span>
            <Users className="h-4 w-4 text-blue" aria-hidden="true" />
          </div>
          <p className="mt-2 font-mono text-2xl font-bold text-navy">{summary.total}</p>
        </div>
        <div className="rounded-lg border border-border bg-surface p-4 shadow-soft">
          <div className="flex items-center justify-between text-xs font-bold uppercase tracking-wider text-green">
            <span>Active Staff</span>
            <UserCheck className="h-4 w-4 text-green" aria-hidden="true" />
          </div>
          <p className="mt-2 font-mono text-2xl font-bold text-navy">{summary.active}</p>
        </div>
        <div className="rounded-lg border border-border bg-surface p-4 shadow-soft">
          <div className="flex items-center justify-between text-xs font-bold uppercase tracking-wider text-red">
            <span>Suspended / Inactive</span>
            <ShieldAlert className="h-4 w-4 text-red" aria-hidden="true" />
          </div>
          <p className="mt-2 font-mono text-2xl font-bold text-navy">{summary.suspendedOrDisabled}</p>
        </div>
      </div>

      {/* Filters & User Directory */}
      <PageCard
        title="Registered Users"
        subtitle="Role promotion rules and hospital boundaries are enforced server-side on every request"
        icon={UserCog}
      >
        <div className="mb-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-6">
          <div className="relative sm:col-span-2 lg:col-span-2">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-navy-soft" aria-hidden="true" />
            <input
              type="search"
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
              placeholder="Search by name, email, hospital, or designation..."
              aria-label="Search users"
              className="w-full rounded-lg border border-border bg-bg py-2 pl-9 pr-3 text-xs font-medium text-navy focus:border-blue focus:outline-none"
            />
          </div>

          <select
            aria-label="Filter by hospital"
            value={facilityFilter}
            onChange={(e) => setFacilityFilter(e.target.value)}
            className="rounded-lg border border-border bg-bg px-3 py-2 text-xs font-semibold text-navy focus:border-blue focus:outline-none"
          >
            <option value="ALL">All Hospitals</option>
            {allFacilities.map((fac) => (
              <option key={fac.id} value={fac.id}>
                {fac.name} ({fac.code})
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by assigned role"
            value={roleFilter}
            onChange={(e) => setRoleFilter(e.target.value)}
            className="rounded-lg border border-border bg-bg px-3 py-2 text-xs font-semibold text-navy focus:border-blue focus:outline-none"
          >
            <option value="ALL">All Assigned Roles</option>
            {CANONICAL_ROLES.map((r) => (
              <option key={r} value={r}>
                Asgn: {getRoleDisplayMeta(r).label}
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by account status"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="rounded-lg border border-border bg-bg px-3 py-2 text-xs font-semibold text-navy focus:border-blue focus:outline-none"
          >
            {STATUS_FILTER_OPTIONS.map((opt) => (
              <option key={opt.id} value={opt.id}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>

        {loading && users.length === 0 ? (
          <LoadingState
            showSkeleton
            skeletonVariant="table"
            message="Loading registered accounts and hospital role assignments..."
          />
        ) : users.length === 0 ? (
          <EmptyState
            title="No matching user accounts"
            message="No registered accounts match your current search or hospital/role/status filter."
          />
        ) : (
          <div className="-mx-2 overflow-x-auto px-2">
            <table className="min-w-[1040px] w-full text-left text-xs">
              <thead>
                <tr className="border-b border-border bg-bg text-[11px] font-bold uppercase tracking-wider text-navy-soft">
                  <th className="py-2.5 px-3">User & Designation</th>
                  <th className="py-2.5 px-3">Registered Role</th>
                  <th className="py-2.5 px-3">Assigned Role</th>
                  <th className="py-2.5 px-3">Hospitals</th>
                  <th className="py-2.5 px-3">Status</th>
                  <th className="py-2.5 px-3">Account Activity</th>
                  <th className="py-2.5 px-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {users.map((u) => {
                  const reqRoleMeta = u.requested_role ? getRoleDisplayMeta(u.requested_role) : getRoleDisplayMeta(u.assigned_role || u.role);
                  const roleMeta = getRoleDisplayMeta(u.assigned_role || u.role);
                  const statusMeta = getAccountStatusMeta(u.account_status);
                  const isSelf = u.id === user?.id;
                  const canManage = canActorManageTargetUser(user, u);
                  const isBusy = submittingId === u.id;

                  return (
                    <tr key={u.id} className="hover:bg-bg/50 transition-colors">
                      <td className="py-3 px-3 align-top">
                        <p className="font-semibold text-navy">
                          {u.full_name}
                          {isSelf && (
                            <span className="ml-1.5 rounded bg-blue-tint px-1.5 py-0.5 text-[10px] font-bold text-blue uppercase">
                              You
                            </span>
                          )}
                        </p>
                        <p className="font-mono text-[11px] text-navy-soft">{u.email}</p>
                        {u.designation && (
                          <p className="mt-0.5 text-[11px] text-navy-muted">{u.designation}</p>
                        )}
                      </td>

                      <td className="py-3 px-3 align-top">
                        {reqRoleMeta ? (
                          <>
                            <span className="inline-block rounded border border-border bg-bg px-2 py-0.5 text-[10.5px] font-semibold text-navy uppercase">
                              {reqRoleMeta.label}
                            </span>
                            <span className="mt-1 block font-mono text-[10px] text-navy-soft">{reqRoleMeta.code}</span>
                          </>
                        ) : (
                          <span className="text-[11px] text-navy-soft">Not specified</span>
                        )}
                      </td>

                      <td className="py-3 px-3 align-top">
                        <span className={`inline-block rounded px-2 py-0.5 text-[10.5px] font-bold uppercase ${roleMeta.badgeClass}`}>
                          {roleMeta.label}
                        </span>
                        <span className="mt-1 block font-mono text-[10px] text-navy-soft">{roleMeta.code}</span>
                      </td>

                      <td className="py-3 px-3 align-top">
                        {u.facilities && u.facilities.length > 0 ? (
                          <div className="flex flex-wrap gap-1">
                            {u.facilities.map((f) => (
                              <span
                                key={f.id}
                                className="inline-flex items-center gap-1 rounded border border-border bg-bg px-2 py-0.5 font-mono text-[10.5px] text-navy"
                              >
                                <Building2 className="h-3 w-3 text-navy-soft" aria-hidden="true" />
                                {f.code}
                              </span>
                            ))}
                          </div>
                        ) : (
                          <span className="text-[11px] text-navy-muted">No active hospital grants</span>
                        )}
                        {(u.requested_hospital_name || u.requested_hospital_id) && (
                          <p className="mt-1 text-[10.5px] text-navy-soft">
                            Requested: {u.requested_hospital_name || u.requested_hospital_id}
                          </p>
                        )}
                      </td>

                      <td className="py-3 px-3 align-top">
                        <span className={`inline-block rounded px-2 py-0.5 text-[10.5px] font-bold uppercase ${statusMeta.badgeClass}`}>
                          {statusMeta.label}
                        </span>
                        {u.status_reason && (
                          <p className="mt-1 max-w-[180px] truncate text-[10.5px] text-navy-soft" title={u.status_reason}>
                            {u.status_reason}
                          </p>
                        )}
                      </td>

                      <td className="py-3 px-3 align-top text-[11px] text-navy-soft space-y-1">
                        <p>
                          <span className="font-semibold text-navy-muted">Registered:</span>{" "}
                          <span className="font-mono">{formatDateShort(u.created_at)}</span>
                        </p>
                        {u.last_login_at && (
                          <p>
                            <span className="font-semibold text-navy-muted">Last login:</span>{" "}
                            <span className="font-mono">{formatDateShort(u.last_login_at)}</span>
                          </p>
                        )}
                      </td>

                      <td className="py-3 px-3 align-top text-right">
                        {isSelf ? (
                          <span className="text-[11px] font-medium text-navy-soft">
                            Self-modification locked
                          </span>
                        ) : !canManage ? (
                          <span className="inline-flex items-center gap-1 text-[11px] font-medium text-navy-soft">
                            <Shield className="h-3 w-3" aria-hidden="true" />
                            Super Admin required
                          </span>
                        ) : (
                          <div className="flex flex-wrap justify-end gap-1.5">
                            <>
                              <button type="button" disabled={isBusy} onClick={() => openEditModal(u)} className="rounded border border-blue/40 bg-blue-tint px-2.5 py-1 text-[11px] font-bold text-blue hover:bg-blue/15 disabled:opacity-50">Edit Role / Hospitals</button>
                              <button type="button" disabled={isBusy} onClick={() => openSensitiveConfirmation(u.account_status === "ACTIVE" ? "suspend" : "reactivate", u)} className={`inline-flex items-center gap-1 rounded border px-2.5 py-1 text-[11px] font-bold disabled:opacity-50 ${u.account_status === "ACTIVE" ? "border-red/30 bg-red/5 text-red hover:bg-red/10" : "border-green/30 bg-green-tint text-green hover:bg-green/15"}`}>
                                {u.account_status === "ACTIVE" ? <><UserX className="h-3 w-3" aria-hidden="true" />Suspend</> : <><UserCheck className="h-3 w-3" aria-hidden="true" />Reactivate</>}
                              </button>
                            </>
                          </div>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </PageCard>

      {/* Approve / Edit Role Modal */}
      {activeModal && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="rbac-modal-title"
          className="fixed inset-0 z-50 flex items-center justify-center bg-navy/60 p-4 backdrop-blur-xs"
        >
          <form
            onSubmit={handleConfirmModal}
            className="w-full max-w-lg rounded-xl border border-border bg-surface p-5 shadow-lift space-y-4"
          >
            <div className="flex items-start justify-between border-b border-border pb-3">
              <div>
                <h3 id="rbac-modal-title" className="text-base font-bold text-navy">
                  Modify Assigned Role & Hospital Access
                </h3>
                <p className="text-xs text-navy-soft mt-0.5">
                  {activeModal.target.full_name} ({activeModal.target.email})
                </p>
              </div>
              <button
                type="button"
                onClick={() => setActiveModal(null)}
                aria-label="Close modal"
                className="rounded p-1 text-navy-soft hover:bg-bg hover:text-navy"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {activeModal.target.requested_role && (
              <div className="rounded-lg border border-border bg-bg px-3 py-2 text-xs text-navy-muted">
                <span className="font-semibold text-navy">Applicant Requested Role:</span>{" "}
                <span className="font-mono font-bold text-navy">{activeModal.target.requested_role}</span>
                {!assignableRoles.includes(normalizeRoleName(activeModal.target.requested_role)) && (
                  <p className="mt-1 text-[11px] text-amber-dark font-medium">
                    Requested role requires Super Admin authority. Choose an authorized role below or escalate to Super Admin.
                  </p>
                )}
              </div>
            )}

            <div>
              <label htmlFor="modal-role-select" className="block text-xs font-bold uppercase tracking-wide text-navy-muted mb-1">
                Verified Assigned Role
              </label>
              <select
                id="modal-role-select"
                value={modalRole}
                onChange={(e) => setModalRole(e.target.value)}
                className="w-full rounded-lg border border-border bg-bg px-3 py-2 text-xs font-semibold text-navy focus:border-blue focus:outline-none"
              >
                {assignableRoles.map((r) => (
                  <option key={r} value={r}>
                    {getRoleDisplayMeta(r).label} ({r})
                  </option>
                ))}
              </select>
              <p className="mt-1 text-[11px] text-navy-soft">{getRoleDisplayMeta(modalRole).description}</p>
            </div>

            <div>
              <label htmlFor="modal-designation" className="block text-xs font-bold uppercase tracking-wide text-navy-muted mb-1">
                Designation (Optional)
              </label>
              <input
                id="modal-designation"
                type="text"
                value={modalDesignation}
                onChange={(e) => setModalDesignation(e.target.value)}
                placeholder="e.g. Senior Attending Physician"
                className="w-full rounded-lg border border-border bg-bg px-3 py-2 text-xs text-navy focus:border-blue focus:outline-none"
              />
            </div>

            <div>
              <span className="block text-xs font-bold uppercase tracking-wide text-navy-muted mb-1.5">
                Authorized Hospitals / Facilities
              </span>
              <div className="max-h-36 space-y-1.5 overflow-y-auto rounded-lg border border-border bg-bg p-2.5">
                {allFacilities.map((fac) => (
                  <label key={fac.id} className="flex items-center gap-2 text-xs text-navy cursor-pointer">
                    <input
                      type="checkbox"
                      checked={modalFacilityIds.includes(fac.id)}
                      onChange={() => toggleModalFacility(fac.id)}
                      className="rounded border-border text-blue focus:ring-blue"
                    />
                    <span className="font-semibold">{fac.name}</span>
                    <span className="font-mono text-[10.5px] text-navy-soft">({fac.code})</span>
                  </label>
                ))}
              </div>
            </div>

            <div className="flex justify-end gap-2 border-t border-border pt-3">
              <button
                type="button"
                onClick={() => setActiveModal(null)}
                className="rounded-lg border border-border bg-bg px-3.5 py-2 text-xs font-semibold text-navy hover:bg-surface"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={submittingId === activeModal.target.id}
                className="rounded-lg bg-blue px-4 py-2 text-xs font-semibold text-white hover:bg-blue-dark disabled:opacity-50"
              >
                {submittingId === activeModal.target.id ? "Saving..." : "Confirm Role & Hospital Access"}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Confirmation Modal for Suspend / Reactivate */}
      {confirmAction && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="rbac-confirm-title"
          className="fixed inset-0 z-50 flex items-center justify-center bg-navy/60 p-4 backdrop-blur-xs"
        >
          <form
            onSubmit={handleExecuteConfirmedAction}
            className="w-full max-w-md rounded-xl border border-border bg-surface p-5 shadow-lift space-y-4"
          >
            <div className="flex items-start justify-between border-b border-border pb-3">
              <div>
                <h3 id="rbac-confirm-title" className="text-base font-bold text-navy">
                  {confirmAction.type === "suspend" ? "Confirm Account Suspension" : "Confirm Account Reactivation"}
                </h3>
                <p className="text-xs text-navy-soft mt-0.5">
                  {confirmAction.target.full_name} ({confirmAction.target.email})
                </p>
              </div>
              <button
                type="button"
                onClick={() => setConfirmAction(null)}
                aria-label="Close confirmation dialog"
                className="rounded p-1 text-navy-soft hover:bg-bg hover:text-navy"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <p className="text-xs leading-relaxed text-navy-muted">
              {confirmAction.type === "suspend" ? "Suspending this account immediately revokes active sessions and blocks dashboard access." : "Reactivating this account restores sign-in access using its current role and facility grants."}
            </p>

            <div>
              <label htmlFor="confirm-reason-input" className="block text-xs font-bold uppercase tracking-wide text-navy-muted mb-1">
                Audit Reason
              </label>
              <input
                id="confirm-reason-input"
                type="text"
                value={confirmReason}
                onChange={(e) => setConfirmReason(e.target.value)}
                required
                className="w-full rounded-lg border border-border bg-bg px-3 py-2 text-xs text-navy focus:border-blue focus:outline-none"
              />
            </div>

            <div className="flex justify-end gap-2 border-t border-border pt-3">
              <button
                type="button"
                onClick={() => setConfirmAction(null)}
                className="rounded-lg border border-border bg-bg px-3.5 py-2 text-xs font-semibold text-navy hover:bg-surface"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={submittingId === confirmAction.target.id}
                className={`rounded-lg px-4 py-2 text-xs font-semibold text-white disabled:opacity-50 ${
                  confirmAction.type === "reactivate" ? "bg-green hover:opacity-90" : "bg-red hover:opacity-90"
                }`}
              >
                {submittingId === confirmAction.target.id
                  ? "Processing..."
                  : confirmAction.type === "suspend"
                  ? "Confirm Suspend"
                  : "Confirm Reactivate"}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
