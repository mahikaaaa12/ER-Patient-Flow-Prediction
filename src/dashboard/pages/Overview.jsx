import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  Bot,
  CheckCircle2,
  ChevronDown,
  Clock,
  HelpCircle,
  Info,
  Layers,
  Percent,
  RefreshCw,
  ShieldAlert,
  Sliders,
  Sparkles,
  TrendingUp,
  Users,
  X,
} from "lucide-react";
import TrendChart from "../components/TrendChart";
import StatusBadge from "../components/StatusBadge";
import PatientFlowJourney from "../components/PatientFlowJourney";
import EROperationsControlPanel from "../components/EROperationsControlPanel";
import OperationalStatusBanner from "../components/OperationalStatusBanner";
import PredictionMetadata from "../components/PredictionMetadata";
import ModelStatusCard from "../components/ModelStatusCard";
import ModelInfoPanel from "../components/ModelInfoPanel";
import DataQualitySummary from "../components/DataQualitySummary";
import { OperatingModePill } from "../components/OperatingModeIndicator";
import { LoadingState, UnavailableState } from "../components/OperationalStates";
import { assessOverviewDataQuality } from "../utils/dataQuality";
import { hasFiniteNumber, isEngineFallbackOrFailed } from "../utils/uiStates";
import { resolvePredictionServicesSummary } from "../utils/serviceHealth";
import { extractVerifiedAttributions } from "../utils/predictionExplanations";
import { useMode } from "../../context/ModeContext";
import { useModelMetadata } from "../../context/ModelMetadataContext";
import { useERContext } from "../../context/ERContext";
import { ARRIVAL_FORECAST_SERIES as MOCK_SERIES } from "../mockData";

function getOperationalAlerts(data, operationalState, currentTime) {
  const alerts = [];
  const timeStr = (minsAgo) => {
    const d = new Date(currentTime.getTime() - minsAgo * 60000);
    return d.toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit" });
  };

  const isSurge = data?.surge_detection?.is_surge;
  const crowding = data?.crowding_risk?.crowding_level;
  const occupancy = operationalState?.occupancy_percent ?? 78;
  const waiting = operationalState?.patients_waiting ?? 24;
  const beds = operationalState?.available_beds ?? 8;
  const arrRate = data?.surge_detection?.current_arrival_rate || operationalState?.arrival_rate || 28;

  if (waiting >= 20) {
    alerts.push({
      time: timeStr(6),
      event: `Waiting queue above expected level (${waiting} patients pending)`,
      severity: "Moderate",
      tone: "amber",
    });
  }

  if (beds <= 5) {
    alerts.push({
      time: timeStr(10),
      event: `Bed availability decreased (${beds} beds remaining)`,
      severity: "High",
      tone: "red",
    });
  }

  if (isSurge || arrRate > 30) {
    alerts.push({
      time: timeStr(17),
      event: `Arrival rate above baseline (${arrRate} pts/hr)`,
      severity: isSurge ? "Critical" : "Moderate",
      tone: isSurge ? "red" : "amber",
    });
  }

  if (crowding === "HIGH" || crowding === "CRITICAL" || occupancy > 85) {
    alerts.push({
      time: timeStr(24),
      event: `Department occupancy elevated (${occupancy}% capacity)`,
      severity: crowding === "CRITICAL" || occupancy > 90 ? "Critical" : "High",
      tone: crowding === "CRITICAL" || occupancy > 90 ? "red" : "amber",
    });
  }

  if (alerts.length === 0) {
    alerts.push({
      time: timeStr(2),
      event: "All operational parameters within normal baseline limits",
      severity: "Normal",
      tone: "green",
    });
  }

  return alerts;
}

export default function Overview() {
  const { mode, isRealMode, isDemoMode } = useMode();
  const {
    health,
    loading: healthLoading,
    error: healthError,
    manifestVerified,
    chatbotHealth,
    chatbotError,
    getModelInfo,
  } = useModelMetadata();
  const {
    predictions: data,
    predictionMeta,
    loading,
    error,
    lastUpdated,
    lastRefreshedAt,
    isCachedResponse,
    cachedDisplayedAt,
    modelStatus,
    hasRunPredictions,
    isStaleOnError,
    updatePredictions,
    retryPredictions,
    operationalState,
  } = useERContext();
  const [activeModal, setActiveModal] = useState(null); // 'waiting_time' | 'crowding_risk' | null
  const [currentTime, setCurrentTime] = useState(new Date());

  useEffect(() => {
    const timer = setInterval(() => setCurrentTime(new Date()), 1000);
    return () => clearInterval(timer);
  }, []);

  const formattedRefreshTime = lastRefreshedAt
    ? new Date(lastRefreshedAt).toLocaleTimeString(undefined, {
    hour: "2-digit",
    minute: "2-digit",
      })
    : null;

  const isForecastAvailable = !isRealMode || (data?.forecast?.is_available !== false && Array.isArray(data?.forecast?.series) && data.forecast.series.length > 0);
  const forecastSeries = isRealMode ? (isForecastAvailable ? data.forecast.series : null) : MOCK_SERIES;
  const forecastUnavailableReason = isRealMode && data?.forecast?.is_available === false
    ? (data.forecast.error || "Insufficient hospital arrival history: 168 consecutive hourly observations required.")
    : "Patient arrival forecast series unavailable";
  const operationalAlerts = getOperationalAlerts(data, operationalState, currentTime);

  // Status indicators must come from authoritative mode + backend evaluation metadata, not mere lack of error
  const primaryWaitingModelInfo = getModelInfo("waiting_time_model", {
    predictionPayload: data?.waiting_time || null,
    predictionMeta,
  });
  const overviewDataQuality = assessOverviewDataQuality({
    operationalState,
    predictions: data,
    error,
    isDemoMode,
  });

  const serviceSummary = resolvePredictionServicesSummary({
    isRealMode,
    health,
    healthLoading,
    healthError,
    manifestVerified,
    modelStatus,
    overviewPayload: data,
    predictionsError: error,
    chatbotHealth,
    chatbotError,
  });

  return (
    <div className="flex flex-col gap-6">
      {/* Real Mode Operational Status Banner */}
      {isRealMode && (
        <OperationalStatusBanner
          loading={loading}
          error={error}
          lastUpdated={lastUpdated}
          modelStatus={modelStatus}
          hasRunPredictions={hasRunPredictions}
          isStaleOnError={isStaleOnError}
          onRetry={retryPredictions}
        />
      )}

      {/* 1. PAGE HEADER */}
      <div className="flex flex-col gap-3 border-b border-border/80 pb-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-navy sm:text-3xl">
            Emergency Department
          </h1>
          <p className="mt-1 text-[13px] text-navy-muted">
            Live snapshot of emergency department demand and operational risk.
          </p>
          <div className="mt-2">
            <OperatingModePill
              mode={mode}
              responseMode={data?.mode || predictionMeta?.mode || null}
              showPathway={false}
            />
          </div>
        </div>
        <Link
          to="/dashboard/ai-assistant"
          className="inline-flex min-h-10 items-center justify-center gap-1.5 self-start rounded-md bg-blue px-3.5 text-[12px] font-semibold text-white transition-colors hover:bg-blue-dark sm:self-auto"
        >
          <Bot className="h-3.5 w-3.5" /> Ask ERFlow
        </Link>
      </div>

      <PredictionMetadata
        source={
          data
            ? data?.forecast?.model_name && data?.waiting_time?.model_name
              ? `${data.forecast.model_name} + ${data.waiting_time.model_name}`
              : data?.waiting_time?.model_name || data?.forecast?.model_name || null
            : null
        }
        version={isRealMode ? data?.model_versions?.waiting_time || data?.waiting_time?.model_version : "demo-1.0.0"}
        validationStatus={isRealMode ? data?.validation_statuses?.waiting_time : null}
        mode={mode}
        responseMode={data?.mode || predictionMeta?.mode || null}
        generatedAt={data?.generated_at ?? (isRealMode ? null : predictionMeta?.generated_at)}
        observationTimestamp={data?.observation_timestamp || data?.forecast?.observation_timestamp || null}
        forecastTargetTimestamp={data?.forecast_target_timestamp || data?.forecast?.forecast_target_timestamp || null}
        lastRefreshedAt={lastRefreshedAt}
        isCached={isCachedResponse}
        cachedDisplayedAt={cachedDisplayedAt}
        freshnessThresholds={data?.freshness_thresholds}
        dataSourceLabel={data?.forecast?.forecast_source || null}
      />

      <ModelInfoPanel
        modelKey="waiting_time_model"
        predictionPayload={data?.waiting_time || null}
        predictionMeta={predictionMeta}
      />

      <DataQualitySummary summary={overviewDataQuality} />

      {/* 2. CURRENT OPERATIONS */}
      <section>
        <div className="mb-3 flex items-center justify-between gap-3">
          <h2 className="dashboard-section-title">Current operations</h2>
          <span className="rounded-full bg-bg px-2.5 py-1 text-[11px] font-medium text-navy-soft">
            {isDemoMode ? "Demo inputs" : "Current inputs"}
          </span>
        </div>

        <div className="grid grid-cols-2 overflow-hidden rounded-xl border border-border bg-surface sm:grid-cols-4">
          <div className="border-b border-r border-border p-3.5 sm:border-b-0 sm:p-4">
            <p className="text-[11px] font-medium text-navy-soft">Occupancy</p>
            <p className="mt-1 font-mono text-2xl font-semibold tracking-tight text-navy">{operationalState.occupancy_percent}<span className="ml-0.5 text-sm font-medium text-navy-soft">%</span></p>
          </div>
          <div className="border-b border-border p-3.5 sm:border-b-0 sm:border-r sm:p-4">
            <p className="text-[11px] font-medium text-navy-soft">Waiting queue</p>
            <p className="mt-1 font-mono text-2xl font-semibold tracking-tight text-navy">{operationalState.patients_waiting}<span className="ml-1 text-xs font-medium text-navy-soft">patients</span></p>
          </div>
          <div className="border-r border-border p-3.5 sm:p-4">
            <p className="text-[11px] font-medium text-navy-soft">Arrivals</p>
            <p className="mt-1 font-mono text-2xl font-semibold tracking-tight text-navy">{operationalState.arrival_rate}<span className="ml-1 text-xs font-medium text-navy-soft">/ hour</span></p>
          </div>
          <div className="p-3.5 sm:p-4">
            <p className="text-[11px] font-medium text-navy-soft">Available beds · staff</p>
            <p className="mt-1 font-mono text-lg font-semibold tracking-tight text-navy">
              {operationalState.available_beds}<span className="ml-1 text-xs font-medium text-navy-soft">beds</span>
            </p>
            <p className="text-[10.5px] text-navy-soft">{operationalState.available_doctors} MD · {operationalState.available_nurses} RN</p>
          </div>
        </div>
      </section>

      {/* ER OPERATIONS CONTROL PANEL (INPUTS) */}
      <details className="min-w-0">
        <summary className="inline-flex min-h-10 cursor-pointer list-none items-center rounded-md border border-border bg-surface px-3.5 text-[12px] font-semibold text-navy transition-colors hover:bg-bg marker:hidden [&::-webkit-details-marker]:hidden">
          <Sliders className="mr-2 h-3.5 w-3.5 text-blue" aria-hidden="true" />
          Adjust operational inputs
          <ChevronDown className="ml-2 h-3.5 w-3.5 text-navy-soft" aria-hidden="true" />
        </summary>
        <div className="mt-3">
          <EROperationsControlPanel />
        </div>
      </details>

      {/* 3. PATIENT ARRIVAL FORECAST (MAIN VISUAL ELEMENT) */}
      <div className="dashboard-surface min-w-0 p-4 sm:p-5">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between border-b border-border pb-3 mb-4">
          <div>
            <h2 className="text-[15px] font-bold text-navy">
              Patient Arrival Forecast
            </h2>
            <p className="text-[12.5px] text-navy-soft">
              Historical arrivals and Statistical Direct Ridge forecast across the selected horizon.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-3 text-[11.5px] font-mono text-navy-soft">
            <span className="flex items-center gap-1.5">
              <span className="h-2 w-4 bg-navy rounded-xs inline-block" /> Actual History
            </span>
              <span className="flex items-center gap-1.5">
              <span className="h-2 w-4 bg-blue border-b border-dashed border-blue inline-block" /> Ridge Forecast
            </span>
            {isForecastAvailable && data?.forecast?.predicted_peak_rate && (
              <span className="rounded-md border border-blue/30 bg-blue-tint px-2 py-0.5 font-bold text-blue-dark">
                Predicted Peak: {data.forecast.predicted_peak_rate} pts/hr @ {data.forecast.predicted_peak_time || "7:00 PM"}
              </span>
            )}
          </div>
        </div>

        <div className="mt-2">
          {isRealMode && loading && !data ? (
            <LoadingState
              message="Fetching the latest patient arrival forecast..."
              showSkeleton
              skeletonVariant="chart"
            />
          ) : forecastSeries ? (
            <TrendChart data={forecastSeries} height={280} tickEvery={3} />
          ) : (
            <UnavailableState
              title="Forecasting service is currently unavailable"
              message="Forecasting service is currently unavailable. No new forecast could be generated."
              detail={forecastUnavailableReason}
              onRetry={isRealMode ? retryPredictions : null}
            />
          )}
        </div>
      </div>

      {/* LOWER GRID: RISK SUMMARY, ALERTS, AND PREDICTION SERVICE STATUS */}
      <div className="grid grid-cols-1 gap-5 md:grid-cols-2 xl:grid-cols-3">
        {/* 4. OPERATIONAL RISK SUMMARY */}
        <div className="rounded-lg border border-border bg-surface p-4 sm:p-5 shadow-soft flex flex-col justify-between">
          <div>
            <div className="border-b border-border pb-3 mb-3.5">
              <h3 className="text-[13px] font-bold uppercase tracking-wider text-navy">
                Operational Risk Summary
              </h3>
              <p className="text-[11.5px] text-navy-soft">
                Live evaluated strain indicators
              </p>
            </div>

            <div className="flex flex-col gap-3">
              {/* WAIT TIME */}
              {(() => {
                const wtAvail = hasFiniteNumber(data?.waiting_time?.waiting_time_minutes) && !isEngineFallbackOrFailed({ overviewPayload: data, engineKey: "waiting_time", modelPayload: data?.waiting_time }).blocked;
                return (
                  <div
                    onClick={() => wtAvail && setActiveModal("waiting_time")}
                    className={`rounded-md border border-border bg-bg p-3.5 transition-colors ${wtAvail ? "cursor-pointer hover:border-blue/40" : ""}`}
                  >
                    <div className="flex items-center justify-between">
                      <span className="text-[11.5px] font-bold uppercase tracking-wider text-navy-soft">Wait Time</span>
                      <StatusBadge
                        label={wtAvail ? (data.waiting_time.trend || "Stable") : "Unavailable"}
                        tone={!wtAvail ? "amber" : data.waiting_time.waiting_time_minutes > 40 ? "amber" : "green"}
                      />
                    </div>
                    <div className="mt-1.5 flex items-baseline justify-between gap-2">
                      <span className="font-mono text-2xl font-bold text-navy">
                        {wtAvail ? `${Math.round(data.waiting_time.waiting_time_minutes)} min` : "--"}
                      </span>
                      <span className="text-[12px] font-semibold text-navy-muted">
                        {wtAvail
                          ? hasFiniteNumber(data?.waiting_time?.predicted_1h)
                            ? `1h proj: ${Math.round(data.waiting_time.predicted_1h)} min`
                            : "Verified prediction"
                          : isRealMode && loading
                          ? "Loading..."
                          : "Prediction unavailable"}
                      </span>
                    </div>
                  </div>
                );
              })()}

              {/* CROWDING */}
              {(() => {
                const crAvail = Boolean(data?.crowding_risk?.crowding_level) && !isEngineFallbackOrFailed({ overviewPayload: data, engineKey: "crowding_risk", modelPayload: data?.crowding_risk }).blocked;
                const crLevel = data?.crowding_risk?.crowding_level;
                return (
                  <div
                    onClick={() => crAvail && setActiveModal("crowding_risk")}
                    className={`rounded-md border border-border bg-bg p-3.5 transition-colors ${crAvail ? "cursor-pointer hover:border-blue/40" : ""}`}
                  >
                    <div className="flex items-center justify-between">
                      <span className="text-[11.5px] font-bold uppercase tracking-wider text-navy-soft">Crowding</span>
                      <StatusBadge
                        label={crAvail ? crLevel : "Unavailable"}
                        tone={
                          !crAvail
                            ? "amber"
                            : crLevel === "CRITICAL"
                            ? "red"
                            : crLevel === "HIGH"
                            ? "amber"
                            : "green"
                        }
                      />
                    </div>
                    <div className="mt-1.5 flex items-baseline justify-between gap-2">
                      <span className="font-mono text-2xl font-bold text-navy">
                        {crAvail ? crLevel : "--"}
                      </span>
                      <span className="font-mono text-[13px] font-bold text-navy-soft">
                        {crAvail && hasFiniteNumber(data?.crowding_risk?.crowding_score)
                          ? `${data.crowding_risk.crowding_score} / 100`
                          : "Score unavailable"}
                      </span>
                    </div>
                  </div>
                );
              })()}

              {/* SURGE */}
              {(() => {
                const sgAvail = Boolean(data?.surge_detection) && !isEngineFallbackOrFailed({ overviewPayload: data, engineKey: "surge_detection", modelPayload: data?.surge_detection }).blocked;
                return (
                  <div className="rounded-md border border-border bg-bg p-3.5">
                    <div className="flex items-center justify-between">
                      <span className="text-[11.5px] font-bold uppercase tracking-wider text-navy-soft">Surge</span>
                      <StatusBadge
                        label={!sgAvail ? "Unavailable" : data.surge_detection.is_surge ? "ANOMALY" : "NORMAL"}
                        tone={!sgAvail ? "amber" : data.surge_detection.is_surge ? "red" : "green"}
                      />
                    </div>
                    <div className="mt-1.5 flex items-baseline justify-between gap-2">
                      <span className="font-mono text-2xl font-bold text-navy">
                        {!sgAvail ? "--" : data.surge_detection.is_surge ? "SURGE" : "NORMAL"}
                      </span>
                      <span className="text-[12px] font-semibold text-navy-muted">
                        {!sgAvail
                          ? "Detection unavailable"
                          : data.surge_detection.is_surge
                          ? "Anomalous surge detected"
                          : "No anomaly detected"}
                      </span>
                    </div>
                  </div>
                );
              })()}
            </div>
          </div>
        </div>

        {/* 5. OPERATIONAL ALERTS */}
        <div className="rounded-lg border border-border bg-surface p-4 sm:p-5 shadow-soft flex flex-col justify-between">
          <div>
            <div className="border-b border-border pb-3 mb-3.5 flex items-center justify-between">
              <div>
                <h3 className="text-[13px] font-bold uppercase tracking-wider text-navy">
                  Operational Alerts
                </h3>
                <p className="text-[11.5px] text-navy-soft">
                  Real-time threshold events
                </p>
              </div>
              <span className="rounded bg-bg border border-border px-2 py-0.5 text-[11px] font-mono text-navy-soft">
                Live Stream
              </span>
            </div>

            <div className="flex flex-col divide-y divide-border">
              {operationalAlerts.map((alert, idx) => (
                <div key={idx} className="py-2.5 first:pt-0 last:pb-0 flex items-start justify-between gap-3">
                  <div>
                    <span className="font-mono text-[11px] font-semibold text-navy-muted block">
                      {alert.time}
                    </span>
                    <p className="text-[12.5px] font-semibold text-navy mt-0.5 leading-snug">
                      {alert.event}
                    </p>
                  </div>
                  <StatusBadge label={alert.severity} tone={alert.tone} />
                </div>
              ))}
            </div>
          </div>
        </div>

        {/* 6. PREDICTION SERVICE STATUS */}
        <div className="rounded-lg border border-border bg-surface p-4 sm:p-5 shadow-soft flex flex-col justify-between">
          <div>
            <div className="border-b border-border pb-3 mb-3.5 flex items-center justify-between">
              <div>
                <h3 className="text-[13px] font-bold uppercase tracking-wider text-navy">
                  Prediction Services
                </h3>
                <p className="text-[11.5px] text-navy-soft">
                  Engine Status Monitor
                </p>
              </div>
              <span
                className={`text-[11px] font-mono font-semibold ${
                  serviceSummary.overall.tone === "teal"
                    ? "text-teal"
                    : serviceSummary.overall.tone === "amber"
                    ? "text-amber-dark"
                    : serviceSummary.overall.tone === "red"
                    ? "text-red"
                    : serviceSummary.overall.tone === "blue"
                    ? "text-blue"
                    : "text-navy-soft"
                }`}
              >
                {serviceSummary.overall.label}
              </span>
            </div>

            <div className="flex flex-col divide-y divide-border text-[12.5px]">
              {serviceSummary.engines.map((eng) => {
                const textCls =
                  eng.tone === "teal"
                    ? "text-teal"
                    : eng.tone === "amber"
                    ? "text-amber-dark"
                    : eng.tone === "red"
                    ? "text-red"
                    : eng.tone === "blue"
                    ? "text-blue"
                    : "text-navy-muted";
                const dotCls =
                  eng.tone === "teal"
                    ? "bg-teal"
                    : eng.tone === "amber"
                    ? "bg-amber"
                    : eng.tone === "red"
                    ? "bg-red"
                    : eng.tone === "blue"
                    ? "bg-blue animate-pulse"
                    : "bg-border-strong";
                return (
                  <div key={eng.key} className="flex items-center justify-between py-2.5">
                    <span className="font-medium text-navy">{eng.name}</span>
                    <span className={`inline-flex items-center gap-1.5 font-semibold ${textCls}`}>
                      <span className={`h-2 w-2 rounded-full ${dotCls}`} />
                      {eng.statusLabel}
                    </span>
                  </div>
                );
              })}
              <div className="flex items-center justify-between py-2 text-[11.5px] text-navy-soft">
                <span>Action Queue DB</span>
                <span className="font-semibold text-navy">{serviceSummary.database.label}</span>
              </div>
              <div className="flex items-center justify-between py-2 text-[11.5px] text-navy-soft">
                <span>Chatbot Assistant</span>
                <span className="font-semibold text-navy">{serviceSummary.chatbot.label}</span>
              </div>
            </div>
          </div>

          {formattedRefreshTime && (
            <div className="mt-3 border-t border-border pt-3 text-right font-mono text-[11px] text-navy-muted">
              Overview checked: {formattedRefreshTime}
            </div>
          )}
        </div>
      </div>

      {/* MODEL HEALTH & VERSION REGISTRY */}
      <details>
        <summary className="cursor-pointer text-[12px] font-semibold text-navy-muted hover:text-navy">
          Model health and version registry <ChevronDown className="ml-1 inline h-3.5 w-3.5" aria-hidden="true" />
        </summary>
        <div className="mt-3"><ModelStatusCard /></div>
      </details>

      {/* PATIENT FLOW PIPELINE */}
      <details>
        <summary className="cursor-pointer text-[12px] font-semibold text-navy-muted hover:text-navy">
          Patient flow stages <ChevronDown className="ml-1 inline h-3.5 w-3.5" aria-hidden="true" />
        </summary>
        <div className="mt-3"><PatientFlowJourney data={data} /></div>
      </details>

      {/* EXPLAINABILITY MODAL (TreeSHAP Feature Attributions) */}
      {activeModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-navy/60 p-4 backdrop-blur-xs">
          <div className="w-full max-w-md rounded-lg border border-border bg-surface p-5 shadow-lift">
            <div className="flex items-center justify-between border-b border-border pb-3 mb-3.5">
              <div className="flex items-center gap-2">
                <HelpCircle className="h-4.5 w-4.5 text-blue" />
                <h3 className="text-[15px] font-semibold text-navy">
                  {activeModal === "waiting_time" ? "Waiting-Time Model Attribution" : "Crowding Risk Model Attribution"}
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setActiveModal(null)}
                className="rounded-md p-1 text-navy-soft hover:bg-bg hover:text-navy"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <p className="text-[12px] text-navy-soft mb-3">
              Associated operational factors linked to this model estimate (statistical correlation observed in training patterns, not proven clinical causation):
            </p>

            {(() => {
              const modalPayload = activeModal === "waiting_time" ? data?.waiting_time : data?.crowding_risk;
              const attr = extractVerifiedAttributions(modalPayload);
              if (!attr.available) {
                return (
                  <div className="rounded-md border border-border bg-bg px-3 py-2.5 text-[12px] text-navy-muted">
                    Detailed feature attribution metadata is unavailable for this prediction. No factor importances were fabricated.
                  </div>
                );
              }
              return (
                <div className="flex flex-col gap-2">
                  {attr.items.map((feat, idx) => (
                    <div key={idx} className="rounded-md border border-border bg-bg px-3 py-2 text-[12.5px]">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-navy">{feat.feature}</span>
                        <span className={`font-mono font-bold ${feat.associationDirection === "associated_higher" ? "text-amber-dark" : "text-teal"}`}>
                          {feat.associationDirection === "associated_higher" ? "Higher strain association" : "Lower strain association"}
                        </span>
                      </div>
                      <p className="mt-0.5 text-[11px] text-navy-soft">{feat.associationText}</p>
                    </div>
                  ))}
                </div>
              );
            })()}

            <div className="mt-4 flex justify-end">
              <button
                type="button"
                onClick={() => setActiveModal(null)}
                className="rounded-md bg-navy px-3.5 py-1.5 text-[12.5px] font-semibold text-white hover:bg-navy-muted"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
