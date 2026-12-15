import { useState } from "react";
import { AlertTriangle, Clock, RefreshCw, ShieldAlert, TrendingUp, Users, BedDouble, LayoutGrid } from "lucide-react";
import PageHeader from "../components/PageHeader";
import ChartCard from "../components/ChartCard";
import StatusBadge from "../components/StatusBadge";
import ModelBadge from "../components/ModelBadge";
import BarList from "../components/BarList";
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

const CROWDING_RISK_LEVELS = ["Low", "Moderate", "High", "Critical"];

const LEVEL_TONE = {
  Low: "green",
  LOW: "green",
  Moderate: "amber",
  MODERATE: "amber",
  High: "red",
  HIGH: "red",
  Critical: "red",
  CRITICAL: "red",
};

function readProb(probs, key) {
  if (!probs || typeof probs !== "object") return 0;
  return Number(
    probs[key] ??
      probs[key.toUpperCase()] ??
      probs[key.toLowerCase()] ??
      0
  );
}

const DEFAULT_TIMELINE = [
  { time: "4:00 PM", level: "Moderate" },
  { time: "6:00 PM", level: "High" },
  { time: "8:00 PM", level: "High" },
  { time: "10:00 PM", level: "Moderate" },
];

export default function CrowdingRisk() {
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

  const data = predictions?.crowding_risk || null;
  const isModuleLoading = Boolean(loading || moduleRefreshing?.crowding_risk);
  const moduleModelInfo = getModelInfo("crowding_model", { predictionPayload: data, predictionMeta });
  const moduleDataQuality = assessModuleDataQuality({
    moduleKey: "crowding_risk",
    operationalState,
    predictionPayload: data,
    overviewPayload: predictions,
    error,
    loading: isModuleLoading,
    isDemoMode,
  });

  const crowdFallback = isEngineFallbackOrFailed({ overviewPayload: predictions, engineKey: "crowding_risk", modelPayload: data });
  const crowdingSummary = (isRealMode
    ? data && !crowdFallback.blocked
      ? {
          level: data.crowding_level || "--",
          score: data.crowding_score ?? "--",
          window: data.expected_window || "Next 3 Hours",
          isAvailable: Boolean(data.crowding_level),
        }
      : { level: "--", score: "--", window: "Unavailable", isAvailable: false }
    : {
        level: data?.crowding_level || "HIGH",
        score: data?.crowding_score ?? 72,
        window: data?.expected_window || "Next 3 Hours",
        isAvailable: true,
      });

  const modelName = isRealMode
    ? data?.model_name || null
    : data?.model_name || "Supervised XGBoost Classifier (Demo Simulator)";

  const probabilityBars = isRealMode
    ? data?.probabilities
      ? [
          { label: "Critical Risk", value: Math.round(readProb(data.probabilities, "Critical") * 100), tone: "red" },
          { label: "High Risk", value: Math.round(readProb(data.probabilities, "High") * 100), tone: "red" },
          { label: "Moderate Risk", value: Math.round(readProb(data.probabilities, "Moderate") * 100), tone: "amber" },
          { label: "Low Risk", value: Math.round(readProb(data.probabilities, "Low") * 100), tone: "green" },
        ]
      : []
    : [
        { label: "Critical Risk", value: 10, tone: "red" },
        { label: "High Risk", value: 65, tone: "red" },
        { label: "Moderate Risk", value: 20, tone: "amber" },
        { label: "Low Risk", value: 5, tone: "green" },
      ];

  const timelineRows = isRealMode ? data?.risk_timeline || [] : DEFAULT_TIMELINE;

  const isCriticalOrHigh = ["CRITICAL", "HIGH"].includes(String(crowdingSummary.level || "").toUpperCase());

  return (
    <div className="flex flex-col gap-6">
      {/* 1. PAGE HEADER */}
      <PageHeader
        section="CAPACITY THREAT"
        title="ED Crowding Risk"
        subtitle="Overall ED crowding risk assessment based on occupancy, arrivals, and staffing."
      />

      <div className="-mt-3 flex justify-end"><OperatingModePill mode={mode} responseMode={data?.mode || predictionMeta?.mode || null} showPathway={false} /></div>
      <CentralContextBanner moduleName="Crowding Risk Prediction" />

      {/* Mode / Error Banners */}
      {isRealMode && (
        <OperationalStatusBanner
          loading={loading}
          error={error}
          lastUpdated={lastUpdated}
          modelStatus={modelStatus}
          hasRunPredictions={hasRunPredictions}
          isStaleOnError={isStaleOnError}
          moduleName="Crowding"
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
        modelKey="crowding_model"
        predictionPayload={data}
        predictionMeta={predictionMeta}
      />

      <DataQualityWarning assessment={moduleDataQuality} />

      {isRealMode && loading && !data ? (
        <LoadingState
          message="Fetching the latest crowding risk assessment..."
          showSkeleton
          skeletonVariant="cards"
        />
      ) : isRealMode && !crowdingSummary.isAvailable ? (
        error && !isStaleOnError ? (
          <ErrorState
            error={error}
            serviceLabel="Crowding risk service"
            lastUpdated={lastUpdated}
            onRetry={retryPredictions}
          />
        ) : crowdFallback.blocked ? (
          <UnavailableState
            title="Crowding risk service is currently unavailable"
            message="Crowding classifier is unavailable. No new crowding assessment could be generated."
            detail={crowdFallback.reason}
            onRetry={() => refreshModulePrediction("crowding_risk")}
          />
        ) : (
          <EmptyState
            title="Crowding assessment pending initialization"
            message="Run live department predictions to calculate crowding probability and risk index."
            actionLabel="Load Crowding Risk Prediction"
            onAction={() => refreshModulePrediction("crowding_risk")}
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
                Primary Crowding Result
              </span>
              <StatusBadge
                label={crowdingSummary.level}
                tone={LEVEL_TONE[crowdingSummary.level] || "amber"}
              />
            </div>

            <div className="mt-4">
              <p className="text-[12.5px] font-semibold text-navy-muted">Crowding Risk Assessment</p>
              <div className="mt-1 flex items-baseline gap-2">
                <span className="text-4xl font-extrabold tracking-tight text-navy tabular-nums">
                  {crowdingSummary.score}
                </span>
                <span className="text-[13px] font-semibold text-navy-soft">/ 100 Risk Score</span>
              </div>
              <p className="mt-2 text-[12.5px] text-navy-muted">
                Assessment window: <strong className="text-navy">{crowdingSummary.window}</strong>
              </p>
            </div>

            {/* Risk Spectrum Scale */}
            <div className="mt-5 border-t border-border pt-4">
              <span className="text-[11px] font-bold uppercase tracking-wider text-navy-soft block mb-2">
                Risk Spectrum Scale
              </span>
              <div className="grid grid-cols-4 gap-1.5 text-center text-[11px] font-semibold">
                {CROWDING_RISK_LEVELS.map((lvl) => {
                  const isActive = lvl.toUpperCase() === (crowdingSummary.level || "").toUpperCase();
                  return (
                    <div
                      key={lvl}
                      className={`rounded-xl py-1.5 border transition-colors ${
                        isActive
                          ? "border-teal bg-teal text-white shadow-xs"
                          : "border-border bg-white/75 text-navy-soft"
                      }`}
                    >
                      {lvl}
                    </div>
                  );
                })}
              </div>
            </div>
          </div>

          <div className="mt-5 border-t border-border pt-3">
            <span className="text-[11px] font-bold uppercase tracking-wider text-navy-soft block mb-1">Current Occupancy</span>
            <span className="text-lg font-extrabold text-navy tabular-nums">
              {operationalState?.occupancy_percent ?? "--"}% capacity
            </span>
          </div>
        </div>

        {/* MAIN VISUALIZATION */}
        <ChartCard
          title="Class Probability Distribution & Projected Timeline"
          subtitle="XGBoost Classifier class probabilities and evening risk timeline"
          icon={ShieldAlert}
          className="xl:col-span-2"
        >
          <div className="flex flex-col gap-5">
            <div>
              <p className="mb-2 text-[11.5px] font-bold uppercase tracking-wider text-navy-soft">
                Model Class Probability Distribution
              </p>
              <BarList
                items={probabilityBars.map((p) => ({
                  label: p.label,
                  value: p.value,
                  max: 100,
                  tone: p.tone,
                  valueLabel: `${p.value}%`,
                }))}
              />
            </div>

            <div className="border-t border-border pt-4">
              <p className="mb-2 text-[11.5px] font-bold uppercase tracking-wider text-navy-soft">
                Projected Evening Crowding Timeline
              </p>
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                {timelineRows.map((row) => (
                  <div key={row.time} className="rounded-xl border border-border bg-white/75 p-2.5 flex items-center justify-between">
                    <span className="text-[12px] font-medium text-navy">{row.time}</span>
                    <StatusBadge label={row.level} tone={LEVEL_TONE[row.level] || "amber"} />
                  </div>
                ))}
              </div>
            </div>
          </div>
        </ChartCard>
      </div>

      {/* 3. SUPPORTING FACTORS */}
      <div className="dashboard-surface p-5 sm:p-6">
        <div className="border-b border-border pb-3 mb-4">
          <h3 className="text-[16px] font-bold text-navy">
            Current Department Observations
          </h3>
          <p className="text-[12.5px] text-navy-soft">
            Observed operational measurements used to estimate crowding pressure (not proven causal claims)
          </p>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-6 text-[13px]">
          <div className="rounded-2xl border border-border bg-white/75 p-3.5">
            <span className="text-[11px] text-navy-soft font-medium block">Bed Occupancy</span>
            <span className="font-extrabold text-navy text-lg tabular-nums">{operationalState.occupancy_percent ?? "--"}%</span>
            <span className="text-[11px] text-amber-dark block font-semibold">Reported utilization</span>
          </div>

          <div className="rounded-2xl border border-border bg-white/75 p-3.5">
            <span className="text-[11px] text-navy-soft font-medium block">Patients Waiting</span>
            <span className="font-extrabold text-navy text-lg tabular-nums">{operationalState.patients_waiting ?? "--"} pts</span>
            <span className="text-[11px] text-amber-dark block font-semibold">Active queue</span>
          </div>

          <div className="rounded-2xl border border-border bg-white/75 p-3.5">
            <span className="text-[11px] text-navy-soft font-medium block">Arrival Rate</span>
            <span className="font-extrabold text-navy text-lg tabular-nums">{operationalState.arrival_rate ?? "--"} pts/hr</span>
            <span className="text-[11px] text-navy-muted block">Inflow active</span>
          </div>

          <div className="rounded-2xl border border-border bg-white/75 p-3.5">
            <span className="text-[11px] text-navy-soft font-medium block">Available Beds</span>
            <span className="font-extrabold text-navy text-lg tabular-nums">{operationalState.available_beds ?? "--"} beds</span>
            <span className="text-[11px] text-teal block font-semibold">Beds open</span>
          </div>

          <div className="rounded-2xl border border-border bg-white/75 p-3.5">
            <span className="text-[11px] text-navy-soft font-medium block">Active Physicians / Nurses</span>
            <span className="font-extrabold text-navy text-lg tabular-nums">{operationalState.available_doctors ?? "--"} MD / {operationalState.available_nurses ?? "--"} RN</span>
            <span className="text-[11px] text-navy-muted block font-semibold">On shift</span>
          </div>

          <div className="rounded-2xl border border-border bg-white/75 p-3.5">
            <span className="text-[11px] text-navy-soft font-medium block">Acuity Index</span>
            <span className="font-extrabold text-navy text-lg tabular-nums">Level {operationalState.severity_level ?? "--"}</span>
            <span className="text-[11px] text-navy-muted block font-semibold">Reported severity</span>
          </div>
        </div>
      </div>

      {/* 4. OPERATIONAL EXPLANATION */}
      <PredictionExplanation
        moduleKey="crowding_risk"
        predictionPayload={data}
        operationalState={operationalState}
        dataQualityAssessment={moduleDataQuality}
        isDemoMode={isDemoMode}
        title="Crowding Risk Explanation"
      />

      {/* 5. MODEL INFORMATION */}
      <div className="dashboard-surface p-5 sm:p-6">
        <div className="border-b border-border pb-3 mb-3 flex items-center justify-between">
          <div>
            <h3 className="text-[14px] font-bold uppercase tracking-wider text-navy">
              Model & Telemetry Information
            </h3>
            <p className="text-[12px] text-navy-muted">Technical model specifications and inference telemetry</p>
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
            <span className="text-[11px] font-semibold text-navy-soft block">Model Engine</span>
            <span className="font-medium text-navy">{modelName}</span>
          </div>

          <div>
            <span className="text-[11px] font-semibold text-navy-soft block">Telemetry Source</span>
            <span className="font-medium text-teal block">FastAPI Crowding Classifier Service</span>
          </div>

          <div>
            <span className="text-[11px] font-semibold text-navy-soft block">Inference Latency</span>
            <span className="font-mono font-medium text-navy">
              {data?.latency_ms != null ? `${data.latency_ms} ms` : isDemoMode ? "Demo simulated" : "Not reported"}
            </span>
          </div>

          <div>
            <span className="text-[11px] font-semibold text-navy-soft block">Evaluation Window</span>
            <span className="font-mono text-[11.5px] text-navy-muted">Next 3 Hours</span>
          </div>
        </div>
      </div>
    </div>
  );
}
