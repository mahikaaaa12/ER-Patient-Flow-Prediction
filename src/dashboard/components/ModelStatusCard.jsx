import { Activity, Cpu, Database, Layers, RefreshCw, ShieldAlert, TrendingUp } from "lucide-react";
import PageCard from "./PageCard";
import ModelStatus from "./ModelStatus";
import { useModelMetadata } from "../../context/ModelMetadataContext";
import { useMode } from "../../context/ModeContext";
import { PRODUCTION_MODEL_SPECS } from "../utils/modelStatus";

const ICON_BY_KEY = {
  patient_volume_model: TrendingUp,
  waiting_time_model: Cpu,
  crowding_model: Layers,
  flow_pattern_model: Database,
  high_demand_model: ShieldAlert,
};

export default function ModelStatusCard({ className = "" }) {
  const { isDemoMode } = useMode();
  const {
    loading,
    error,
    manifestVerified,
    manifestVersion,
    lastLoadedAt,
    refreshModelRegistry,
    getModelInfo,
  } = useModelMetadata();

  const models = PRODUCTION_MODEL_SPECS.map((spec) => {
    const info = getModelInfo(spec.monitoringKey);
    return {
      ...info,
      spec,
      icon: ICON_BY_KEY[spec.monitoringKey] || Activity,
    };
  });

  return (
    <PageCard
      title="Production Model Health & Version Registry"
      subtitle="Authoritative model versions, artifact verification, and serving status from backend manifest & monitoring"
      icon={Activity}
      className={className}
      action={
        <button
          type="button"
          onClick={refreshModelRegistry}
          disabled={loading}
          className="inline-flex items-center gap-1.5 rounded-md border border-border bg-bg px-2.5 py-1 text-[11.5px] font-semibold text-navy-soft transition-colors hover:bg-surface hover:text-navy disabled:opacity-50"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh Status
        </button>
      }
    >
      {error && !isDemoMode && (
        <div className="mb-3 rounded border border-amber/40 bg-amber-tint/70 px-3 py-2 text-[12px] font-medium text-amber-dark">
          Backend health/registry metadata warning: {error}
        </div>
      )}

      {manifestVerified === false && !isDemoMode && (
        <div className="mb-3 rounded border border-red/40 bg-red-tint px-3 py-2 text-[12px] font-semibold text-red-dark">
          Artifact manifest verification failed or unconfirmed. Model outputs must not be treated as verified.
        </div>
      )}

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
        {models.map((item) => {
          const Icon = item.icon;
          return (
            <div
              key={item.monitoringKey}
              className="flex flex-col justify-between rounded-md border border-border bg-bg p-3.5 shadow-soft"
            >
              <div>
                <div className="flex items-start justify-between gap-2">
                  <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-border bg-surface text-navy">
                    <Icon className="h-3.5 w-3.5" strokeWidth={2} />
                  </span>
                  <ModelStatus
                    healthStatus={item.healthStatus}
                    modelVersion={item.modelVersion}
                    versionMismatch={item.versionMismatch}
                    isDemoMode={isDemoMode}
                  />
                </div>
                <h4 className="mt-2.5 text-[13px] font-semibold text-navy">{item.modelName}</h4>
                <p className="mt-0.5 text-[11px] font-medium text-navy-soft">
                  {item.algorithm || item.spec.modelId}
                </p>
              </div>
              <div className="mt-2.5 border-t border-border/60 pt-2 text-[10.5px] font-medium text-navy-muted space-y-0.5">
                <p className="truncate" title={item.validationStatus || "Unavailable"}>
                  Validation: {item.validationStatus || "Unavailable"}
                </p>
                <p className="font-mono text-navy-soft truncate">
                  Loaded:{" "}
                  {item.lastLoadedMeta.isValid ? item.lastLoadedMeta.formatted : "Unavailable"}
                </p>
              </div>
            </div>
          );
        })}
      </div>

      <p className="mt-3 text-[11px] text-navy-soft">
        {manifestVersion ? `Manifest v${manifestVersion}` : "Manifest version unavailable"}
        {lastLoadedAt ? ` • Last registry load recorded` : ""}
        {" • Availability status indicates artifact loading and serving health only, separate from predictive accuracy."}
      </p>
    </PageCard>
  );
}
