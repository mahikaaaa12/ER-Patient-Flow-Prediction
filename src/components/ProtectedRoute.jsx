import { Link, Navigate, useLocation } from "react-router-dom";
import { Activity, ShieldAlert } from "lucide-react";
import { useAuth } from "../context/AuthContext";

export default function ProtectedRoute({
  children,
  requiredRole = null,
  requiredPermission = null,
  requiredAnyPermissions = null,
}) {
  const { status, isAuthenticated, user, hasPermission, hasAnyPermission } = useAuth();
  const location = useLocation();

  if (status === "loading") {
    return (
      <div className="flex min-h-svh flex-col items-center justify-center bg-bg px-4">
        <div className="flex items-center gap-3 rounded-xl border border-border bg-surface px-6 py-4 shadow-soft">
          <Activity className="h-5 w-5 animate-pulse text-blue" aria-hidden="true" />
          <span className="text-sm font-semibold text-navy">Verifying clinical session...</span>
        </div>
      </div>
    );
  }

  if (!isAuthenticated) {
    return <Navigate to="/login" state={{ from: location }} replace />;
  }

  const roleMismatch =
    requiredRole && String(user?.role || "").toUpperCase() !== String(requiredRole).toUpperCase();
  const missingPerm = requiredPermission && !hasPermission(requiredPermission);
  const missingAnyPerm =
    Array.isArray(requiredAnyPermissions) &&
    requiredAnyPermissions.length > 0 &&
    !hasAnyPermission(requiredAnyPermissions);

  if (roleMismatch || missingPerm || missingAnyPerm) {
    return (
      <div className="mx-auto my-12 max-w-lg rounded-2xl border border-red/30 bg-surface p-8 text-center shadow-soft">
        <div className="mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-full bg-red/10 text-red">
          <ShieldAlert className="h-6 w-6" aria-hidden="true" />
        </div>
        <h2 className="text-lg font-bold text-navy">Access Restricted</h2>
        <p className="mt-2 text-sm text-navy-soft">
          Your role (<span className="font-semibold text-navy">{user?.role}</span>) does not include
          permission to access this view. Backend authorization enforces this restriction on all API requests.
        </p>
        <Link
          to="/dashboard"
          className="mt-5 inline-flex items-center rounded-lg bg-blue px-4 py-2 text-sm font-semibold text-white hover:bg-blue-dark"
        >
          Return to Authorized Overview
        </Link>
      </div>
    );
  }

  return children;
}
