import { useState } from "react";
import {
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  Cpu,
  FileCheck2,
  Info,
  Lock,
  ShieldAlert,
} from "lucide-react";
import ModelStatus from "./ModelStatus";
import { useModelMetadata } from "../../context/ModelMetadataContext";

const WARNING_BOX_STYLE = {
  critical: "border-red/35 bg-red-tint/70 text-red-dark",
  warning: "border-amber/50 bg-amber-tint/70 text-amber-dark",
  info: "border-border bg-bg text-navy-muted",
};

/**
 * Transparent model information and health panel displaying manifest metadata,
 * validation status, load/evaluation timestamps, availability vs predictive quality
 * distinction, and authoritative warnings.
 */
export default function ModelInfoPanel({
  modelKey,
  predictionPayload = null,
  predictionMeta = null,
  defaultExpanded = false,
  className = "",
}) {
  const { getModelInfo } = useModelMetadata();
  const [expanded, setExpanded] = useState(defaultExpanded);

  const info = getModelInfo(modelKey, { predictionPayload, predictionMeta });
  if (!info) return null;

  const hasCriticalOrWarn = info.warnings.some(
    (w) => w.severity === "critical" || w.severity === "warning"
  );

  return (
    <section
      aria-label={`Model metadata and health for ${info.modelName}`}
      data-testid="model-info-panel"
      className={`rounded-lg border border-border bg-surface text-[12px] text-navy shadow-soft ${className}`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <Cpu className="h-3.5 w-3.5 shrink-0 text-blue" aria-hidden="true" />
          <span className="font-semibold text-navy" data-testid="model-info-name">
            {info.modelName}
          </span>
          <ModelStatus
            healthStatus={info.healthStatus}
            modelVersion={info.modelVersion}
            versionMismatch={info.versionMismatch}
            isDemoMode={info.lifecycleStage === "DEMO"}
          />
          {info.lifecycleStage && info.lifecycleStage !== "DEMO" && (
            <span className="rounded border border-border bg-bg px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-navy-muted">
              {info.lifecycleStage}
            </span>
          )}
        </div>

        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          aria-expanded={expanded}
          data-testid="model-info-toggle"
          className="inline-flex items-center gap-1 rounded border border-border bg-bg px-2.5 py-1 text-[11px] font-semibold text-navy-muted transition-colors hover:bg-surface hover:text-navy"
        >
          <span>{expanded ? "Hide Model Details" : "Model Info"}</span>
          {expanded ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
        </button>
      </div>

      {hasCriticalOrWarn && (
        <div className="border-t border-border/70 px-4 py-2 space-y-1.5" data-testid="model-info-warnings">
          {info.warnings
            .filter((w) => w.severity === "critical" || w.severity === "warning")
            .map((w) => (
              <div
                key={w.code}
                className={`flex items-start gap-2 rounded border px-2.5 py-1.5 text-[11.5px] font-medium ${
                  WARNING_BOX_STYLE[w.severity] || WARNING_BOX_STYLE.warning
                }`}
              >
                {w.severity === "critical" ? (
                  <ShieldAlert className="h-3.5 w-3.5 shrink-0 mt-0.5" aria-hidden="true" />
                ) : (
                  <AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-0.5" aria-hidden="true" />
                )}
                <span>{w.message}</span>
              </div>
            ))}
        </div>
      )}

      {expanded && (
        <div className="border-t border-border/70 px-4 py-3 space-y-3" data-testid="model-info-details">
          <div className="grid grid-cols-1 gap-x-6 gap-y-2.5 sm:grid-cols-2 lg:grid-cols-3 text-[11.5px]">
            <div>
              <span className="text-[10.5px] font-semibold uppercase tracking-wide text-navy-soft block">
                Model ID & Version
              </span>
              <span className="font-mono font-semibold text-navy">
                {info.modelId} {info.modelVersion ? `(v${info.modelVersion})` : "(Version unavailable)"}
              </span>
            </div>

            <div>
              <span className="text-[10.5px] font-semibold uppercase tracking-wide text-navy-soft block">
                Algorithm
              </span>
              <span className="font-medium text-navy">
                {info.algorithm || (info.restrictedByRbac ? "Restricted (monitoring:view required)" : "Not recorded")}
              </span>
            </div>

            <div>
              <span className="text-[10.5px] font-semibold uppercase tracking-wide text-navy-soft block">
                Artifact Validation Status
              </span>
              <span className="inline-flex items-center gap-1 font-medium text-navy">
                <FileCheck2 className="h-3.5 w-3.5 text-blue shrink-0" aria-hidden="true" />
                <span>{info.validationStatus || "Unavailable"}</span>
              </span>
            </div>

            <div>
              <span className="text-[10.5px] font-semibold uppercase tracking-wide text-navy-soft block">
                Last Successful Load Time
              </span>
              <span className="font-mono text-navy">
                {info.lastLoadedMeta.isValid ? info.lastLoadedMeta.formatted : "Unavailable"}
              </span>
            </div>

            <div>
              <span className="text-[10.5px] font-semibold uppercase tracking-wide text-navy-soft block">
                Last Evaluation Timestamp
              </span>
              <span className="font-mono text-navy">
                {info.lastEvaluationMeta.isValid
                  ? info.lastEvaluationMeta.formatted
                  : info.restrictedByRbac
                  ? "Restricted by RBAC"
                  : "Not recorded"}
              </span>
            </div>

            <div>
              <span className="text-[10.5px] font-semibold uppercase tracking-wide text-navy-soft block">
                Evaluation Report Reference
              </span>
              <span className="font-mono text-navy break-all">
                {info.evaluationReport || (info.restrictedByRbac ? "Restricted by RBAC" : "Not recorded")}
              </span>
            </div>
          </div>

          <div
            data-testid="availability-vs-quality-notice"
            className="rounded-md border border-border bg-bg px-3 py-2 text-[11.5px] text-navy-muted space-y-1"
          >
            <div className="flex items-start gap-2">
              <Info className="h-3.5 w-3.5 shrink-0 text-blue mt-0.5" aria-hidden="true" />
              <div>
                <p className="font-semibold text-navy">{info.availabilityVsQuality.availabilitySummary}</p>
                <p className="text-navy-muted">{info.availabilityVsQuality.qualitySummary}</p>
              </div>
            </div>
          </div>

          {info.warnings
            .filter((w) => w.severity === "info")
            .map((w) => (
              <div
                key={w.code}
                className="flex items-start gap-2 rounded border border-border bg-bg px-2.5 py-1.5 text-[11px] text-navy-muted"
              >
                {w.code === "METADATA_UNAVAILABLE" && info.restrictedByRbac ? (
                  <Lock className="h-3.5 w-3.5 shrink-0 text-navy-soft mt-0.5" aria-hidden="true" />
                ) : (
                  <Info className="h-3.5 w-3.5 shrink-0 text-blue mt-0.5" aria-hidden="true" />
                )}
                <span>{w.message}</span>
              </div>
            ))}
        </div>
      )}
    </section>
  );
}
