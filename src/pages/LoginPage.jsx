import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { Activity, AlertCircle, Eye, EyeOff, Lock, Mail } from "lucide-react";
import { useAuth } from "../context/AuthContext";

export default function LoginPage() {
  const { login, isAuthenticated, registrationEnabled, authError, clearAuthError } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const fromPath = location.state?.from?.pathname || "/dashboard";

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [localError, setLocalError] = useState("");

  useEffect(() => {
    if (isAuthenticated) {
      navigate(fromPath, { replace: true });
    }
  }, [isAuthenticated, navigate, fromPath]);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setLocalError("");
    clearAuthError();

    const cleanEmail = email.trim();
    if (!cleanEmail || !password) {
      setLocalError("Please enter both your email address and password.");
      return;
    }

    setSubmitting(true);
    try {
      await login(cleanEmail, password);
      navigate(fromPath, { replace: true });
    } catch (err) {
      setLocalError(err?.message || "Invalid email or password.");
    } finally {
      setSubmitting(false);
    }
  };

  const displayError = localError || authError;

  return (
    <div className="flex min-h-svh flex-col justify-center bg-bg px-4 py-12 sm:px-6 lg:px-8">
      <div className="mx-auto w-full max-w-md">
        <Link to="/" className="mb-8 flex items-center justify-center gap-2.5">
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

        <div className="rounded-2xl border border-border bg-surface p-7 shadow-soft sm:p-8">
          <div className="mb-6">
            <h1 className="text-xl font-bold tracking-tight text-navy">Sign in to ERFlow</h1>
            <p className="mt-1 text-sm text-navy-soft">
              Authenticated HttpOnly session access for clinical and operational telemetry.
            </p>
          </div>

          {displayError && (
            <div
              role="alert"
              className="mb-5 flex items-start gap-2.5 rounded-lg border border-red/30 bg-red/5 px-3.5 py-3 text-sm text-red"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{displayError}</span>
            </div>
          )}

          <form onSubmit={handleSubmit} className="space-y-4" noValidate>
            <div>
              <label htmlFor="login-email" className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-navy-muted">
                Work Email
              </label>
              <div className="relative">
                <Mail className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-navy-soft" aria-hidden="true" />
                <input
                  id="login-email"
                  name="email"
                  type="email"
                  autoComplete="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="clinician@hospital.org"
                  className="w-full rounded-lg border border-border bg-bg py-2.5 pl-9 pr-3 text-sm text-navy placeholder:text-navy-soft/70 focus:border-blue focus:outline-none focus:ring-2 focus:ring-blue/20"
                />
              </div>
            </div>

            <div>
              <label htmlFor="login-password" className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-navy-muted">
                Password
              </label>
              <div className="relative">
                <Lock className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-navy-soft" aria-hidden="true" />
                <input
                  id="login-password"
                  name="password"
                  type={showPassword ? "text" : "password"}
                  autoComplete="current-password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Enter your password"
                  className="w-full rounded-lg border border-border bg-bg py-2.5 pl-9 pr-10 text-sm text-navy placeholder:text-navy-soft/70 focus:border-blue focus:outline-none focus:ring-2 focus:ring-blue/20"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((v) => !v)}
                  aria-label={showPassword ? "Hide password" : "Show password"}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded p-1 text-navy-soft hover:text-navy"
                >
                  {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
            </div>

            <button
              type="submit"
              disabled={submitting}
              className="w-full rounded-lg bg-blue px-4 py-2.5 text-sm font-semibold text-white shadow-soft transition-colors hover:bg-blue-dark disabled:cursor-not-allowed disabled:opacity-60"
            >
              {submitting ? "Signing in..." : "Sign In"}
            </button>
          </form>

          {registrationEnabled && (
            <div className="mt-6 space-y-2 border-t border-border pt-4 text-center">
              <p className="text-sm text-navy-soft">
                Need an operator account?{" "}
                <Link to="/register" className="font-semibold text-blue hover:underline">
                  Create account
                </Link>
              </p>
              <p className="text-[11px] text-navy-muted">
                Roles and hospital permissions are verified and assigned strictly by an administrator.
              </p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
