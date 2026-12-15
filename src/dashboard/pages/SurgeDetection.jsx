import { useState } from "react";
import { AlertOctagon, AlertTriangle, RefreshCw, TrendingUp } from "lucide-react";
import PageHeader from "../components/PageHeader";
import ChartCard from "../components/ChartCard";
import StatusBadge from "../components/StatusBadge";
import ModelBadge from "../components/ModelBadge";
import AnomalyTimeline from "../components/AnomalyTimeline";
import CentralContextBanner from "../components/CentralContextBanner";
import OperationalStatusBanner from "../components/OperationalStatusBanner";
import PredictionMetadata from "../components/PredictionMetadata";
import ModelInfoPanel from "../components/ModelInfoPanel";
import DataQualityWarning from "../components/DataQualityWarning";
import PredictionExplanation from "../components/PredictionExplanation";
import { EmptyState, ErrorState, LoadingState, UnavailableState } from "../components/OperationalStates";
import { assessModuleDataQuality } from "../utils/dataQuality";
import { isEngineFallbackOrFailed } from "../utils/uiStates";
import { useMode } from "../../context/ModeContext";
import { OperatingModePill } from "../components/OperatingModeIndicator";
import { useModelMetadata } from "../../context/ModelMetadataContext";
import { useERContext } from "../../context/ERContext";
import {
  SURGE_STATUS as MOCK_STATUS,
  SURGE_DETECTION_MODEL as MOCK_MODEL,
} from "../mockData";

const DEFAULT_TIMELINE = [
  { t: "3 PM", expected: 13, actual: 14, anomaly: false },
  { t: "4 PM", expected: 14, actual: 15, anomaly: false },
  { t: "5 PM", expected: 14, actual: 18, anomaly: false },
  { t: "6 PM", expected: 15, actual: 27, anomaly: true },
  { t: "6:30 PM", expected: 15, actual: 32, anomaly: true },
  { t: "7 PM (proj.)", expected: 14, actual: 29, anomaly: true },
];

const SEVERITY_TONE = { High: "red", Moderate: "amber", Low: "green" };

export default function SurgeDetection() {
  const { mode, isRealMode, isDemoMode } = useMode();
  const { getModelInfo } = useModelMetadata();
  const {
    predictions,
    predictionMeta,
    operationalState,
    loading,
    moduleRefreshing,
    error,
    lastUpdated,
    lastRefreshedAt,
    isCachedResponse,
    cachedDisplayedAt,
    modelStatus,
    hasRunPredictions,
    isStaleOnError,
    refreshModulePrediction,
    retryPredictions,
  } = useERContext();

  const data = predictions?.surge_detection || null;
  const isModuleLoading = Boolean(loading || moduleRefreshing?.surge_detection);
  const moduleModelInfo = getModelInfo("high_demand_model", { predictionPayload: data, predictionMeta });
  const moduleDataQuality = assessModuleDataQuality({
    moduleKey: "surge_detection",
    operationalState,
    predictionPayload: data,
    overviewPayload: predictions,
    error,
    loading: isModuleLoading,
    isDemoMode,
  });

  const surgeFallback = isEngineFallbackOrFailed({ overviewPayload: predictions, engineKey: "surge_detection", modelPayload: data });
  const surgeStatus = (isRealMode
    ? data && !surgeFallback.blocked
      ? {
          status: data.status,
          alertState: data.alert_state || (data.is_surge ? "SURGE_DETECTED" : "NORMAL"),
          severity: data.severity,
          normalRateValue: data.normal_arrival_rate ?? "--",
          currentRateValue: data.current_arrival_rate != null ? `${Math.round(data.current_arrival_rate)}` : "--",
          rateUnit: "patients/hr",
          deviation: data.deviation_percent ?? "--",
          arrivalZ: typeof data.arrival_z_score === "number" ? data.arrival_z_score : null,
          detectedAt: data.detected_at ?? "--",
          description: data.description,
          isSurge: data.is_surge,
          isAvailable: true,
        }
      : {
          status: "--",
          alertState: "--",
          severity: "--",
          normalRateValue: "--",
          currentRateValue: "--",
          rateUnit: "pts/hr",
          deviation: "--",
          arrivalZ: null,
          detectedAt: "--",
          description: "Surge detection is currently unavailable.",
          isSurge: false,
          isAvailable: false,
        }
    : {
        ...MOCK_STATUS,
        alertState: MOCK_STATUS.severity === "Low" ? "NORMAL" : "SURGE_DETECTED",
        arrivalZ: null,
        isSurge: MOCK_STATUS.severity === "High" || MOCK_STATUS.severity === "Moderate",
        isAvailable: true,
      });

  const modelName = isRealMode
    ? data?.model_name || null
    : data?.model_name || MOCK_MODEL;
  const timelineData = isRealMode
    ? data?.timeline || []
    : Array.isArray(data?.timeline) && data.timeline.length > 0
    ? data.timeline
    : DEFAULT_TIMELINE;
  const alertState = surgeStatus.alertState || (surgeStatus.isSurge ? "SURGE_DETECTED" : "NORMAL");
  const isSurge = Boolean(surgeStatus.isSurge);
  const isElevatedOrRecovery = !isSurge && (alertState === "ELEVATED_RISK" || alertState === "RECOVERY");
  const badgeLabel = !surgeStatus.isAvailable
    ? isModuleLoading
      ? "Loading"
      : !error && !hasRunPredictions
      ? "Pending"
      : "Unavailable"
    : alertState === "SURGE_DETECTED"
    ? `${surgeStatus.severity} Surge`
    : alertState === "ELEVATED_RISK"
    ? "Elevated Risk"
    : alertState === "RECOVERY"
    ? "Surge Recovery"
    : "Normal Baseline";
  const badgeTone = !surgeStatus.isAvailable
    ? isModuleLoading || (!error && !hasRunPredictions)
      ? "blue"
      : "amber"
    : alertState === "SURGE_DETECTED"
    ? SEVERITY_TONE[surgeStatus.severity] || "red"
    : isElevatedOrRecovery
    ? "amber"
    : "green";
  const triggeredSignals = Array.isArray(data?.triggered_signals)
    ? data.triggered_signals
    : [];
  const signalMeta = data?.signals || null;
  const policyThresholds = data?.policy_thresholds || null;

  return (
    <div className="flex flex-col gap-6">
      {/* 1. PAGE HEADER */}
      <PageHeader
        section="ANOMALY DETECTION"
        title="Patient Surge Detection"
        subtitle="Abnormal spikes in patient arrival velocity compared against expected operational baselines."
      />

      <div className="-mt-3 flex justify-end"><OperatingModePill mode={mode} responseMode={data?.mode || predictionMeta?.mode || null} showPathway={false} /></div>
      <CentralContextBanner moduleName="Patient Surge Anomaly Detection" />

      {/* Mode / Error Banners */}
      {isRealMode && (
        <OperationalStatusBanner
          loading={loading}
          error={error}
          lastUpdated={lastUpdated}
          modelStatus={modelStatus}
          hasRunPredictions={hasRunPredictions}
          isStaleOnError={isStaleOnError}
          moduleName="Surge"
          onRetry={retryPredictions}
        />
      )}

      <PredictionMetadata
        source={modelName}
        version={isRealMode ? data?.model_version : data?.model_version || "demo-1.0.0"}
        validationStatus={isRealMode ? data?.validation_status : null}
        mode={mode}
        responseMode={data?.mode || predictionMeta?.mode || null}
        generatedAt={data?.generated_at ?? (isRealMode ? null : predictionMeta?.generated_at)}
        observationTimestamp={data?.observation_timestamp || predictions?.observation_timestamp || null}
        lastRefreshedAt={lastRefreshedAt}
        isCached={isCachedResponse}
        cachedDisplayedAt={cachedDisplayedAt}
        freshnessThresholds={predictions?.freshness_thresholds}
      />

      <ModelInfoPanel
        modelKey="high_demand_model"
        predictionPayload={data}
        predictionMeta={predictionMeta}
      />

      <DataQualityWarning assessment={moduleDataQuality} />

      {isRealMode && isModuleLoading && !data ? (
        <LoadingState
          message="Fetching the latest surge detection screening..."
          showSkeleton
          skeletonVariant="cards"
        />
      ) : isRealMode && !surgeStatus.isAvailable ? (
        error && !isStaleOnError ? (
          <ErrorState
            error={error}
            serviceLabel="Surge detection service"
            lastUpdated={lastUpdated}
            onRetry={() => refreshModulePrediction("surge_detection")}
          />
        ) : surgeFallback.blocked ? (
          <UnavailableState
            title="Surge detection service is currently unavailable"
            message="One or more required detection signals or surge engines are unavailable."
            detail={surgeFallback.reason}
            onRetry={() => refreshModulePrediction("surge_detection")}
          />
        ) : (
          <EmptyState
            title="Surge screening pending initialization"
            message="Run live department predictions to evaluate arrival spikes and multi-signal surge criteria."
            actionLabel="Load Surge Detection"
            onAction={() => refreshModulePrediction("surge_detection")}
          />
        )
      ) : null}

      {/* 2. PRIMARY RESULT & MAIN VISUALIZATION */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
        {/* PRIMARY RESULT PANEL */}
        <div className="dashboard-surface p-5 sm:p-6 flex flex-col justify-between">
          <div>
            <div className="flex items-center justify-between border-b border-border pb-3">
              <span className="text-[11px] font-bold uppercase tracking-wider text-teal">
                Primary Surge Anomaly Result
              </span>
              <StatusBadge
                label={badgeLabel}
                tone={badgeTone}
              />
            </div>

            <div className="mt-4">
              <p className="text-[12.5px] font-semibold text-navy-muted">Current Arrival Velocity</p>
              <div className="mt-1 flex items-baseline gap-2">
                <span className="text-4xl font-extrabold tracking-tight text-navy tabular-nums">
                  {surgeStatus.currentRateValue}
                </span>
                <span className="text-[13px] font-semibold text-navy-soft">patients/hour</span>
              </div>
              <p className="mt-2 text-[12.5px] text-navy-muted">
                Arrival Pace Difference:{" "}
                <strong className={isSurge ? "text-red font-semibold" : "text-navy"}>{surgeStatus.deviation} vs typical hour</strong>
              </p>
            </div>

            <div className="mt-5 border-t border-border pt-4">
              <span className="text-[11px] font-bold uppercase tracking-wider text-navy-soft block mb-2">
                Anomaly Parameters
              </span>
              <div className="grid grid-cols-2 gap-2.5 text-[12px]">
                <div className="rounded-2xl border border-border bg-white/75 p-3">
                  <span className="text-[10.5px] font-semibold text-navy-soft block">Expected Baseline</span>
                  <span className="font-bold text-navy tabular-nums">
                    {surgeStatus.normalRateValue !== null && surgeStatus.normalRateValue !== undefined ? `${surgeStatus.normalRateValue} pts/hr` : "--"}
                  </span>
                </div>
                <div className="rounded-2xl border border-border bg-white/75 p-3">
                  <span className="text-[10.5px] font-semibold text-navy-soft block">Detection Time</span>
                  <span className="font-bold text-navy">{surgeStatus.detectedAt || "--"}</span>
                </div>
              </div>
            </div>
          </div>

          <div className="mt-5 border-t border-border pt-3">
            <span className="text-[11px] font-bold uppercase tracking-wider text-navy-soft block mb-1.5">
              Active Detection Signals
            </span>
            <div className="flex flex-wrap gap-1.5 text-[11px] font-semibold">
              <span className={`rounded px-2 py-0.5 border ${
                triggeredSignals.includes("cluster_anomaly")
                  ? "border-red/30 bg-red-tint text-red"
                  : "border-border bg-bg text-navy-muted"
              }`}>
                Cluster Deviation: {triggeredSignals.includes("cluster_anomaly") ? "Triggered" : "Normal"}
              </span>
              <span className={`rounded px-2 py-0.5 border ${
                triggeredSignals.includes("statistical_anomaly")
                  ? "border-red/30 bg-red-tint text-red"
                  : "border-border bg-bg text-navy-muted"
              }`}>
                Arrival Velocity: {triggeredSignals.includes("statistical_anomaly") ? "Triggered" : "Normal"}
              </span>
              <span className={`rounded px-2 py-0.5 border ${
                triggeredSignals.includes("operational_threshold")
                  ? "border-red/30 bg-red-tint text-red"
                  : "border-border bg-bg text-navy-muted"
              }`}>
                Bed Occupancy: {triggeredSignals.includes("operational_threshold") ? "Triggered" : "Normal"}
              </span>
            </div>
          </div>
        </div>

        {/* MAIN VISUALIZATION */}
        <ChartCard
          title="Arrival Velocity vs Baseline Threshold"
          subtitle="Observed arrival rate compared against upper baseline anomaly boundaries"
          icon={AlertOctagon}
          className="xl:col-span-2"
        >
          <AnomalyTimeline data={timelineData} />
        </ChartCard>
      </div>

      {/* 3. SUPPORTING FACTORS */}
      <div className="dashboard-surface p-5 sm:p-6">
        <div className="border-b border-border pb-3 mb-4">
          <h3 className="text-[16px] font-bold text-navy">
            Supporting Operational Factors
          </h3>
          <p className="text-[12.5px] text-navy-soft">
            Arrival velocity, operational demand cluster deviation, and bed occupancy evaluated together
          </p>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-5 text-[13px]">
          <div className="rounded-2xl border border-border bg-white/75 p-3.5">
            <span className="text-[11px] text-navy-soft font-medium block">Observed Velocity</span>
            <span className="font-extrabold text-navy text-lg tabular-nums">{surgeStatus.currentRateValue} pts/hr</span>
            <span className="text-[11px] text-navy-muted block font-semibold">Reported arrival rate</span>
          </div>

          <div className="rounded-2xl border border-border bg-white/75 p-3.5">
            <span className="text-[11px] text-navy-soft font-medium block">Expected Baseline</span>
            <span className="font-extrabold text-navy text-lg tabular-nums">{surgeStatus.normalRateValue || "--"} pts/hr</span>
            <span className="text-[11px] text-navy-muted block">Typical range for hour</span>
          </div>

          <div className="rounded-2xl border border-border bg-white/75 p-3.5">
            <span className="text-[11px] text-navy-soft font-medium block">Velocity Difference</span>
            <span className="font-extrabold text-navy text-lg tabular-nums">{surgeStatus.deviation}</span>
            <span className="text-[11px] text-navy-muted block font-semibold">Vs typical baseline</span>
          </div>

          <div className="rounded-2xl border border-border bg-white/75 p-3.5">
            <span className="text-[11px] text-navy-soft font-medium block">Waiting Population</span>
            <span className="font-extrabold text-navy text-lg tabular-nums">{operationalState?.patients_waiting ?? "--"} pts</span>
            <span className="text-[11px] text-amber-dark block font-semibold">Queue strain</span>
          </div>

          <div className="rounded-2xl border border-border bg-white/75 p-3.5">
            <span className="text-[11px] text-navy-soft font-medium block">Severity Level</span>
            <span className="font-bold text-navy text-lg">{surgeStatus.severity}</span>
            <span className="text-[11px] text-navy-muted block font-semibold">Alert assessment</span>
          </div>
        </div>
      </div>

      {/* 4. OPERATIONAL EXPLANATION */}
      <PredictionExplanation
        moduleKey="surge_detection"
        predictionPayload={data}
        operationalState={operationalState}
        dataQualityAssessment={moduleDataQuality}
        isDemoMode={isDemoMode}
        title="Surge Detection Explanation"
      />

      {/* 5. MODEL INFORMATION */}
      <div className="dashboard-surface p-5 sm:p-6">
        <div className="border-b border-border pb-3 mb-3 flex items-center justify-between">
          <div>
            <h3 className="text-[14px] font-bold uppercase tracking-wider text-navy">
              Model & Telemetry Information
            </h3>
            <p className="text-[12px] text-navy-muted">Technical anomaly detection specifications</p>
          </div>
          <ModelBadge
            model={modelName}
            version={isRealMode ? data?.model_version : "demo-1.0.0"}
            generatedAt={isRealMode ? data?.generated_at : null}
            validationStatus={isRealMode ? data?.validation_status : null}
          />
        </div>

        <div className="grid grid-cols-2 gap-4 sm:grid-cols-4 text-[12.5px]">
          <div>
            <span className="text-[11px] font-semibold text-navy-soft block">Detection Engine</span>
            <span className="font-medium text-navy">Hybrid K-Means &amp; Statistical Surge Detector</span>
          </div>

          <div>
            <span className="text-[11px] font-semibold text-navy-soft block">Signal Pillars</span>
            <span className="font-medium text-teal block">Cluster Distance + Arrival Rate + Occupancy</span>
          </div>

          <div>
            <span className="text-[11px] font-semibold text-navy-soft block">Baseline Reference</span>
            <span className="font-medium text-navy">
              {signalMeta?.statistical_anomaly?.baseline_range
                ? `${signalMeta.statistical_anomaly.baseline_range} pts/hr diurnal norm`
                : "Diurnal Arrival & K-Means Profiles"}
            </span>
          </div>

          <div>
            <span className="text-[11px] font-semibold text-navy-soft block">Operational Thresholds</span>
            <span className="font-mono text-[11.5px] text-navy-muted">
              Dist &ge; {policyThresholds?.cluster_dist_surge ?? 3.67} | Z &ge; {policyThresholds?.z_surge ?? 2.5} | Occ &gt; {policyThresholds?.occupancy_elevated ?? 88}% (Elevated)
            </span>
          </div>
        </div>
      </div>
    </div>
  );
}
