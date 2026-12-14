import { Cpu } from "lucide-react";
import {
  formatTimestampWithTimezone,
  resolvePredictionSource,
} from "../utils/predictionMetadata";
import ModelStatus from "./ModelStatus";

// Compact pill identifying verified model source, version, health status, validation status, and generation timestamp.
export default function ModelBadge({
  model,
  version = null,
  generatedAt = null,
  validationStatus = null,
  healthStatus = null,
  versionMismatch = null,
  isDemoMode = false,
}) {
  const source = resolvePredictionSource(model);
  const tsMeta = formatTimestampWithTimezone(generatedAt);

  return (
    <span className="inline-flex flex-wrap items-center gap-1.5 rounded-md border border-border bg-bg px-2.5 py-1 text-[11.5px] font-medium text-navy-muted">
      <Cpu className="h-3.5 w-3.5 text-blue" strokeWidth={2} aria-hidden="true" />
      <span className="text-navy-soft">Source:</span>
      <span className="font-mono font-semibold text-navy">{source.label}</span>
      {healthStatus ? (
        <ModelStatus
          healthStatus={healthStatus}
          modelVersion={version}
          versionMismatch={versionMismatch}
          isDemoMode={isDemoMode}
          compact
        />
      ) : (
        version && (
          <span className="rounded bg-surface px-1.5 py-0.5 font-mono text-[10.5px] font-semibold text-blue border border-border">
            v{String(version).replace(/^v/i, "")}
          </span>
        )
      )}
      {validationStatus && (
        <span
          className="rounded bg-surface px-1.5 py-0.5 text-[10.5px] font-semibold text-navy-muted border border-border max-w-[200px] truncate"
          title={validationStatus}
        >
          {validationStatus}
        </span>
      )}
      {tsMeta.shortTime && (
        <span className="font-mono text-[10.5px] text-navy-soft" title={tsMeta.formatted}>
          @{tsMeta.shortTime}
        </span>
      )}
    </span>
  );
}
