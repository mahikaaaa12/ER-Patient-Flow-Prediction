import {
  DegradedState,
  EmptyState,
  ErrorState,
  LoadingState,
  UnavailableState,
} from "./OperationalStates";

const ENGINE_DISPLAY_NAMES = {
  forecast: "Patient Forecast",
  waiting_time: "Waiting Time",
  crowding_risk: "Crowding Risk",
  flow_pattern: "Flow Patterns",
  surge_detection: "Surge Detection",
};

/**
 * Standardized status banner for Overview & prediction pages, delegating to
 * LoadingState, EmptyState, DegradedState (partial or stale), UnavailableState, and ErrorState.
 * Never fabricates timestamps or request IDs when absent.
 */
export default function OperationalStatusBanner({
  loading = false,
  error = null,
  lastUpdated = null,
  modelStatus = null,
  hasRunPredictions = false,
  isStaleOnError = false,
  onRetry = null,
  retrying = false,
  moduleName = null,
  unavailableReason = null,
  unavailableTitle = null,
  retryLabel = "Retry",
  retryDisabled = false,
  consecutiveRetries = 0,
  maxConsecutiveRetries = 5,
  className = "",
}) {
  const statusMap = modelStatus || {};
  const entries = Object.entries(statusMap);
  const successCount = entries.filter(([, s]) => s === "success" || s === "demo" || s === "loaded").length;
  const degradedKeys = entries
    .filter(([, s]) => s === "error" || s === "failed" || s === "timeout" || s === "unavailable")
    .map(([k]) => ENGINE_DISPLAY_NAMES[k] || k);
  const isPartialFailure = successCount > 0 && degradedKeys.length > 0;

  if (loading) {
    return (
      <div className={className}>
        <LoadingState
          message={
            moduleName
              ? `Fetching the latest ${moduleName.toLowerCase()} prediction...`
              : "Fetching the latest operational predictions..."
          }
          submessage="Evaluating connected hospital telemetry and validated ML services."
        />
        <div className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1.5 rounded-md border border-border bg-surface px-4 py-2.5 text-[11.5px] sm:grid-cols-5">
          {Object.entries(ENGINE_DISPLAY_NAMES).map(([key, label]) => {
            const st = statusMap[key];
            const isOk = st === "success" || st === "demo" || st === "loaded";
            const isUp = st === "updating" || st === "loading";
            const isAwaitHist = st === "awaiting_history";
            const isErr = st === "error" || st === "failed" || st === "timeout" || st === "unavailable";
            return (
              <div key={key} className="flex items-center gap-1.5">
                <span className="text-navy-soft font-medium">{label}</span>
                <span
                  className={
                    isOk
                      ? "text-teal font-semibold"
                      : isUp
                      ? "text-blue font-semibold animate-pulse"
                      : isAwaitHist
                      ? "text-amber-dark font-semibold"
                      : isErr
                      ? "text-red font-bold"
                      : "text-navy-muted"
                  }
                >
                  {isOk ? "● Complete" : isUp ? "● Running" : isAwaitHist ? "○ Awaiting history" : isErr ? "⚠ Degraded" : "○ Pending"}
                </span>
              </div>
            );
          })}
        </div>
      </div>
    );
  }

  // A module-level unavailable forecast is not a partial success just because sibling
  // engines in the overview returned results.
  if (unavailableReason) {
    return (
      <UnavailableState
        title={unavailableTitle || `${moduleName || "Prediction"} unavailable`}
        message={unavailableReason}
        onRetry={onRetry}
        retrying={retrying}
        retryDisabled={retryDisabled}
        retryLabel={retryLabel}
        consecutiveRetries={consecutiveRetries}
        maxConsecutiveRetries={maxConsecutiveRetries}
        className={className}
      />
    );
  }

  if (error && isStaleOnError && hasRunPredictions) {
    return (
      <DegradedState
        variant="stale"
        lastUpdated={lastUpdated}
        onRetry={onRetry}
        retrying={retrying}
        consecutiveRetries={consecutiveRetries}
        className={className}
      />
    );
  }

  if (isPartialFailure && !error) {
    return (
      <DegradedState
        variant="partial"
        affectedItems={degradedKeys}
        lastUpdated={lastUpdated}
        onRetry={onRetry}
        retrying={retrying}
        consecutiveRetries={consecutiveRetries}
        className={className}
      />
    );
  }

  if (!hasRunPredictions && !error && !lastUpdated) {
    return (
      <EmptyState
        title="No predictions generated yet"
        message={
          moduleName
            ? `No live ${moduleName.toLowerCase()} result has been run for this session yet.`
            : "Click Update All Predictions or supply live operational telemetry to generate results."
        }
        actionLabel={onRetry ? "Run Predictions" : null}
        onAction={onRetry}
        className={className}
      />
    );
  }

  if (error && isPartialFailure) {
    return (
      <DegradedState
        variant="partial"
        affectedItems={degradedKeys}
        lastUpdated={lastUpdated}
        onRetry={onRetry}
        retrying={retrying}
        consecutiveRetries={consecutiveRetries}
        className={className}
      />
    );
  }

  if (error) {
    const isUnavail = Boolean(error?.isServiceUnavailable || error?.isTimeout);
    if (isUnavail) {
      return (
        <UnavailableState
          title={
            moduleName
              ? `${moduleName} service is currently unavailable`
              : "Prediction services are currently unavailable"
          }
          message={
            moduleName
              ? `${moduleName} service is currently unavailable. No new ${moduleName.toLowerCase()} could be generated.`
              : "Unable to reach backend inference services. No new predictions could be generated."
          }
          detail={error?.message || null}
          onRetry={onRetry}
          retrying={retrying}
          className={className}
        />
      );
    }

    return (
      <ErrorState
        error={error}
        serviceLabel={moduleName ? `${moduleName} service` : "Prediction service"}
        lastUpdated={lastUpdated}
        onRetry={onRetry}
        retrying={retrying}
        className={className}
      />
    );
  }

  return (
    <div
      role="status"
      aria-live="polite"
      className={`flex flex-wrap items-center justify-between gap-2 rounded-md border border-border bg-surface px-4 py-2.5 text-[12.5px] ${className}`}
    >
      <div className="flex items-center gap-2 font-medium text-navy">
        <span className="h-2 w-2 rounded-full bg-teal" />
        <span className="font-semibold text-teal">● Prediction services updated cleanly</span>
      </div>
      {lastUpdated && (
        <div className="font-mono text-[11.5px] text-navy-soft">
          Last updated: <span className="font-semibold text-navy">{lastUpdated}</span>
        </div>
      )}
    </div>
  );
}
