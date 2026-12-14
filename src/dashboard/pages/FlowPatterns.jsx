import { useState } from "react";
import { Activity, AlertTriangle, PieChart, RefreshCw, ScatterChart } from "lucide-react";
import PageHeader from "../components/PageHeader";
import ChartCard from "../components/ChartCard";
import StatusBadge from "../components/StatusBadge";
import ModelBadge from "../components/ModelBadge";
import ClusterScatter from "../components/ClusterScatter";
import BarList from "../components/BarList";
import CentralContextBanner from "../components/CentralContextBanner";
import OperationalStatusBanner from "../components/OperationalStatusBanner";
import PredictionMetadata from "../components/PredictionMetadata";
import ModelInfoPanel from "../components/ModelInfoPanel";
import DataQualityWarning from "../components/DataQualityWarning";
import PredictionExplanation from "../components/PredictionExplanation";
import Tooltip from "../components/Tooltip";
import { EmptyState, ErrorState, LoadingState, UnavailableState } from "../components/OperationalStates";
import { assessModuleDataQuality } from "../utils/dataQuality";
import { isEngineFallbackOrFailed } from "../utils/uiStates";
import { useMode } from "../../context/ModeContext";
import { OperatingModePill } from "../components/OperatingModeIndicator";
import { useModelMetadata } from "../../context/ModelMetadataContext";
import { useERContext } from "../../context/ERContext";
import {
  CURRENT_PATTERN as MOCK_CURRENT,
  FLOW_PATTERN_CARDS as MOCK_CARDS,
  FLOW_PATTERN_DISTRIBUTION as MOCK_DIST,
  FLOW_CLUSTERS as MOCK_CLUSTERS,
  FLOW_CLUSTER_POINTS as MOCK_POINTS,
  FLOW_CURRENT_POINT as MOCK_POINT,
  FLOW_ANALYSIS_MODEL as MOCK_MODEL,
} from "../mockData";

function formatFiniteMetric(val, digits = 2) {
  if (val === null || val === undefined || val === "") return null;
  const num = typeof val === "number" ? val : parseFloat(val);
  return Number.isFinite(num) ? num.toFixed(digits) : null;
}

function classifyProximity(distance, margin) {
  if (distance === null || distance === undefined) return "Pending Evaluation";
  if (margin !== null && margin !== undefined && margin < 0.15) {
    return "Boundary / Equidistant Match";
  }
  if (distance <= 1.0) return "Close Centroid Match";
  if (distance <= 2.5) return "Moderate Centroid Distance";
  return "Distant Operational State";
}

function getHumanDescription(patternName, fallbackDesc) {
  const name = (patternName || "").toLowerCase();
  if (name.includes("low")) {
    return "Current ER demand is relatively low with steady discharge rates.";
  }
  if (name.includes("medium")) {
    return "Current ER demand is at a moderate operational level.";
  }
  if (name.includes("high") || name.includes("peak")) {
    return "Current ER demand is elevated, consistent with peak evening inflow hours.";
  }
  return fallbackDesc || "Current ER demand is at a normal operational baseline.";
}

export default function FlowPatterns() {
  const { mode, isRealMode, isDemoMode } = useMode();
  const { getModelInfo } = useModelMetadata();
  const {
    predictions,
    predictionMeta,
    operationalState,
    loading,
    error,
    lastUpdated,
    lastRefreshedAt,
    isCachedResponse,
    cachedDisplayedAt,
    modelStatus,
    hasRunPredictions,
    isStaleOnError,
    retryPredictions,
  } = useERContext();

  const data = isRealMode ? predictions?.flow_pattern || null : predictions?.flow_pattern || null;
  const moduleModelInfo = getModelInfo("flow_pattern_model", { predictionPayload: data, predictionMeta });
  const moduleDataQuality = assessModuleDataQuality({
    moduleKey: "flow_pattern",
    operationalState,
    predictionPayload: data,
    overviewPayload: predictions,
    error,
    isDemoMode,
  });
  const rawDist = isRealMode ? data?.centroid_distance : MOCK_CURRENT?.centroidDistance;
  const rawSim = isRealMode ? data?.similarity_score : MOCK_CURRENT?.similarityScore;
  const rawMargin = isRealMode ? data?.distance_margin : MOCK_CURRENT?.distanceMargin;

  const formattedDist = formatFiniteMetric(rawDist, 2);
  const formattedSim = formatFiniteMetric(rawSim, 2);
  const formattedMargin = formatFiniteMetric(rawMargin, 2);
  const proximityLabel = isRealMode
    ? data
      ? classifyProximity(rawDist, rawMargin)
      : "Predictions Pending"
    : classifyProximity(rawDist, rawMargin);

  const flowFallback = isEngineFallbackOrFailed({ overviewPayload: predictions, engineKey: "flow_pattern", modelPayload: data });
  const currentPattern = (isRealMode
    ? data && !flowFallback.blocked
      ? {
          name: data.pattern_name,
          similarity: formattedSim || "--",
          centroidDistance: formattedDist || "--",
          margin: formattedMargin || "--",
          clusterId: data.cluster_id !== undefined && data.cluster_id !== null ? data.cluster_id : 1,
          description: getHumanDescription(data.pattern_name, data.description),
          isAvailable: Boolean(data.pattern_name),
        }
      : {
          name: "--",
          similarity: "--",
          centroidDistance: "--",
          margin: "--",
          clusterId: "--",
          description: "Flow pattern grouping is unavailable.",
          isAvailable: false,
        }
    : {
        ...MOCK_CURRENT,
        similarity: formattedSim || "0.70",
        centroidDistance: formattedDist || "0.42",
        margin: formattedMargin || "0.68",
        clusterId: 1,
        description: getHumanDescription(MOCK_CURRENT?.name, MOCK_CURRENT?.description),
        isAvailable: true,
      });

  const currentPoint = isRealMode
    ? data?.current_point
      ? {
          x: Math.max(5, Math.min(95, Math.round(((data.current_point.x + 3.5) / 9.5) * 100))),
          y: Math.max(5, Math.min(95, Math.round(((data.current_point.y + 1.5) / 3.0) * 100))),
          clusterId: data.cluster_id,
        }
      : null
    : MOCK_POINT;

  const modelName = isRealMode
    ? data?.model_name || null
    : data?.model_name || MOCK_MODEL;

  return (
    <div className="flex flex-col gap-6">
      {/* 1. PAGE HEADER */}
      <PageHeader
        section="PATIENT FLOW"
        title="Flow Pattern Discovery"
        subtitle="Recurring emergency department demand regimes identified from historical operational data."
      />

      <div className="-mt-3 flex justify-end"><OperatingModePill mode={mode} responseMode={data?.mode || predictionMeta?.mode || null} showPathway={false} /></div>
      <CentralContextBanner moduleName="Patient Flow Patterns" />

      {/* Mode / Error Banners */}
      {isRealMode && (
        <OperationalStatusBanner
          loading={loading}
          error={error}
          lastUpdated={lastUpdated}
          modelStatus={modelStatus}
          hasRunPredictions={hasRunPredictions}
          isStaleOnError={isStaleOnError}
          moduleName="Flow Patterns"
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
        modelKey="flow_pattern_model"
        predictionPayload={data}
        predictionMeta={predictionMeta}
      />

      <DataQualityWarning assessment={moduleDataQuality} />

      {isRealMode && loading && !data ? (
        <LoadingState
          message="Fetching the latest operational flow pattern classification..."
          showSkeleton
          skeletonVariant="chart"
        />
      ) : isRealMode && !currentPattern.isAvailable ? (
        error && !isStaleOnError ? (
          <ErrorState
            error={error}
            serviceLabel="Flow pattern service"
            lastUpdated={lastUpdated}
            onRetry={retryPredictions}
          />
        ) : flowFallback.blocked ? (
          <UnavailableState
            title="Flow pattern service is currently unavailable"
            message="Flow pattern clustering service is unavailable. No pattern assignment could be computed."
            detail={flowFallback.reason}
            onRetry={retryPredictions}
          />
        ) : (
          <EmptyState
            title="No flow pattern classification yet"
            message="Run live department predictions to evaluate historical demand pattern proximity."
            actionLabel="Run Predictions"
            onAction={retryPredictions}
          />
        )
      ) : null}

      {/* 2. PRIMARY RESULT & MAIN VISUALIZATION */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
        {/* PRIMARY RESULT PANEL */}
        <div className="rounded-md border border-border bg-surface p-5 shadow-soft flex flex-col justify-between">
          <div>
            <div className="flex items-center justify-between border-b border-border pb-3">
              <span className="text-[11px] font-bold uppercase tracking-wider text-navy-soft">
                PRIMARY PATTERN RESULT
              </span>
              <StatusBadge label={`Cluster #${currentPattern.clusterId}`} tone="blue" />
            </div>

            <div className="mt-4">
              <p className="text-[12px] font-medium text-navy-muted">Matched Operational Demand Pattern</p>
              <p className="mt-1 font-mono text-2xl font-bold text-navy">
                {currentPattern.name}
              </p>
              <p className="mt-2 text-[12.5px] text-navy-muted">
                <Tooltip term="similarity_index">
                  <span>Pattern Closeness Score:</span>
                </Tooltip>{" "}
                <strong className="font-mono text-navy">{currentPattern.similarity}</strong>
              </p>
              <p className="mt-1 text-[11.5px] text-navy-soft">
                Reflects how closely current department metrics resemble typical past shifts (descriptive match, not a risk probability).
              </p>
            </div>

            {/* Pattern Distribution Breakdown */}
            <div className="mt-5 border-t border-border pt-4">
              <span className="text-[11px] font-bold uppercase tracking-wider text-navy-soft block mb-2">
                Historical Regime Frequency
              </span>
              <BarList
                items={MOCK_DIST.map((p) => ({
                  label: p.label,
                  value: p.value,
                  max: 100,
                  tone: p.tone,
                  valueLabel: `${p.value}%`,
                }))}
              />
            </div>
          </div>

          <div className="mt-5 border-t border-border pt-3">
            <span className="text-[11px] font-bold uppercase tracking-wider text-navy-soft block mb-1">Feature Space</span>
            <span className="font-mono text-xs text-navy-muted">PCA Dim 1: Arrival | Dim 2: Strain</span>
          </div>
        </div>

        {/* MAIN VISUALIZATION */}
        <ChartCard
          title="Patient-Flow Clusters (2D PCA Space)"
          subtitle="Grouping of ER operational states by arrival volume and system strain"
          icon={ScatterChart}
          className="xl:col-span-2"
        >
          <ClusterScatter
            clusters={MOCK_CLUSTERS}
            points={MOCK_POINTS}
            currentPoint={currentPoint}
          />
        </ChartCard>
      </div>

      {/* 3. SUPPORTING FACTORS */}
      <div className="rounded-md border border-border bg-surface p-5 shadow-soft">
        <div className="border-b border-border pb-3 mb-4">
          <h3 className="text-[14px] font-bold uppercase tracking-wider text-navy">
            Supporting Operational Factors
          </h3>
          <p className="text-[12px] text-navy-muted">
            Current operational metrics evaluated against K-Means cluster centroids
          </p>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-5 text-[13px]">
          <div className="rounded border border-border bg-bg p-3">
            <span className="text-[11px] text-navy-soft font-medium block">Arrival Rate</span>
            <span className="font-mono font-bold text-navy text-base">{operationalState?.arrival_rate ?? "--"} pts/hr</span>
            <span className="text-[11px] text-navy-muted block font-semibold">Observed hourly inflow</span>
          </div>

          <div className="rounded border border-border bg-bg p-3">
            <span className="text-[11px] text-navy-soft font-medium block">Bed Occupancy</span>
            <span className="font-mono font-bold text-navy text-base">{operationalState?.occupancy_percent ?? "--"}%</span>
            <span className="text-[11px] text-navy-muted block font-semibold">Capacity strain measure</span>
          </div>

          <div className="rounded border border-border bg-bg p-3">
            <span className="text-[11px] text-navy-soft font-medium block">Patients Waiting</span>
            <span className="font-mono font-bold text-navy text-base">{operationalState?.patients_waiting ?? "--"} pts</span>
            <span className="text-[11px] text-navy-muted block font-semibold">Observed queue depth</span>
          </div>

          <div className="rounded border border-border bg-bg p-3">
            <span className="text-[11px] text-navy-soft font-medium block">Pattern Proximity</span>
            <span className="font-mono font-bold text-navy text-base">
              {currentPattern.centroidDistance !== "--" ? `${currentPattern.centroidDistance} SD` : "--"}
            </span>
            <span className="text-[11px] text-teal block font-semibold">{proximityLabel}</span>
          </div>

          <div className="rounded border border-border bg-bg p-3">
            <span className="text-[11px] text-navy-soft font-medium block">Pattern Distinction Margin</span>
            <span className="font-mono font-semibold text-navy text-base">
              {currentPattern.margin !== "--" ? `${currentPattern.margin} SD` : "--"}
            </span>
            <span className="text-[11px] text-navy-muted block font-semibold">Gap to alternate pattern</span>
          </div>
        </div>
      </div>

      {/* 4. OPERATIONAL EXPLANATION */}
      <PredictionExplanation
        moduleKey="flow_pattern"
        predictionPayload={data}
        operationalState={operationalState}
        dataQualityAssessment={moduleDataQuality}
        isDemoMode={isDemoMode}
        title="Flow Pattern Explanation"
      />

      {/* 5. MODEL INFORMATION */}
      <div className="rounded-md border border-border bg-surface p-5 shadow-soft">
        <div className="border-b border-border pb-3 mb-3 flex items-center justify-between">
          <div>
            <h3 className="text-[14px] font-bold uppercase tracking-wider text-navy">
              Model & Telemetry Information
            </h3>
            <p className="text-[12px] text-navy-muted">Technical clustering specifications and dimensionality reduction</p>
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
            <span className="text-[11px] font-semibold text-navy-soft block">Clustering Algorithm</span>
            <span className="font-medium text-navy">Unsupervised K-Means (k=3)</span>
          </div>

          <div>
            <span className="text-[11px] font-semibold text-navy-soft block">Dimensionality Reduction</span>
            <span className="font-medium text-teal block">Principal Component Analysis (PCA)</span>
          </div>

          <div>
            <span className="text-[11px] font-semibold text-navy-soft block">Assignment Metric</span>
            <span className="font-medium text-navy">Euclidean Distance &amp; 1/(1+d) Similarity</span>
          </div>

          <div>
            <span className="text-[11px] font-semibold text-navy-soft block">Calibration Status</span>
            <span className="font-mono text-[11.5px] text-navy-muted">Non-probabilistic geometric index</span>
          </div>
        </div>
      </div>
    </div>
  );
}
