import { useState } from "react";
import { AlertTriangle, Clock, RefreshCw, Sparkles, TrendingUp, Users, BedDouble, Stethoscope, Percent } from "lucide-react";
import PageHeader from "../components/PageHeader";
import ChartCard from "../components/ChartCard";
import StatusBadge from "../components/StatusBadge";
import ModelBadge from "../components/ModelBadge";
import TrendChart from "../components/TrendChart";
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
import { useModelMetadata } from "../../context/ModelMetadataContext";
import { useERContext } from "../../context/ERContext";

function parsePredictionValue(val) {
  if (val === null || val === undefined || val === "") return null;
  const num = typeof val === "number" ? val : parseFloat(val);
  return Number.isFinite(num) ? num : null;
}

function extractWaitTime(data) {
  if (!data) return null;
  const candidates = [
    data.waiting_time_minutes,
    data.predicted_wait_time,
    data.expected_wait_time,
    data.wait_time,
  ];
  for (const c of candidates) {
    const parsed = parsePredictionValue(c);
    if (parsed !== null) return parsed;
  }
  return null;
}

const DEFAULT_TREND = [
  { t: "12 AM", value: 22, kind: "observed" },
  { t: "3 AM", value: 18, kind: "observed" },
  { t: "6 AM", value: 24, kind: "observed" },
  { t: "9 AM", value: 33, kind: "observed" },
  { t: "12 PM", value: 37, kind: "observed" },
  { t: "3 PM", value: 34, kind: "observed" },
  { t: "6 PM", value: 44, kind: "observed" },
  { t: "9 PM (proj.)", value: 60, kind: "forecast" },
];

export default function WaitingTime() {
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

  const data = predictions?.waiting_time || null;
  const currentOperationalState = operationalState;
  const isModuleLoading = Boolean(loading || moduleRefreshing?.waiting_time);
  const moduleModelInfo = getModelInfo("waiting_time_model", { predictionPayload: data, predictionMeta });
  const moduleDataQuality = assessModuleDataQuality({
    moduleKey: "waiting_time",
    operationalState: currentOperationalState,
    predictionPayload: data,
    overviewPayload: predictions,
    error,
    loading: isModuleLoading,
    isDemoMode,
  });
  const waitVal = extractWaitTime(data);
  const pred1hVal = parsePredictionValue(data?.predicted_1h);
  const predPeakVal = parsePredictionValue(data?.predicted_peak);

  const waitFallback = isEngineFallbackOrFailed({ overviewPayload: predictions, engineKey: "waiting_time", modelPayload: data });
  const waitingStatus = isRealMode
    ? data && waitVal !== null && !waitFallback.blocked
      ? {
          currentAvg: Math.round(waitVal),
          predicted1h: pred1hVal !== null ? Math.round(pred1hVal) : "--",
          predictedPeak: predPeakVal !== null ? Math.round(predPeakVal) : "--",
          trend: data.trend || "--",
          model: data.model_name || null,
          isAvailable: true,
        }
      : {
          currentAvg: "--",
          predicted1h: "--",
          predictedPeak: "--",
          trend: "--",
          model: null,
          isAvailable: false,
        }
    : {
        currentAvg: waitVal !== null ? Math.round(waitVal) : 42,
        predicted1h: pred1hVal !== null ? Math.round(pred1hVal) : 50,
        predictedPeak: predPeakVal !== null ? Math.round(predPeakVal) : 65,
        trend: data?.trend || "Increasing",
        model: data?.model_name || "Supervised XGBoost Regressor (Demo Simulator)",
        isAvailable: true,
      };

  const trendIsIncreasing = waitingStatus.trend === "Increasing";
  const trendSeries = isRealMode
    ? data?.hourly_trend && data.hourly_trend.length > 0
      ? data.hourly_trend
      : []
    : DEFAULT_TREND;

  return (
    <div className="flex flex-col gap-6">
      {/* 1. PAGE HEADER */}
      <PageHeader
        section="CARE THROUGHPUT"
        title="Patient Waiting Time"
        subtitle="Live expected wait times, queue progression, and 24-hour wait projections."
      />

      <CentralContextBanner moduleName="Expected Waiting Time" />

      {/* Mode / Error Banners */}
      {isRealMode && (
        <OperationalStatusBanner
          loading={loading}
          error={error}
          lastUpdated={lastUpdated}
          modelStatus={modelStatus}
          hasRunPredictions={hasRunPredictions}
          isStaleOnError={isStaleOnError}
          moduleName="Wait Time"
          onRetry={retryPredictions}
        />
      )}

      <PredictionMetadata
        source={waitingStatus.model}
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
        modelKey="waiting_time_model"
        predictionPayload={data}
        predictionMeta={predictionMeta}
      />

      <DataQualityWarning assessment={moduleDataQuality} />

      {isRealMode && isModuleLoading && !data ? (
        <LoadingState
          message="Fetching the latest waiting-time estimate..."
          showSkeleton
          skeletonVariant="chart"
        />
      ) : isRealMode && !waitingStatus.isAvailable ? (
        error && !isStaleOnError ? (
          <ErrorState
            error={error}
            serviceLabel="Waiting-time service"
            lastUpdated={lastUpdated}
            onRetry={() => refreshModulePrediction("waiting_time")}
          />
        ) : waitFallback.blocked ? (
          <UnavailableState
            title="Waiting-time service is currently unavailable"
            message="Waiting-time prediction engine is unavailable. No verified estimate could be generated."
            detail={waitFallback.reason}
            onRetry={() => refreshModulePrediction("waiting_time")}
          />
        ) : (
          <EmptyState
            title="Waiting-time estimate pending initialization"
            message="Waiting-time evaluation is ready to run using current live operational state."
            actionLabel="Load Waiting-Time Prediction"
            onAction={() => refreshModulePrediction("waiting_time")}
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
                Primary Waiting Result
              </span>
              <StatusBadge label={`${waitingStatus.trend} Trend`} tone={trendIsIncreasing ? "amber" : "teal"} />
            </div>

            <div className="mt-4">
              <p className="text-[12.5px] font-semibold text-navy-muted">Current Expected Waiting Time</p>
              <div className="mt-1 flex items-baseline gap-2">
                <span className="text-4xl font-extrabold tracking-tight text-navy tabular-nums">
                  {waitingStatus.isAvailable ? waitingStatus.currentAvg : "--"}
                </span>
                <span className="text-[13px] font-semibold text-navy-soft">minutes</span>
              </div>
              <p className="mt-2 text-[12.5px] text-navy-muted">
                Queue population:{" "}
                <strong className="text-navy">
                  {currentOperationalState?.patients_waiting ?? "--"} patients
                </strong>
              </p>
            </div>

            <div className="mt-5 border-t border-border pt-4 grid grid-cols-2 gap-3">
              <div className="rounded-2xl border border-border bg-white/75 p-3.5">
                <span className="text-[11px] font-semibold text-navy-soft block">1-Hour Projection</span>
                <span className="text-xl font-extrabold text-navy mt-0.5 block tabular-nums">
                  {waitingStatus.isAvailable ? `${waitingStatus.predicted1h} min` : "--"}
                </span>
              </div>

              <div className="rounded-2xl border border-border bg-white/75 p-3.5">
                <span className="text-[11px] font-semibold text-navy-soft block">Peak Projection</span>
                <span className="text-xl font-extrabold text-navy mt-0.5 block tabular-nums">
                  {waitingStatus.isAvailable ? `${waitingStatus.predictedPeak} min` : "--"}
                </span>
              </div>
            </div>
          </div>

          <div className="mt-5 border-t border-border pt-3">
            <span className="text-[11px] font-bold uppercase tracking-wider text-navy-soft block mb-2">Care Pipeline</span>
            <div className="flex items-center justify-between text-[11.5px] text-navy-muted font-medium">
              <span>Triage</span>
              <span>→</span>
              <span>MD Exam</span>
              <span>→</span>
              <span>Treatment</span>
              <span>→</span>
              <span>Disposition</span>
            </div>
          </div>
        </div>

        {/* MAIN VISUALIZATION */}
        <ChartCard
          title="Hourly Waiting Time Trend"
          subtitle="Expected wait times evaluated across 24-hour operational curve"
          icon={Clock}
          className="xl:col-span-2"
        >
          {trendSeries && trendSeries.length > 0 ? (
            <TrendChart
              data={trendSeries}
              height={260}
              color="var(--color-amber)"
              forecastColor="var(--color-red)"
              valueSuffix=" min"
              historicalLabel="Evaluated Wait Curve"
            />
          ) : (
            <div className="flex h-[260px] items-center justify-center rounded border border-dashed border-border bg-bg text-[13px] text-navy-soft font-medium">
              Waiting-time trend graph unavailable.
            </div>
          )}
        </ChartCard>
      </div>

      {/* 3. SUPPORTING OBSERVATIONS */}
      <div className="rounded-md border border-border bg-surface p-5 shadow-soft">
        <div className="border-b border-border pb-3 mb-4">
          <h3 className="text-[14px] font-bold uppercase tracking-wider text-navy">
            Current Operational Observations
          </h3>
          <p className="text-[12px] text-navy-muted">
            Observed department conditions supporting the waiting-time estimate (see Explanation panel below for statistical associations)
          </p>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-5 text-[13px]">
          <div className="rounded border border-border bg-bg p-3">
            <span className="text-[11px] text-navy-soft font-medium block">Patients Waiting</span>
            <span className="font-mono font-bold text-navy text-base">{currentOperationalState.patients_waiting ?? "--"} pts</span>
            <span className="text-[11px] text-navy-muted block font-medium">Observed queue depth</span>
          </div>

          <div className="rounded border border-border bg-bg p-3">
            <span className="text-[11px] text-navy-soft font-medium block">Arrival Velocity</span>
            <span className="font-mono font-bold text-navy text-base">{currentOperationalState.arrival_rate ?? "--"} pts/hr</span>
            <span className="text-[11px] text-navy-muted block font-medium">Observed hourly inflow</span>
          </div>

          <div className="rounded border border-border bg-bg p-3">
            <span className="text-[11px] text-navy-soft font-medium block">Available Beds</span>
            <span className="font-mono font-bold text-navy text-base">{currentOperationalState.available_beds ?? "--"} beds</span>
            <span className="text-[11px] text-navy-muted block font-medium">Reported capacity</span>
          </div>

          <div className="rounded border border-border bg-bg p-3">
            <span className="text-[11px] text-navy-soft font-medium block">Active Physicians</span>
            <span className="font-mono font-bold text-navy text-base">{currentOperationalState.available_doctors ?? "--"} doctors</span>
            <span className="text-[11px] text-navy-muted block font-medium">Reported staffing</span>
          </div>

          <div className="rounded border border-border bg-bg p-3">
            <span className="text-[11px] text-navy-soft font-medium block">Bed Occupancy</span>
            <span className="font-mono font-bold text-navy text-base">{currentOperationalState.occupancy_percent ?? "--"}%</span>
            <span className="text-[11px] text-navy-muted block font-medium">Observed utilization</span>
          </div>
        </div>
      </div>

      {/* 4. OPERATIONAL EXPLANATION */}
      <PredictionExplanation
        moduleKey="waiting_time"
        predictionPayload={data}
        operationalState={currentOperationalState}
        dataQualityAssessment={moduleDataQuality}
        isDemoMode={isDemoMode}
        title="Waiting Time Explanation"
      />

      {/* 5. MODEL INFORMATION */}
      <div className="rounded-md border border-border bg-surface p-5 shadow-soft">
        <div className="border-b border-border pb-3 mb-3 flex items-center justify-between">
          <div>
            <h3 className="text-[14px] font-bold uppercase tracking-wider text-navy">
              Model & Telemetry Information
            </h3>
            <p className="text-[12px] text-navy-muted">Technical model specifications and latency metrics</p>
          </div>
          <ModelBadge
            model={waitingStatus.model}
            version={isRealMode ? data?.model_version : "demo-1.0.0"}
            generatedAt={isRealMode ? data?.generated_at : null}
            validationStatus={isRealMode ? data?.validation_status : null}
          />
        </div>

        <div className="grid grid-cols-2 gap-4 sm:grid-cols-4 text-[12.5px]">
          <div>
            <span className="text-[11px] font-semibold text-navy-soft block">Model Architecture</span>
            <span className="font-medium text-navy">{waitingStatus.model}</span>
          </div>

          <div>
            <span className="text-[11px] font-semibold text-navy-soft block">Data Provider</span>
            <span className="font-medium text-teal block">FastAPI Throughput Engine</span>
          </div>

          <div>
            <span className="text-[11px] font-semibold text-navy-soft block">Inference Latency</span>
            <span className="font-mono font-medium text-navy">
              {data?.latency_ms != null ? `${data.latency_ms} ms` : isDemoMode ? "Demo simulated" : "Not reported"}
            </span>
          </div>

          <div>
            <span className="text-[11px] font-semibold text-navy-soft block">Explainability Engine</span>
            <span className="font-mono text-[11.5px] text-navy-muted">TreeSHAP Feature Attribution</span>
          </div>
        </div>
      </div>
    </div>
  );
}
