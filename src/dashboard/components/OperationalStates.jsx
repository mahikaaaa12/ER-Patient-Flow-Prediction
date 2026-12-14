import { useState } from "react";
import {
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  Clock,
  Inbox,
  Loader2,
  Lock,
  RefreshCw,
  ServerCrash,
  ShieldAlert,
  WifiOff,
  XCircle,
} from "lucide-react";
import { Link } from "react-router-dom";
import { canTriggerManualRetry, describeErrorState } from "../utils/uiStates";

/**
 * Guarded retry action button preventing double clicks and infinite auto-retries.
 */
export function RetryButton({
  onRetry,
  label = "Retry",
  retryingLabel = "Retrying...",
  loading = false,
  retrying = false,
  disabled = false,
  consecutiveRetries = 0,
  maxConsecutiveRetries = 5,
  className = "",
}) {
  if (!onRetry) return null;
  const blocked =
    disabled ||
    !canTriggerManualRetry({
      loading,
      retrying,
      maxConsecutiveRetries,
      consecutiveRetries,
    });

  return (
    <button
      type="button"
      onClick={() => {
        if (!blocked) onRetry();
      }}
      disabled={blocked}
      aria-busy={loading || retrying}
      data-testid="retry-action-button"
      className={`inline-flex min-h-[38px] sm:min-h-0 items-center justify-center gap-1.5 rounded-md border border-border bg-bg px-3 py-1.5 text-[12px] font-semibold text-navy transition-colors hover:bg-surface disabled:cursor-not-allowed disabled:opacity-50 ${className}`}
    >
      <RefreshCw className={`h-3.5 w-3.5 ${loading || retrying ? "animate-spin text-blue" : "text-navy-soft"}`} aria-hidden="true" />
      <span>
        {consecutiveRetries >= maxConsecutiveRetries
          ? "Retry limit reached"
          : loading || retrying
          ? retryingLabel
          : label}
      </span>
    </button>
  );
}

/**
 * Accessible skeleton loader placeholders across cards, charts, lists, and tables.
 */
export function SkeletonLoader({ variant = "cards", count = 3, className = "" }) {
  if (variant === "chart") {
    return (
      <div
        aria-hidden="true"
        data-testid="skeleton-loader"
        className={`animate-pulse rounded-md border border-border bg-bg p-4 ${className}`}
      >
        <div className="mb-3 h-4 w-44 rounded bg-border" />
        <div className="h-[190px] w-full rounded bg-border/60" />
        <div className="mt-3 flex justify-between gap-4">
          <div className="h-3 w-16 rounded bg-border" />
          <div className="h-3 w-16 rounded bg-border" />
          <div className="h-3 w-16 rounded bg-border" />
        </div>
      </div>
    );
  }

  if (variant === "table" || variant === "list") {
    return (
      <div
        aria-hidden="true"
        data-testid="skeleton-loader"
        className={`animate-pulse space-y-2.5 ${className}`}
      >
        {Array.from({ length: count }).map((_, idx) => (
          <div key={idx} className="rounded-md border border-border bg-bg p-3 space-y-2">
            <div className="h-3.5 w-2/3 rounded bg-border" />
            <div className="h-3 w-1/2 rounded bg-border/70" />
          </div>
        ))}
      </div>
    );
  }

  return (
    <div
      aria-hidden="true"
      data-testid="skeleton-loader"
      className={`animate-pulse grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 ${className}`}
    >
      {Array.from({ length: count }).map((_, idx) => (
        <div key={idx} className="rounded-md border border-border bg-surface p-4 shadow-soft space-y-2.5">
          <div className="h-3 w-24 rounded bg-border" />
          <div className="h-7 w-20 rounded bg-border" />
          <div className="h-3 w-36 rounded bg-border/70" />
        </div>
      ))}
    </div>
  );
}

/**
 * Contextual loading indicator with accessible live region, optional progress, and skeleton.
 */
export function LoadingState({
  message = "Loading latest operational data...",
  submessage = null,
  progress = null,
  showSkeleton = false,
  skeletonVariant = "cards",
  skeletonCount = 3,
  className = "",
}) {
  const hasMeasurableProgress =
    progress &&
    typeof progress.current === "number" &&
    typeof progress.total === "number" &&
    progress.total > 0;
  const pct = hasMeasurableProgress
    ? Math.max(0, Math.min(100, Math.round((progress.current / progress.total) * 100)))
    : null;

  return (
    <div
      role="status"
      aria-live="polite"
      data-testid="loading-state"
      className={`space-y-3 ${className}`}
    >
      <div className="rounded-md border border-blue/30 bg-surface p-4 shadow-soft">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <Loader2 className="h-4 w-4 animate-spin text-blue shrink-0" aria-hidden="true" />
            <div>
              <p className="text-[13.5px] font-semibold text-navy">{message}</p>
              {submessage && <p className="text-[12px] text-navy-soft mt-0.5">{submessage}</p>}
            </div>
          </div>
          {hasMeasurableProgress && (
            <span className="font-mono text-[11.5px] font-bold text-blue">
              {progress.current} / {progress.total} ({pct}%)
            </span>
          )}
        </div>
        {hasMeasurableProgress && (
          <div className="mt-2.5 h-1.5 w-full overflow-hidden rounded-full bg-bg">
            <div className="h-full bg-blue transition-all duration-300" style={{ width: `${pct}%` }} />
          </div>
        )}
      </div>

      {showSkeleton && <SkeletonLoader variant={skeletonVariant} count={skeletonCount} />}
    </div>
  );
}

/**
 * Explicit empty state for absent records, pending predictions, or unmatched filters.
 */
export function EmptyState({
  title = "No records available",
  message = "No matching operational records or observations are available.",
  actionLabel = null,
  onAction = null,
  icon: CustomIcon = null,
  className = "",
}) {
  const Icon = CustomIcon || Inbox;
  return (
    <div
      role="status"
      aria-live="polite"
      data-testid="empty-state"
      className={`flex flex-col items-center justify-center rounded-md border border-dashed border-border bg-bg/80 px-4 py-7 text-center ${className}`}
    >
      <span className="mb-2.5 flex h-10 w-10 items-center justify-center rounded-full border border-border bg-surface text-navy-soft">
        <Icon className="h-5 w-5" aria-hidden="true" />
      </span>
      <h3 className="text-[13.5px] font-bold text-navy">{title}</h3>
      <p className="mt-1 max-w-md text-[12.5px] leading-relaxed text-navy-muted">{message}</p>
      {onAction && actionLabel && (
        <button
          type="button"
          onClick={onAction}
          className="mt-3 inline-flex min-h-[38px] items-center gap-1.5 rounded-md bg-blue px-3.5 py-1.5 text-[12px] font-semibold text-white hover:bg-blue-dark transition-colors"
        >
          {actionLabel}
        </button>
      )}
    </div>
  );
}

/**
 * Explicit unavailable banner when a backend service, ML model, chatbot, or required input is down.
 */
export function UnavailableState({
  title = "Service currently unavailable",
  message = "Forecasting service is currently unavailable. No new forecast could be generated.",
  detail = null,
  onRetry = null,
  retrying = false,
  retryDisabled = false,
  retryLabel = "Retry",
  consecutiveRetries = 0,
  maxConsecutiveRetries = 5,
  className = "",
}) {
  return (
    <div
      role="status"
      aria-live="polite"
      data-testid="unavailable-state"
      className={`rounded-md border border-amber/40 bg-amber-tint/50 p-4 text-navy shadow-soft ${className}`}
    >
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex items-start gap-3">
          <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded border border-amber/40 bg-surface text-amber-dark">
            <AlertTriangle className="h-4 w-4" aria-hidden="true" />
          </span>
          <div>
            <h3 className="text-[13.5px] font-bold text-navy">{title}</h3>
            <p className="mt-0.5 text-[12.5px] leading-relaxed text-navy-muted">{message}</p>
            {detail && <p className="mt-1 text-[11.5px] text-navy-soft">{detail}</p>}
          </div>
        </div>
        {onRetry && (
          <RetryButton
            onRetry={onRetry}
            label={retryLabel}
            retrying={retrying}
            disabled={retryDisabled}
            consecutiveRetries={consecutiveRetries}
            maxConsecutiveRetries={maxConsecutiveRetries}
          />
        )}
      </div>
    </div>
  );
}

/**
 * Explicit degraded / stale banner distinguishing partial operational signals and stale cached predictions.
 */
export function DegradedState({
  variant = "partial", // "partial" | "stale"
  title = null,
  message = null,
  lastUpdated = null,
  affectedItems = [],
  onRetry = null,
  retrying = false,
  consecutiveRetries = 0,
  className = "",
}) {
  const isStale = variant === "stale";
  const resolvedTitle =
    title ||
    (isStale
      ? "Displaying previously generated prediction (stale)"
      : "Operating in degraded / partial mode");

  const resolvedMessage =
    message ||
    (isStale
      ? "Showing the last successfully generated prediction. A newer result is not currently available."
      : "Some operational signals are unavailable. The displayed assessment may be incomplete.");

  return (
    <div
      role="status"
      aria-live="polite"
      data-testid={isStale ? "stale-state" : "degraded-state"}
      className={`rounded-md border border-amber/45 bg-surface p-4 text-navy shadow-soft ${className}`}
    >
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex items-start gap-3">
          <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded bg-amber-tint text-amber-dark">
            {isStale ? <Clock className="h-4 w-4" aria-hidden="true" /> : <AlertTriangle className="h-4 w-4" aria-hidden="true" />}
          </span>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded bg-amber px-1.5 py-0.5 text-[10px] font-bold uppercase text-white">
                {isStale ? "STALE DATA" : "DEGRADED"}
              </span>
              <h3 className="text-[13.5px] font-bold text-navy">{resolvedTitle}</h3>
            </div>
            <p className="mt-1 text-[12.5px] leading-relaxed text-navy-muted">{resolvedMessage}</p>
            {affectedItems.length > 0 && (
              <p className="mt-1 text-[11.5px] text-navy-soft">
                Affected components: <strong className="text-navy">{affectedItems.join(", ")}</strong>
              </p>
            )}
            {lastUpdated && (
              <p className="mt-1 font-mono text-[11.5px] text-navy-soft">
                Last successful update: <strong className="text-navy">{lastUpdated}</strong>
              </p>
            )}
          </div>
        </div>

        {onRetry && (
          <RetryButton
            onRetry={onRetry}
            label={isStale ? "Refresh Prediction" : "Retry"}
            retrying={retrying}
            consecutiveRetries={consecutiveRetries}
          />
        )}
      </div>
    </div>
  );
}

/**
 * Categorized ErrorState handling validation, auth, permission, rate-limit, network,
 * timeout, and unexpected server failures without exposing internal stack traces or paths.
 */
export function ErrorState({
  error,
  serviceLabel = "Prediction service",
  lastUpdated = null,
  onRetry = null,
  retrying = false,
  consecutiveRetries = 0,
  className = "",
}) {
  const [showTech, setShowTech] = useState(false);
  const info = describeErrorState(error, { serviceLabel });
  if (!info) return null;

  const Icon =
    info.category === "auth" || info.category === "permission"
      ? Lock
      : info.category === "network"
      ? WifiOff
      : info.category === "validation"
      ? ShieldAlert
      : info.category === "internal" || info.category === "bad_gateway"
      ? ServerCrash
      : XCircle;

  return (
    <div
      role="alert"
      aria-live="assertive"
      data-testid="error-state"
      data-error-category={info.category}
      className={`rounded-md border border-red/35 bg-surface p-4 text-navy shadow-soft ${className}`}
    >
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex items-start gap-3">
          <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded bg-red-tint text-red">
            <Icon className="h-4 w-4" aria-hidden="true" />
          </span>
          <div>
            <h3 className="text-[13.5px] font-bold text-navy">{info.title}</h3>
            <p className="mt-0.5 text-[12.5px] leading-relaxed text-navy-muted">{info.message}</p>

            {info.details.length > 0 && (
              <ul className="mt-1.5 list-disc pl-4 space-y-0.5 text-[12px] text-red">
                {info.details.map((errItem, idx) => (
                  <li key={`${errItem.field || "field"}-${idx}`}>
                    <span className="font-mono font-semibold">{errItem.field || "input"}</span>: {errItem.message}
                  </li>
                ))}
              </ul>
            )}

            {lastUpdated && (
              <p className="mt-1.5 font-mono text-[11.5px] text-navy-soft">
                Last successful update: <strong className="text-navy">{lastUpdated}</strong>
              </p>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          {info.requiresSignIn ? (
            <Link
              to="/login"
              className="inline-flex min-h-[38px] items-center rounded-md bg-blue px-3 py-1.5 text-[12px] font-semibold text-white hover:bg-blue-dark"
            >
              Sign In Again
            </Link>
          ) : (
            info.retryAllowed &&
            onRetry && (
              <RetryButton
                onRetry={onRetry}
                retrying={retrying}
                consecutiveRetries={consecutiveRetries}
              />
            )
          )}
        </div>
      </div>

      {(info.status || info.requestId) && (
        <div className="mt-3 pt-2.5 border-t border-border/60">
          <button
            type="button"
            onClick={() => setShowTech((v) => !v)}
            aria-expanded={showTech}
            className="flex items-center gap-1 text-[11.5px] font-medium text-navy-soft hover:text-navy transition-colors"
          >
            <span>{showTech ? "Hide support reference" : "Support reference"}</span>
            {showTech ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
          </button>
          {showTech && (
            <div className="mt-2 rounded border border-border bg-bg p-2.5 font-mono text-[11px] text-navy-soft space-y-0.5">
              <div><strong className="text-navy">Error Category:</strong> {info.category}</div>
              <div><strong className="text-navy">HTTP Status:</strong> {info.status}</div>
              {info.requestId && <div><strong className="text-navy">Correlation ID:</strong> {info.requestId}</div>}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
