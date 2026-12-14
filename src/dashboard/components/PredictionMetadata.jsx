import { ChevronDown, Clock, Cpu, Database, RefreshCw } from "lucide-react";
import {
  classifyPredictionFreshness,
  formatTimestampWithTimezone,
  resolvePredictionSource,
} from "../utils/predictionMetadata";
import { OperatingModePill } from "./OperatingModeIndicator";

const FRESHNESS_STYLE = {
  teal: "border-teal/30 bg-teal-tint text-teal",
  amber: "border-amber/50 bg-amber-tint text-amber-dark",
  red: "border-red/40 bg-red-tint text-red-dark",
  muted: "border-border bg-bg text-navy-soft",
};

/**
 * Reusable prediction provenance, timestamp, and freshness audit strip.
 * Strictly separates model generation time, observation snapshot time, forecast target time,
 * and last refresh / cached display time without fabricating missing values.
 */
export default function PredictionMetadata({
  source = null,
  version = null,
  validationStatus = null,
  mode = "REAL",
  responseMode = null,
  generatedAt = null,
  observationTimestamp = null,
  forecastTargetTimestamp = null,
  lastRefreshedAt = null,
  isCached = false,
  cachedDisplayedAt = null,
  freshnessThresholds = null,
  dataSourceLabel = null,
  className = "",
}) {
  const resolvedSource = resolvePredictionSource(source);
  const genMeta = formatTimestampWithTimezone(generatedAt);
  const obsMeta = formatTimestampWithTimezone(observationTimestamp);
  const targetMeta = formatTimestampWithTimezone(forecastTargetTimestamp);
  const refreshMeta = formatTimestampWithTimezone(lastRefreshedAt);
  const cacheMeta = formatTimestampWithTimezone(cachedDisplayedAt);
  const freshness = classifyPredictionFreshness(generatedAt, { thresholds: freshnessThresholds });

  const cleanVersion = version ? `v${String(version).replace(/^v/i, "")}` : null;

  return (
    <details
      aria-label="Prediction provenance and timestamp metadata"
      data-testid="prediction-metadata-panel"
      className={`group rounded-lg border border-border bg-surface text-[12px] text-navy ${className}`}
    >
      <summary className="flex min-h-11 cursor-pointer list-none flex-wrap items-center justify-between gap-2 px-3.5 py-2.5 marker:hidden [&::-webkit-details-marker]:hidden">
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 font-semibold text-navy">
            <Cpu className="h-3.5 w-3.5 text-blue" aria-hidden="true" />
            <span className="text-navy-soft">Source</span>
            <span className="font-mono" data-testid="prediction-source-label">
              {resolvedSource.label}
            </span>
          </span>
          {cleanVersion && (
            <span className="rounded border border-border bg-bg px-1.5 py-0.5 font-mono text-[10.5px] font-semibold text-blue">
              {cleanVersion}
            </span>
          )}
          {validationStatus && (
            <span
              className="rounded border border-border bg-bg px-1.5 py-0.5 text-[10.5px] font-semibold text-navy-muted max-w-[240px] truncate"
              title={validationStatus}
            >
              {validationStatus}
            </span>
          )}
          <OperatingModePill
            mode={mode}
            responseMode={responseMode}
            isDemoPayload={mode === "DEMO" || responseMode === "DEMO"}
            showPathway={false}
          />
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {isCached && (
            <span
              data-testid="cached-response-badge"
              className="inline-flex items-center gap-1 rounded border border-border-strong bg-bg px-2 py-0.5 text-[10.5px] font-semibold text-navy-muted"
              title={cacheMeta.isValid ? `Cached payload displayed at ${cacheMeta.formatted}` : "Served from session cache"}
            >
              <Database className="h-3 w-3" aria-hidden="true" />
              Cached Response
            </span>
          )}
          <span
            data-testid="freshness-indicator-badge"
            className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[10.5px] font-bold ${
              FRESHNESS_STYLE[freshness.tone] || FRESHNESS_STYLE.muted
            }`}
          >
            <Clock className="h-3 w-3" aria-hidden="true" />
            <span>{freshness.label}</span>
            {freshness.ageLabel && <span className="font-mono font-medium">({freshness.ageLabel})</span>}
          </span>
        </div>
        <ChevronDown className="h-4 w-4 text-navy-soft transition-transform group-open:rotate-180" aria-hidden="true" />
      </summary>

      <dl className="grid grid-cols-1 gap-x-4 gap-y-3 border-t border-border px-3.5 py-3 sm:grid-cols-2 lg:grid-cols-4">
        <div>
          <dt className="text-[10.5px] font-bold uppercase tracking-wider text-navy-soft">
            Model Generated
          </dt>
          <dd
            data-testid="meta-generated-at"
            className="mt-0.5 font-mono text-[11.5px] font-medium text-navy"
            title={genMeta.rawIso || undefined}
          >
            {genMeta.formatted}
          </dd>
        </div>

        <div>
          <dt className="text-[10.5px] font-bold uppercase tracking-wider text-navy-soft">
            Observation Snapshot
          </dt>
          <dd
            data-testid="meta-observation-timestamp"
            className="mt-0.5 font-mono text-[11.5px] font-medium text-navy"
            title={obsMeta.rawIso || dataSourceLabel || undefined}
          >
            {obsMeta.isValid ? obsMeta.formatted : dataSourceLabel || obsMeta.formatted}
          </dd>
        </div>

        <div>
          <dt className="text-[10.5px] font-bold uppercase tracking-wider text-navy-soft">
            Forecast Target
          </dt>
          <dd
            data-testid="meta-forecast-target"
            className="mt-0.5 font-mono text-[11.5px] font-medium text-navy"
            title={targetMeta.rawIso || undefined}
          >
            {targetMeta.formatted}
          </dd>
        </div>

        <div>
          <dt className="text-[10.5px] font-bold uppercase tracking-wider text-navy-soft flex items-center gap-1">
            <RefreshCw className="h-2.5 w-2.5 text-navy-soft" aria-hidden="true" />
            <span>{isCached ? "Last Data Refresh / Cache Shown" : "Last Data Refresh"}</span>
          </dt>
          <dd
            data-testid="meta-last-refresh"
            className="mt-0.5 font-mono text-[11.5px] font-medium text-navy"
            title={refreshMeta.rawIso || undefined}
          >
            {refreshMeta.formatted}
            {isCached && cacheMeta.isValid && (
              <span className="block text-[10.5px] text-navy-soft">
                Displayed from cache: {cacheMeta.shortTime}
              </span>
            )}
          </dd>
        </div>
      </dl>
    </details>
  );
}
