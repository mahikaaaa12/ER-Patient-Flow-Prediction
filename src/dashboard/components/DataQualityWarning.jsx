import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Clock,
  Database,
  History,
  Info,
  XCircle,
} from "lucide-react";
import { DATA_QUALITY_STATUS, DATA_QUALITY_UI_CONFIG } from "../utils/dataQuality";

const TONE_CLASSES = {
  teal: "border-teal/35 bg-teal-tint text-teal",
  blue: "border-blue/35 bg-blue-tint text-blue",
  amber: "border-amber/50 bg-amber-tint text-amber-dark",
  red: "border-red/40 bg-red-tint text-red-dark",
};

const ICON_BY_STATUS = {
  [DATA_QUALITY_STATUS.COMPLETE]: CheckCircle2,
  [DATA_QUALITY_STATUS.PENDING]: Clock,
  [DATA_QUALITY_STATUS.PARTIAL]: AlertTriangle,
  [DATA_QUALITY_STATUS.MISSING_REQUIRED]: AlertCircle,
  [DATA_QUALITY_STATUS.INSUFFICIENT_HISTORY]: History,
  [DATA_QUALITY_STATUS.UNAVAILABLE]: XCircle,
};

export function DataQualityBadge({ status = DATA_QUALITY_STATUS.COMPLETE, compact = false, className = "" }) {
  const cfg = DATA_QUALITY_UI_CONFIG[status] || DATA_QUALITY_UI_CONFIG.UNAVAILABLE;
  const Icon = ICON_BY_STATUS[cfg.status] || Info;

  return (
    <span
      role="status"
      data-testid="data-quality-badge"
      data-quality-status={cfg.status}
      title={cfg.description}
      className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[10.5px] font-bold uppercase tracking-wide ${
        TONE_CLASSES[cfg.tone] || TONE_CLASSES.amber
      } ${className}`}
    >
      <Icon className="h-3 w-3 shrink-0" strokeWidth={2.2} aria-hidden="true" />
      <span>{compact ? cfg.label.replace(" Data", "") : cfg.label}</span>
    </span>
  );
}

/**
 * Contextual data-quality warning banner for individual ERFlow prediction modules.
 * Displays complete-data status compactly, or highlights exact missing/insufficient/unavailable
 * signals and their operational impact without duplicating warnings.
 */
export default function DataQualityWarning({
  assessment,
  hideWhenComplete = true,
  className = "",
}) {
  if (!assessment) return null;

  const {
    status,
    warnings = [],
    missingSignals = [],
    estimatedFields = [],
    impactExplanation,
    historyWindow,
  } = assessment;

  const isComplete = status === DATA_QUALITY_STATUS.COMPLETE;
  if (isComplete && hideWhenComplete) {
    return null;
  }

  if (isComplete) {
    return (
      <div
        data-testid="data-quality-warning"
        data-quality-status={status}
        className={`flex flex-wrap items-center justify-between gap-2 rounded-md border border-teal/25 bg-surface px-3.5 py-2 text-[11.5px] text-navy-muted ${className}`}
      >
        <div className="flex flex-wrap items-center gap-2">
          <Database className="h-3.5 w-3.5 text-teal shrink-0" aria-hidden="true" />
          <DataQualityBadge status={status} />
          <span>All required inputs and backend signals verified for this assessment.</span>
        </div>
        {estimatedFields.length > 0 && (
          <span className="text-[11px] font-mono text-navy-soft">
            Optional derived field(s): {estimatedFields.join(", ")}
          </span>
        )}
      </div>
    );
  }

  const isPending = status === DATA_QUALITY_STATUS.PENDING;
  const isSevere =
    status === DATA_QUALITY_STATUS.MISSING_REQUIRED || status === DATA_QUALITY_STATUS.UNAVAILABLE;

  const containerStyle = isPending
    ? "border-blue/35 bg-blue-tint/60 text-blue"
    : isSevere
    ? "border-red/40 bg-red-tint/60 text-red-dark"
    : "border-amber/50 bg-amber-tint/70 text-amber-dark";

  const Icon = ICON_BY_STATUS[status] || AlertTriangle;

  return (
    <section
      aria-label="Data quality and completeness notice"
      data-testid="data-quality-warning"
      data-quality-status={status}
      className={`rounded-md border px-4 py-3 text-[12.5px] shadow-soft ${containerStyle} ${className}`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
          <DataQualityBadge status={status} />
          <span className="font-semibold text-navy">
            {warnings[0]?.message || DATA_QUALITY_UI_CONFIG[status]?.description}
          </span>
        </div>

        {historyWindow && Number.isFinite(Number(historyWindow.provided_hours)) && Number.isFinite(Number(historyWindow.required_hours)) && (
          <span className="rounded border border-border bg-surface px-2 py-0.5 font-mono text-[11px] font-semibold text-navy">
            History: {historyWindow.provided_hours} / {historyWindow.required_hours} hrs
          </span>
        )}
      </div>

      {warnings.length > 1 && (
        <ul className="mt-2 list-disc pl-5 space-y-0.5 text-[12px] text-navy">
          {warnings.slice(1).map((w, idx) => (
            <li key={`${w.code}-${idx}`}>{w.message}</li>
          ))}
        </ul>
      )}

      {(missingSignals.length > 0 || impactExplanation) && (
        <div className="mt-2 border-t border-border/60 pt-2 text-[11.5px] text-navy-muted space-y-0.5">
          {missingSignals.length > 0 && (
            <p>
              <strong className="text-navy">Missing / Unavailable Signals:</strong>{" "}
              <span>{missingSignals.join(", ")}</span>
            </p>
          )}
          {impactExplanation && (
            <p>
              <strong className="text-navy">Impact on Output:</strong>{" "}
              <span>{impactExplanation}</span>
            </p>
          )}
        </div>
      )}
    </section>
  );
}
