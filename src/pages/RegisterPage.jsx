import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  Briefcase,
  Building2,
  CheckCircle2,
  Lock,
  Mail,
  Shield,
  User,
} from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { useModelMetadata } from "../context/ModelMetadataContext";
import { PUBLIC_SIGNUP_ROLES, getRoleDisplayMeta } from "../dashboard/utils/rbac";
import { resolvePredictionServicesSummary } from "../dashboard/utils/serviceHealth";

export default function RegisterPage() {
  const {
    register,
    isAuthenticated,
    registrationEnabled,
    availableHospitals,
    passwordMinLength,
    authServiceStatus,
    authError,
    clearAuthError,
  } = useAuth();
  const { health, loading: healthLoading, error: healthError, manifestVerified } = useModelMetadata();
  const navigate = useNavigate();

  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [hospitalId, setHospitalId] = useState("");
  const [hospitalName, setHospitalName] = useState("");
  const [designation, setDesignation] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [requestedRole, setRequestedRole] = useState("VIEWER");
  const [submitting, setSubmitting] = useState(false);
  const [localError, setLocalError] = useState("");

  useEffect(() => {
    if (isAuthenticated) {
      navigate("/dashboard", { replace: true });
    }
  }, [isAuthenticated, navigate]);

  const serviceSummary = useMemo(() => {
    return resolvePredictionServicesSummary({
      isRealMode: true,
      health,
      healthLoading,
      healthError,
      manifestVerified: manifestVerified ?? health?.manifest_verified ?? null,
    });
  }, [health, healthLoading, healthError, manifestVerified]);

  const predictionStatus = serviceSummary?.services?.predictionServices?.status || "UNKNOWN";
  // AuthContext probes /api/auth/config directly, so prefer that result over a
  // failed or stale aggregate /api/health response.
  const effectiveAuthStatus =
    authServiceStatus && authServiceStatus !== "UNKNOWN"
      ? authServiceStatus
      : serviceSummary?.services?.authService?.status || "UNKNOWN";

  const selectedRoleMeta = useMemo(() => getRoleDisplayMeta(requestedRole), [requestedRole]);

  const rules = useMemo(() => {
    return [
      { label: `At least ${passwordMinLength} characters`, ok: password.length >= passwordMinLength },
      { label: "Uppercase & lowercase letters", ok: /[A-Z]/.test(password) && /[a-z]/.test(password) },
      { label: "At least one number", ok: /\d/.test(password) },
      { label: "At least one special character", ok: /[^A-Za-z0-9\s]/.test(password) },
      { label: "Confirmation matches", ok: Boolean(password) && password === confirmPassword },
    ];
  }, [password, confirmPassword, passwordMinLength]);

  const handleHospitalSelect = (selectedId) => {
    setHospitalId(selectedId);
    if (selectedId && selectedId !== "__other__") {
      const match = availableHospitals.find((h) => h.id === selectedId);
      if (match) {
        setHospitalName(match.name);
      }
    } else if (selectedId === "__other__") {
      setHospitalId("");
    }
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setLocalError("");
    clearAuthError();

    if (!registrationEnabled) {
      setLocalError("Self-service registration is disabled for this deployment.");
      return;
    }
    if (fullName.trim().length < 2) {
      setLocalError("Full name must be at least 2 characters.");
      return;
    }
    if (!email.trim()) {
      setLocalError("Work email is required.");
      return;
    }
    if (!hospitalName.trim() && !hospitalId.trim()) {
      setLocalError("Hospital name or hospital identifier is required.");
      return;
    }
    if (!requestedRole || !PUBLIC_SIGNUP_ROLES.includes(requestedRole)) {
      setLocalError("Please select a valid requested role.");
      return;
    }
    if (password !== confirmPassword) {
      setLocalError("Passwords do not match.");
      return;
    }
    if (rules.some((r) => !r.ok)) {
      setLocalError("Please satisfy all password complexity requirements.");
      return;
    }

    setSubmitting(true);
    try {
      const res = await register(fullName.trim(), email.trim(), password, {
        hospital_name: hospitalName.trim() || undefined,
        hospital_id: hospitalId.trim() || undefined,
        designation: designation.trim() || undefined,
        requested_role: requestedRole,
      });
      if (res?.authenticated) {
        navigate("/dashboard", { replace: true });
      } else {
        throw new Error("Registration did not establish an authenticated session.");
      }
    } catch (err) {
      setLocalError(err?.message || "Could not complete registration.");
    } finally {
      setSubmitting(false);
    }
  };

  const displayError = localError || authError;

  return (
    <div className="flex min-h-svh flex-col justify-center bg-bg px-4 py-10 sm:px-6 lg:px-8">
      <div className="mx-auto w-full max-w-3xl">
        <Link to="/" className="mb-7 flex items-center justify-center gap-2.5">
          <span className="flex h-10 w-10 items-center justify-center rounded-lg bg-blue text-white shadow-soft">
            <Activity className="h-5 w-5" strokeWidth={2.25} aria-hidden="true" />
          </span>
          <div className="leading-tight">
            <span className="block text-xl font-bold tracking-tight text-navy">ERFlow</span>
            <span className="block text-[10.5px] font-semibold uppercase tracking-[0.14em] text-navy-soft">
              Emergency Intelligence Platform
            </span>
          </div>
        </Link>

        <div className="rounded-2xl border border-border bg-surface p-6 shadow-soft sm:p-8">
          <>
              <div className="mb-5">
                <h1 className="text-xl font-bold tracking-tight text-navy">Create operator account</h1>
                <p className="mt-1 text-sm text-navy-soft">
                  Register for clinical operations access and sign in as soon as your account is created.
                </p>
              </div>

              <div className="mb-5 space-y-2.5">
                <div className="flex items-start gap-2.5 rounded-lg border border-blue/25 bg-blue-tint/50 px-3.5 py-2.5 text-xs text-navy-muted">
                  <span>Your account is activated immediately with the selected operational role and hospital access.</span>
                </div>

                {effectiveAuthStatus === "AVAILABLE" && (predictionStatus === "UNAVAILABLE" || predictionStatus === "DEGRADED") && (
                  <div
                    role="status"
                    className="flex items-start gap-2.5 rounded-lg border border-amber/40 bg-amber-tint px-3.5 py-2.5 text-xs text-amber-dark"
                  >
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>
                      ML prediction services are currently{" "}
                      {predictionStatus === "DEGRADED" ? "degraded" : "offline"}. Authentication and account registration remain fully available.
                    </span>
                  </div>
                )}

                {effectiveAuthStatus === "UNAVAILABLE" && (
                  <div
                    role="alert"
                    className="flex items-start gap-2.5 rounded-lg border border-amber/40 bg-amber-tint px-3.5 py-2.5 text-xs text-amber-dark"
                  >
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>
                      Authentication service is currently unreachable. Please confirm the backend API is running before submitting registration.
                    </span>
                  </div>
                )}
              </div>

              {!registrationEnabled && (
                <div className="mb-5 rounded-lg border border-amber/40 bg-amber-tint px-4 py-3 text-sm text-amber-dark">
                  Public self-registration is currently disabled. Contact your ERFlow administrator to provision an account.
                </div>
              )}

              {displayError && (
                <div
                  role="alert"
                  className="mb-5 flex items-start gap-2.5 rounded-lg border border-red/30 bg-red/5 px-3.5 py-3 text-sm text-red"
                >
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{displayError}</span>
                </div>
              )}

              <form onSubmit={handleSubmit} className="space-y-5" noValidate>
                <div className="grid grid-cols-1 gap-x-6 gap-y-4 md:grid-cols-2">
                  {/* LEFT COLUMN: Identity & Hospital */}
                  <div className="space-y-4">
                    <div>
                      <label htmlFor="reg-name" className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-navy-muted">
                        Full Name
                      </label>
                      <div className="relative">
                        <User className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-navy-soft" aria-hidden="true" />
                        <input
                          id="reg-name"
                          name="full_name"
                          type="text"
                          autoComplete="name"
                          required
                          value={fullName}
                          onChange={(e) => setFullName(e.target.value)}
                          placeholder="Dr. Asha Mehta"
                          className="w-full rounded-lg border border-border bg-bg py-2.5 pl-9 pr-3 text-sm text-navy focus:border-blue focus:outline-none focus:ring-2 focus:ring-blue/20"
                        />
                      </div>
                    </div>

                    <div>
                      <label htmlFor="reg-email" className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-navy-muted">
                        Work Email
                      </label>
                      <div className="relative">
                        <Mail className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-navy-soft" aria-hidden="true" />
                        <input
                          id="reg-email"
                          name="email"
                          type="email"
                          autoComplete="email"
                          required
                          value={email}
                          onChange={(e) => setEmail(e.target.value)}
                          placeholder="clinician@hospital.org"
                          className="w-full rounded-lg border border-border bg-bg py-2.5 pl-9 pr-3 text-sm text-navy focus:border-blue focus:outline-none focus:ring-2 focus:ring-blue/20"
                        />
                      </div>
                    </div>

                    {availableHospitals.length > 0 && (
                      <div>
                        <label htmlFor="reg-hospital-select" className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-navy-muted">
                          Registered Hospital Directory
                        </label>
                        <select
                          id="reg-hospital-select"
                          value={hospitalId || (hospitalName ? "__other__" : "")}
                          onChange={(e) => handleHospitalSelect(e.target.value)}
                          className="w-full rounded-lg border border-border bg-bg px-3 py-2.5 text-sm text-navy focus:border-blue focus:outline-none focus:ring-2 focus:ring-blue/20"
                        >
                          <option value="">Select hospital or enter below…</option>
                          {availableHospitals.map((h) => (
                            <option key={h.id} value={h.id}>
                              {h.name} ({h.code})
                            </option>
                          ))}
                          <option value="__other__">Other / Specify Hospital Name or ID</option>
                        </select>
                      </div>
                    )}

                    <div>
                      <label htmlFor="reg-hospital-name" className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-navy-muted">
                        Hospital Name or Identifier
                      </label>
                      <div className="relative">
                        <Building2 className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-navy-soft" aria-hidden="true" />
                        <input
                          id="reg-hospital-name"
                          name="hospital_name"
                          type="text"
                          required
                          value={hospitalName}
                          onChange={(e) => {
                            setHospitalName(e.target.value);
                            if (!availableHospitals.some((h) => h.name === e.target.value)) {
                              setHospitalId("");
                            }
                          }}
                          placeholder="Main Emergency Department / NORTH-ED"
                          className="w-full rounded-lg border border-border bg-bg py-2.5 pl-9 pr-3 text-sm text-navy focus:border-blue focus:outline-none focus:ring-2 focus:ring-blue/20"
                        />
                      </div>
                    </div>
                  </div>

                  {/* RIGHT COLUMN: Designation, Credentials & Requested Role */}
                  <div className="space-y-4">
                    <div>
                      <label htmlFor="reg-designation" className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-navy-muted">
                        Designation <span className="font-normal text-navy-soft">(Optional)</span>
                      </label>
                      <div className="relative">
                        <Briefcase className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-navy-soft" aria-hidden="true" />
                        <input
                          id="reg-designation"
                          name="designation"
                          type="text"
                          value={designation}
                          onChange={(e) => setDesignation(e.target.value)}
                          placeholder="e.g. Attending Physician, Charge Nurse, ER Manager"
                          className="w-full rounded-lg border border-border bg-bg py-2.5 pl-9 pr-3 text-sm text-navy focus:border-blue focus:outline-none focus:ring-2 focus:ring-blue/20"
                        />
                      </div>
                    </div>

                    <div>
                      <label htmlFor="reg-password" className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-navy-muted">
                        Password
                      </label>
                      <div className="relative">
                        <Lock className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-navy-soft" aria-hidden="true" />
                        <input
                          id="reg-password"
                          name="password"
                          type="password"
                          autoComplete="new-password"
                          required
                          value={password}
                          onChange={(e) => setPassword(e.target.value)}
                          placeholder={`Minimum ${passwordMinLength} characters`}
                          className="w-full rounded-lg border border-border bg-bg py-2.5 pl-9 pr-3 text-sm text-navy focus:border-blue focus:outline-none focus:ring-2 focus:ring-blue/20"
                        />
                      </div>
                    </div>

                    <div>
                      <label htmlFor="reg-confirm" className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-navy-muted">
                        Confirm Password
                      </label>
                      <div className="relative">
                        <Lock className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-navy-soft" aria-hidden="true" />
                        <input
                          id="reg-confirm"
                          name="confirm_password"
                          type="password"
                          autoComplete="new-password"
                          required
                          value={confirmPassword}
                          onChange={(e) => setConfirmPassword(e.target.value)}
                          placeholder="Re-enter password"
                          className="w-full rounded-lg border border-border bg-bg py-2.5 pl-9 pr-3 text-sm text-navy focus:border-blue focus:outline-none focus:ring-2 focus:ring-blue/20"
                        />
                      </div>
                    </div>

                    <div>
                      <label htmlFor="reg-requested-role" className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-navy-muted">
                        Select Your Role
                      </label>
                      <div className="relative">
                        <Shield className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-navy-soft" aria-hidden="true" />
                        <select
                          id="reg-requested-role"
                          name="requested_role"
                          value={requestedRole}
                          onChange={(e) => setRequestedRole(e.target.value)}
                          className="w-full rounded-lg border border-border bg-bg py-2.5 pl-9 pr-3 text-sm text-navy focus:border-blue focus:outline-none focus:ring-2 focus:ring-blue/20"
                        >
                          {PUBLIC_SIGNUP_ROLES.map((roleKey) => {
                            const meta = getRoleDisplayMeta(roleKey);
                            return (
                              <option key={roleKey} value={roleKey}>
                                {meta.label} ({roleKey})
                              </option>
                            );
                          })}
                        </select>
                      </div>
                      <p className="mt-1.5 rounded-md border border-border bg-bg px-3 py-2 text-[11.5px] leading-relaxed text-navy-muted">
                        <span className="font-semibold text-navy">{selectedRoleMeta.label}:</span>{" "}
                        {selectedRoleMeta.description}
                      </p>
                    </div>
                  </div>
                </div>

                <ul className="grid grid-cols-1 gap-x-4 gap-y-1.5 rounded-lg border border-border bg-bg px-3.5 py-3 text-xs sm:grid-cols-2 lg:grid-cols-3">
                  {rules.map((r) => (
                    <li key={r.label} className={`flex items-center gap-2 ${r.ok ? "text-green" : "text-navy-soft"}`}>
                      <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span>{r.label}</span>
                    </li>
                  ))}
                </ul>

                <button
                  type="submit"
                  disabled={submitting || !registrationEnabled}
                  className="w-full rounded-lg bg-blue px-4 py-2.5 text-sm font-semibold text-white shadow-soft transition-colors hover:bg-blue-dark disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {submitting ? "Submitting Registration..." : "Submit Registration"}
                </button>
              </form>

              <p className="mt-6 text-center text-sm text-navy-soft">
                Already have an account?{" "}
                <Link to="/login" className="font-semibold text-blue hover:underline">
                  Sign in
                </Link>
              </p>
            </>
        </div>
      </div>
    </div>
  );
}
