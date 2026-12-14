import {
  AlertTriangle,
  CheckCircle2,
  HelpCircle,
  ShieldAlert,
  XCircle,
} from "lucide-react";
import {
  MODEL_HEALTH_STATUS,
  MODEL_HEALTH_UI_CONFIG,
  normalizeModelVersion,
  resolveAuthoritativeModelHealth,
} from "../utils/modelStatus";

const TONE_CLASSES = {
  teal: "border-teal/35 bg-teal-tint text-teal",
  amber: "border-amber/50 bg-amber-tint text-amber-dark",
  red: "border-red/40 bg-red-tint text-red-dark",
  muted: "border-border-strong bg-bg text-navy-soft",
};

const ICON_BY_STATUS = {
  [MODEL_HEALTH_STATUS.AVAILABLE]: CheckCircle2,
  [MODEL_HEALTH_STATUS.DEGRADED]: AlertTriangle,
  [MODEL_HEALTH_STATUS.UNAVAILABLE]: XCircle,
  [MODEL_HEALTH_STATUS.VALIDATION_FAILED]: ShieldAlert,
  [MODEL_HEALTH_STATUS.UNKNOWN]: HelpCircle,
};

/**
 * Reusable ModelStatus badge displaying backend-authoritative model operational health
 * and optional model version / mismatch alerts. Never infers AVAILABLE on its own.
 */
export default function ModelStatus({
  healthStatus = null,
  modelVersion = null,
  versionMismatch = null,
  isDemoMode = false,
  compact = false,
  className = "",
}) {
  const resolvedStatus = resolveAuthoritativeModelHealth({
    backendHealthStatus: healthStatus,
    isDemoMode,
  });

  const cfg = MODEL_HEALTH_UI_CONFIG[resolvedStatus] || MODEL_HEALTH_UI_CONFIG.UNKNOWN;
  const Icon = ICON_BY_STATUS[resolvedStatus] || HelpCircle;
  const cleanVersion = normalizeModelVersion(modelVersion);
  const badgeLabel = isDemoMode ? "DEMO / NOT PROD" : cfg.label;

  return (
    <span
      role="status"
      data-testid="model-status-badge"
      data-health-status={resolvedStatus}
      title={cfg.description}
      className={`inline-flex flex-wrap items-center gap-1.5 ${className}`}
    >
      <span
        className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[10.5px] font-bold tracking-wide uppercase ${
          TONE_CLASSES[cfg.tone] || TONE_CLASSES.muted
        }`}
      >
        <Icon className="h-3 w-3 shrink-0" strokeWidth={2.2} aria-hidden="true" />
        <span>{compact ? cfg.shortLabel : badgeLabel}</span>
      </span>

      {cleanVersion && (
        <span
          data-testid="model-version-tag"
          className="rounded border border-border bg-surface px-1.5 py-0.5 font-mono text-[10.5px] font-semibold text-blue"
        >
          v{cleanVersion}
        </span>
      )}

      {versionMismatch?.hasMismatch && (
        <span
          data-testid="model-version-mismatch-tag"
          title={versionMismatch.message}
          className="inline-flex items-center gap-1 rounded border border-amber/50 bg-amber-tint px-1.5 py-0.5 text-[10.5px] font-bold text-amber-dark"
        >
          <AlertTriangle className="h-3 w-3" aria-hidden="true" />
          Version Mismatch
        </span>
      )}
    </span>
  );
}
