import React, { createContext, useContext, useEffect, useState, useMemo, useRef } from "react";
import { erflowApi } from "../services/api";
import { validateHospitalOperationalInput } from "../services/apiError";
import { useAuth } from "./AuthContext";
import { useMode } from "./ModeContext";
import {
  buildPredictionEnvelope,
  clearPredictionCache,
  computeOperationalStateVersion,
  normalizeMode,
  purgeLegacyPredictionCache,
  readPredictionCache,
  writePredictionCache,
} from "./predictionCache";
import {
  canTriggerManualRetry,
  shouldPreserveStaleOnRefreshError,
} from "../dashboard/utils/uiStates";

const IDLE_MODEL_STATUS = {
  forecast: "idle",
  waiting_time: "idle",
  crowding_risk: "idle",
  flow_pattern: "idle",
  surge_detection: "idle",
};

function computeModelStatusFromResults(res, mode) {
  if (!res) return { ...IDLE_MODEL_STATUS };
  const statusMode = mode === "REAL" ? "success" : "demo";
  const fcErr = String(res.forecast?.error_code || "").toUpperCase();
  const isMissingHistory =
    res.forecast?.is_available === false &&
    ["MISSING_HISTORY", "INSUFFICIENT_HISTORY", "MISSING_TIMESTAMPS", "INSUFFICIENT_REAL_HISTORY"].includes(fcErr);
  const forecastValid = res.forecast && res.forecast.is_available !== false && !res.forecast.error;
  return {
    forecast: forecastValid
      ? (res.engine_status?.forecast || statusMode)
      : isMissingHistory
      ? "awaiting_history"
      : (res.engine_status?.forecast || "unavailable"),
    waiting_time: res.waiting_time && !res.waiting_time.error ? (res.engine_status?.waiting_time || statusMode) : "failed",
    crowding_risk: res.crowding_risk && !res.crowding_risk.error ? (res.engine_status?.crowding_risk || statusMode) : "failed",
    flow_pattern: res.flow_pattern && !res.flow_pattern.error ? (res.engine_status?.flow_pattern || statusMode) : "failed",
    surge_detection: res.surge_detection && !res.surge_detection.error ? (res.engine_status?.surge_detection || statusMode) : "failed",
  };
}

function formatUpdatedTime(isoTimestamp) {
  const parsed = isoTimestamp ? new Date(isoTimestamp) : new Date();
  const validDate = Number.isNaN(parsed.getTime()) ? new Date() : parsed;
  return validDate.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

const DEFAULT_OPERATIONAL_STATE = {
  occupancy_percent: 78,
  patients_waiting: 24,
  arrival_rate: 28,
  available_beds: 8,
  available_doctors: 5,
  available_nurses: 9,
  severity_level: 3.0,
  hour_of_day: 18,
  day_of_week: 4,
  month: 7,
};

const OPERATIONAL_INPUT_CONFIRMATION_KEY = "erflow_operational_state_confirmed";

const ERContext = createContext({
  operationalState: DEFAULT_OPERATIONAL_STATE,
  setOperationalState: () => {},
  predictions: null,
  predictionMeta: null,
  hasRunPredictions: false,
  initializationStatus: "pending",
  loading: false,
  moduleRefreshing: {},
  error: null,
  lastUpdated: null,
  isStaleOnError: false,
  consecutiveRetries: 0,
  modelStatus: { ...IDLE_MODEL_STATUS },
  updatePredictions: async () => {},
  refreshModulePrediction: async () => {},
  retryPredictions: async () => {},
  resetToBaseline: () => {},
});

export function ERProvider({ children }) {
  const { isAuthenticated, status: authStatus } = useAuth();
  const { mode, isRealMode } = useMode();
  const activeMode = normalizeMode(mode || (isRealMode ? "REAL" : "DEMO"));

  const [operationalState, setOperationalStateState] = useState(() => {
    try {
      const saved = localStorage.getItem("erflow_operational_state");
      return saved ? JSON.parse(saved) : DEFAULT_OPERATIONAL_STATE;
    } catch {
      return DEFAULT_OPERATIONAL_STATE;
    }
  });
  const [operationalStateConfirmed, setOperationalStateConfirmedState] = useState(() => {
    try {
      return sessionStorage.getItem(OPERATIONAL_INPUT_CONFIRMATION_KEY) === "operator-entered";
    } catch {
      return false;
    }
  });
  const operationalStateConfirmedRef = useRef(operationalStateConfirmed);
  operationalStateConfirmedRef.current = operationalStateConfirmed;

  const [activeEnvelope, setActiveEnvelope] = useState(() => {
    try {
      purgeLegacyPredictionCache(sessionStorage);
      if (activeMode === "REAL" && sessionStorage.getItem(OPERATIONAL_INPUT_CONFIRMATION_KEY) !== "operator-entered") {
        clearPredictionCache(sessionStorage, "REAL");
        return null;
      }
      return readPredictionCache(sessionStorage, activeMode, operationalState);
    } catch {
      return null;
    }
  });

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [isStaleOnError, setIsStaleOnError] = useState(false);
  const [consecutiveRetries, setConsecutiveRetries] = useState(0);
  const [lastUpdated, setLastUpdated] = useState(() => {
    return activeEnvelope ? formatUpdatedTime(activeEnvelope.model_generated_at || activeEnvelope.retrieved_at) : null;
  });
  const [lastRefreshedAt, setLastRefreshedAt] = useState(() => {
    return activeEnvelope ? activeEnvelope.retrieved_at || null : null;
  });
  const [isCachedResponse, setIsCachedResponse] = useState(() => Boolean(activeEnvelope));
  const [cachedDisplayedAt, setCachedDisplayedAt] = useState(() => (activeEnvelope ? new Date().toISOString() : null));

  const [modelStatus, setModelStatus] = useState(() => {
    return activeEnvelope?.results
      ? computeModelStatusFromResults(activeEnvelope.results, activeEnvelope.mode)
      : { ...IDLE_MODEL_STATUS };
  });

  const setOperationalState = (newState) => {
    if (abortControllerRef.current) abortControllerRef.current.abort();
    setOperationalStateState(newState);
    operationalStateConfirmedRef.current = false;
    setOperationalStateConfirmedState(false);
    setActiveEnvelope(null);
    setIsCachedResponse(false);
    setCachedDisplayedAt(null);
    setLastUpdated(null);
    setLastRefreshedAt(null);
    setModelStatus({ ...IDLE_MODEL_STATUS });
    setError(null);
    setIsStaleOnError(false);
    if (typeof sessionStorage !== "undefined") clearPredictionCache(sessionStorage, "REAL");
    try {
      localStorage.setItem("erflow_operational_state", JSON.stringify(newState));
      sessionStorage.removeItem(OPERATIONAL_INPUT_CONFIRMATION_KEY);
    } catch (e) {
      console.warn("Failed to persist operationalState to localStorage:", e);
    }
  };

  const confirmOperationalState = () => {
    operationalStateConfirmedRef.current = true;
    setOperationalStateConfirmedState(true);
    try {
      sessionStorage.setItem(OPERATIONAL_INPUT_CONFIRMATION_KEY, "operator-entered");
    } catch (e) {
      console.warn("Failed to persist operational input confirmation:", e);
    }
  };

  const clearOperationalStateConfirmation = () => {
    operationalStateConfirmedRef.current = false;
    setOperationalStateConfirmedState(false);
    try {
      sessionStorage.removeItem(OPERATIONAL_INPUT_CONFIRMATION_KEY);
    } catch (e) {
      console.warn("Failed to clear operational input confirmation:", e);
    }
  };

function generateDemoPredictions(state, horizon = "24h") {
  const demoIso = new Date().toISOString();
  const demoObsTs = state?.observation_timestamp || null;
  const occ = Number(state.occupancy_percent ?? 78);
  const waitPts = Number(state.patients_waiting ?? 24);
  const arrRate = Number(state.arrival_rate ?? 28);
  const availBeds = Number(state.available_beds ?? 8);
  const docs = Number(state.available_doctors ?? 5);

  const hr = Number(state.hour_of_day ?? 18);
  const demoMean = hr >= 18 && hr <= 22 ? 29.0 : hr >= 8 && hr <= 17 ? 18.6 : 9.1;
  const demoStd = hr >= 18 && hr <= 22 ? 4.8 : hr >= 8 && hr <= 17 ? 3.8 : 3.4;
  const demoZ = Number(((arrRate - demoMean) / demoStd).toFixed(3));
  const statSurge = demoZ >= 2.5;
  const occElevated = occ > 88.0;
  const isSurge = statSurge;
  const alertState = isSurge ? "SURGE_DETECTED" : occElevated || demoZ >= 2.0 ? "ELEVATED_RISK" : "NORMAL";
  const rawWait = Math.round(10 + waitPts * 1.2 + arrRate * 0.6 - docs * 1.5 - availBeds * 0.5);
  const finalWaitMin = Math.max(5, Math.min(180, rawWait));

  const crowdingScore = Math.min(100, Math.max(0, Math.round(occ * 0.5 + (waitPts / 50) * 30 + (arrRate / 40) * 20)));
  const crowdingLevel = crowdingScore >= 80 ? "CRITICAL" : crowdingScore >= 60 ? "HIGH" : crowdingScore >= 35 ? "MODERATE" : "LOW";

  const patternName = arrRate > 35 ? "High Demand" : arrRate < 18 ? "Low Demand" : "Medium Demand";

  let forecastObj = {};
  if (horizon === "7d") {
    const dailyBase = Math.round(arrRate * 18.0);
    forecastObj = {
      horizon: "7d",
      predicted_peak_time: "Saturday",
      predicted_peak_rate: Math.round(dailyBase * 1.15),
      trend: arrRate > 25 ? "Increasing" : "Stable",
      horizons: {
        peak_day_volume: Math.round(dailyBase * 1.15),
        total_7d: Math.round(dailyBase * 7.1),
        daily_avg: Math.round(dailyBase * 1.01),
        peak_day: "Saturday",
      },
      forecast_cards: [
        { id: "peak_day", label: "Peak Day Volume", value: Math.round(dailyBase * 1.15), unit: "patients" },
        { id: "total_7d", label: "7-Day Total Arrivals", value: Math.round(dailyBase * 7.1), unit: "patients" },
        { id: "daily_avg", label: "Daily Avg Demand", value: Math.round(dailyBase * 1.01), unit: "pts/day" },
        { id: "peak_day_name", label: "Peak Arrival Day", value: Math.round(dailyBase * 1.15), unit: "Saturday" },
      ],
      series: [
        { t: "Wed", value: Math.round(dailyBase * 0.95), kind: "observed" },
        { t: "Thu", value: Math.round(dailyBase * 0.98), kind: "observed" },
        { t: "Fri", value: Math.round(dailyBase * 1.05), kind: "observed" },
        { t: "Sat", value: Math.round(dailyBase * 1.12), kind: "observed" },
        { t: "Sun", value: Math.round(dailyBase * 1.08), kind: "observed" },
        { t: "Mon", value: Math.round(dailyBase * 0.96), kind: "observed" },
        { t: "Tue", value: Math.round(dailyBase * 0.99), kind: "observed" },
        { t: "Wed (proj.)", value: Math.round(dailyBase * 1.02), kind: "forecast" },
        { t: "Thu (proj.)", value: Math.round(dailyBase * 1.04), kind: "forecast" },
        { t: "Fri (proj.)", value: Math.round(dailyBase * 1.10), kind: "forecast" },
        { t: "Sat (proj.)", value: Math.round(dailyBase * 1.15), kind: "forecast" },
        { t: "Sun (proj.)", value: Math.round(dailyBase * 1.11), kind: "forecast" },
        { t: "Mon (proj.)", value: Math.round(dailyBase * 0.98), kind: "forecast" },
        { t: "Tue (proj.)", value: Math.round(dailyBase * 1.01), kind: "forecast" },
      ],
      model_name: "Statistical Direct Ridge Forecaster (Demo Simulator)",
      model_version: "demo-1.0.0",
      mode: "DEMO",
      is_available: true,
      status: "demo",
      forecast_source: "DEMO_CONFIGURED_HISTORY",
      fallback_used: true,
      generated_at: demoIso,
      observation_timestamp: demoObsTs,
      history_window: {
        mode: "demo",
        source: "DEMO_CONFIGURED_HISTORY",
        required_hours: 168,
        provided_hours: 168,
        fallback_used: true,
      },
      data_source: "DEMO MODE (Explicitly configured 7-Day Demo Forecast Engine)",
      validation_metrics: { mae: 14.2, rmse: 18.5 },
    };
  } else if (horizon === "30d") {
    const dailyBase = Math.round(arrRate * 18.0);
    const seriesData = [];
    for (let i = 30; i >= 1; i--) {
      seriesData.push({ t: `Day -${i}`, value: Math.round(dailyBase * (0.9 + 0.15 * Math.sin(i))), kind: "observed" });
    }
    for (let i = 1; i <= 30; i++) {
      seriesData.push({ t: `Day +${i} (proj.)`, value: Math.round(dailyBase * (0.95 + 0.18 * Math.sin(i + 3))), kind: "forecast" });
    }
    forecastObj = {
      horizon: "30d",
      predicted_peak_time: "Day +18",
      predicted_peak_rate: Math.round(dailyBase * 1.18),
      trend: arrRate > 25 ? "Increasing" : "Stable",
      horizons: {
        peak_day_volume: Math.round(dailyBase * 1.18),
        total_30d: Math.round(dailyBase * 30.2),
        daily_avg: Math.round(dailyBase * 1.01),
        busiest_week: "Week 3",
      },
      forecast_cards: [
        { id: "peak_day_30d", label: "Peak Day Volume", value: Math.round(dailyBase * 1.18), unit: "patients" },
        { id: "total_30d", label: "30-Day Total Volume", value: Math.round(dailyBase * 30.2), unit: "patients" },
        { id: "daily_avg_30d", label: "30-Day Daily Average", value: Math.round(dailyBase * 1.01), unit: "pts/day" },
        { id: "busiest_week", label: "Busiest Week Projected", value: Math.round(dailyBase * 1.18), unit: "Week 3" },
      ],
      series: seriesData,
      model_name: "Statistical Direct Ridge Forecaster (Demo Simulator)",
      model_version: "demo-1.0.0",
      mode: "DEMO",
      is_available: true,
      status: "demo",
      forecast_source: "DEMO_CONFIGURED_HISTORY",
      fallback_used: true,
      generated_at: demoIso,
      observation_timestamp: demoObsTs,
      history_window: {
        mode: "demo",
        source: "DEMO_CONFIGURED_HISTORY",
        required_hours: 168,
        provided_hours: 168,
        fallback_used: true,
      },
      data_source: "DEMO MODE (Explicitly configured 30-Day Demo Forecast Engine)",
      validation_metrics: { mae: 28.6, rmse: 35.1 },
    };
  } else {
    // 24h
    forecastObj = {
      horizon: "24h",
      predicted_peak_time: "7:00 PM",
      predicted_peak_rate: Math.round(arrRate * 1.2),
      trend: arrRate > 25 ? "Increasing" : "Stable",
      horizons: {
        "1h": Math.round(arrRate * 0.9),
        "3h": Math.round(arrRate * 2.4),
        "6h": Math.round(arrRate * 4.8),
        "24h": Math.round(arrRate * 18.0),
      },
      forecast_cards: [
        { id: "1h", label: "Next 1 Hour", value: Math.round(arrRate * 0.9), unit: "patients" },
        { id: "3h", label: "Next 3 Hours", value: Math.round(arrRate * 2.4), unit: "patients" },
        { id: "6h", label: "Next 6 Hours", value: Math.round(arrRate * 4.8), unit: "patients" },
        { id: "24h", label: "Next 24 Hours", value: Math.round(arrRate * 18.0), unit: "patients" },
      ],
      series: [
        { t: "6 AM", value: Math.round(arrRate * 0.5), kind: "observed" },
        { t: "7 AM", value: Math.round(arrRate * 0.6), kind: "observed" },
        { t: "8 AM", value: Math.round(arrRate * 0.7), kind: "observed" },
        { t: "9 AM", value: Math.round(arrRate * 0.8), kind: "observed" },
        { t: "10 AM", value: Math.round(arrRate * 0.85), kind: "observed" },
        { t: "11 AM", value: Math.round(arrRate * 0.9), kind: "observed" },
        { t: "12 PM", value: Math.round(arrRate * 0.95), kind: "observed" },
        { t: "1 PM", value: Math.round(arrRate * 1.0), kind: "observed" },
        { t: "2 PM", value: Math.round(arrRate * 1.05), kind: "observed" },
        { t: "3 PM", value: Math.round(arrRate * 1.1), kind: "observed" },
        { t: "4 PM", value: Math.round(arrRate * 1.12), kind: "observed" },
        { t: "5 PM", value: Math.round(arrRate * 1.15), kind: "observed" },
        { t: "6 PM", value: Math.round(arrRate * 1.18), kind: "forecast" },
        { t: "7 PM", value: Math.round(arrRate * 1.25), kind: "forecast" },
        { t: "8 PM", value: Math.round(arrRate * 1.20), kind: "forecast" },
        { t: "9 PM", value: Math.round(arrRate * 1.10), kind: "forecast" },
        { t: "10 PM", value: Math.round(arrRate * 0.95), kind: "forecast" },
        { t: "11 PM", value: Math.round(arrRate * 0.80), kind: "forecast" },
      ],
      model_name: "Statistical Direct Ridge Forecaster (Demo Simulator)",
      model_version: "demo-1.0.0",
      mode: "DEMO",
      is_available: true,
      status: "demo",
      forecast_source: "DEMO_CONFIGURED_HISTORY",
      fallback_used: true,
      generated_at: demoIso,
      observation_timestamp: demoObsTs,
      history_window: {
        mode: "demo",
        source: "DEMO_CONFIGURED_HISTORY",
        required_hours: 168,
        provided_hours: 168,
        fallback_used: true,
      },
      data_source: "DEMO MODE (Explicitly configured 24h Demo Forecast Engine)",
      validation_metrics: { mae: 4.42, rmse: 5.81 },
    };
  }

  return {
    forecast: forecastObj,
    waiting_time: {
      waiting_time_minutes: finalWaitMin,
      predicted_1h: Math.round(finalWaitMin * 1.1),
      predicted_peak: Math.round(finalWaitMin * 1.35),
      trend: arrRate > 25 ? "Increasing" : "Stable",
      model_name: "Supervised XGBoost Regressor (Demo Simulator)",
      model_version: "demo-1.0.0",
      mode: "DEMO",
      generated_at: demoIso,
      observation_timestamp: demoObsTs,
      hourly_trend: [
        { t: "12 PM", value: Math.round(finalWaitMin * 0.8), kind: "observed" },
        { t: "3 PM", value: Math.round(finalWaitMin * 0.9), kind: "observed" },
        { t: "6 PM", value: finalWaitMin, kind: "observed" },
        { t: "9 PM (proj.)", value: Math.round(finalWaitMin * 1.2), kind: "forecast" },
      ],
      explanation: {
        top_factors: [
          { feature: "Patients Waiting", direction: "increases", importance: 0.45 },
          { feature: "Arrival Velocity", direction: "increases", importance: 0.30 },
          { feature: "Available Doctors", direction: "decreases", importance: 0.15 },
          { feature: "Available Beds", direction: "decreases", importance: 0.10 },
        ],
        top_contributing_features: [
          { feature: "Patients Waiting", contribution: 18.4, direction: "increases_wait" },
          { feature: "Arrival Rate", contribution: 12.1, direction: "increases_wait" },
          { feature: "Occupancy Percent", contribution: 8.5, direction: "increases_wait" },
          { feature: "Staff Total", contribution: -4.2, direction: "decreases_wait" },
        ],
      },
    },
    crowding_risk: {
      crowding_level: crowdingLevel,
      crowding_score: crowdingScore,
      expected_window: "Next 3 Hours",
      class_probability: crowdingScore / 100,
      probabilities: {
        Critical: crowdingLevel === "CRITICAL" ? 0.75 : 0.1,
        High: crowdingLevel === "HIGH" ? 0.70 : 0.15,
        Moderate: crowdingLevel === "MODERATE" ? 0.65 : 0.15,
        Low: crowdingLevel === "LOW" ? 0.80 : 0.05,
      },
      model_name: "Supervised XGBoost Classifier (Demo Simulator)",
      model_version: "demo-1.0.0",
      mode: "DEMO",
      generated_at: demoIso,
      observation_timestamp: demoObsTs,
      risk_timeline: [
        { time: "3 PM", level: "MODERATE" },
        { time: "5 PM", level: crowdingLevel === "CRITICAL" ? "HIGH" : crowdingLevel },
        { time: "7 PM", level: crowdingLevel },
        { time: "9 PM", level: crowdingLevel === "CRITICAL" ? "HIGH" : "MODERATE" },
      ],
      explanation: {
        top_factors: [
          { feature: "Occupancy Percent", direction: "increases", importance: 0.50 },
          { feature: "Patients Waiting", direction: "increases", importance: 0.30 },
          { feature: "Arrival Velocity", direction: "increases", importance: 0.20 },
        ],
        top_contributing_features: [
          { feature: "Occupancy Percent", contribution: 24.1, direction: "increases_risk" },
          { feature: "Patients Waiting", contribution: 19.3, direction: "increases_risk" },
          { feature: "Arrival Rate", contribution: 14.0, direction: "increases_risk" },
        ],
      },
    },
    flow_pattern: {
      pattern_name: patternName,
      cluster_id: patternName === "High Demand" ? 0 : patternName === "Low Demand" ? 2 : 1,
      description: `Current ER demand exhibits a ${patternName} regime with expected throughput matching operational inputs.`,
      current_point: { x: arrRate / 10, y: occ / 50 },
      model_name: "Unsupervised K-Means + PCA (Demo Simulator)",
      model_version: "demo-1.0.0",
      mode: "DEMO",
      generated_at: demoIso,
      observation_timestamp: demoObsTs,
      centroid_distance: 0.42,
      similarity_score: 0.7042,
      distance_margin: 0.68,
      is_calibrated_probability: false,
      confidence: null,
    },
    surge_detection: {
      status: isSurge ? "ANOMALOUS SURGE DETECTED" : alertState === "ELEVATED_RISK" ? "ELEVATED OPERATIONAL RISK" : "NORMAL OPERATIONAL LOAD",
      is_surge: isSurge,
      alert_state: alertState,
      severity: isSurge ? (demoZ >= 3.5 || occElevated ? "High" : "Moderate") : alertState === "ELEVATED_RISK" ? "Moderate" : "Low",
      normal_arrival_rate: `${Math.max(1, Math.round(demoMean - demoStd))}–${Math.round(demoMean + demoStd)}`,
      current_arrival_rate: arrRate,
      arrival_z_score: demoZ,
      deviation_percent: `${Math.round(((arrRate - demoMean) / demoMean) * 100)}%`,
      detected_at: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
      description: isSurge
        ? `Surge anomaly detected: Arrival velocity (${arrRate} pts/hr, Z=${demoZ >= 0 ? "+" : ""}${demoZ}) exceeds diurnal threshold.`
        : alertState === "ELEVATED_RISK"
        ? `Elevated capacity or arrival pressure (${occ}% occupancy, ${arrRate} pts/hr) without an acute arrival shock.`
        : `Arrival velocity (${arrRate} pts/hr) is within normal operating limits.`,
      model_name: "Hybrid K-Means and Statistical Surge Detector (Demo Simulator)",
      model_version: "demo-1.0.0",
      mode: "DEMO",
      generated_at: demoIso,
      observation_timestamp: demoObsTs,
      detection_methodology: "4-State Hybrid K-Means Tail Distance (P99.5) + Diurnal Arrival Z-Score + Occupancy Risk Stratification",
      triggered_signals: [
        ...(statSurge ? ["statistical_anomaly"] : []),
        ...(occElevated ? ["operational_threshold"] : []),
      ],
      signals: {
        cluster_anomaly: { triggered: false, label: "Cluster-Based Tail Anomaly (K-Means P99.5)", threshold: 3.67 },
        statistical_anomaly: { triggered: statSurge, label: "Diurnal Statistical Arrival Z-Score", value: arrRate, z_score: demoZ, z_threshold: 2.5, threshold: Number((demoMean + 2.5 * demoStd).toFixed(1)) },
        operational_threshold: { triggered: occElevated, label: "Operational Occupancy Capacity Threshold", value: occ, threshold: 88.0 },
      },
      policy_thresholds: {
        z_surge: 2.5,
        z_elevated: 2.0,
        cluster_dist_surge: 3.67,
        occupancy_elevated: 88.0,
      },
      timeline: [
        { t: "3 PM", expected: Math.round(demoMean), actual: Math.round(arrRate * 0.7), anomaly: false },
        { t: "4 PM", expected: Math.round(demoMean), actual: Math.round(arrRate * 0.85), anomaly: false },
        { t: "5 PM", expected: Math.round(demoMean), actual: arrRate, anomaly: isSurge },
        { t: "6 PM", expected: Math.round(demoMean), actual: Math.round(arrRate * 1.1), anomaly: isSurge },
      ],
    },
    ai_summary_text: `Patient demand is projected at ${Math.round(arrRate * 2.4)} arrivals over the next 3 hours. Expected wait time is approximately ${finalWaitMin} minutes with a ${crowdingLevel} crowding risk (score: ${crowdingScore}/100). ER flow pattern exhibits ${patternName} conditions with ${isSurge ? "an abnormal arrival surge" : "normal operational load"}.`,
  };
}

  const predictions =
    activeEnvelope && activeEnvelope.mode === activeMode
      ? activeEnvelope.results
      : null;
  const hasRunPredictions = Boolean(predictions);
  const predictionMeta =
    activeEnvelope && activeEnvelope.mode === activeMode
      ? {
          mode: activeEnvelope.mode,
          generated_at:
            activeEnvelope.model_generated_at !== undefined
              ? activeEnvelope.model_generated_at
              : activeEnvelope.mode === "DEMO"
                ? activeEnvelope.generated_at
                : null,
          retrieved_at: activeEnvelope.retrieved_at || null,
          request_id: activeEnvelope.request_id,
          model_version: activeEnvelope.model_version,
          data_version: activeEnvelope.data_version,
          operational_state_version: activeEnvelope.operational_state_version,
        }
      : null;

  const [moduleRefreshing, setModuleRefreshing] = useState({});
  const moduleRefreshAbortRef = useRef({});
  const lastPredictionSignatureRef = useRef(
    activeEnvelope ? `${activeEnvelope.operational_state_version}|${activeEnvelope.mode}` : ""
  );
  const activePredictionReqIdRef = useRef(0);
  const isUpdatingPredictionsRef = useRef(false);
  const abortControllerRef = useRef(null);
  const activeModeRef = useRef(activeMode);
  const prevModeRef = useRef(null);
  const isMountedRef = useRef(true);

  activeModeRef.current = activeMode;

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
        abortControllerRef.current = null;
      }
      Object.values(moduleRefreshAbortRef.current).forEach((c) => c.abort());
      moduleRefreshAbortRef.current = {};
      isUpdatingPredictionsRef.current = false;
    };
  }, []);

  const getPredictionSignature = (state, modeValue) => {
    if (!state) return "";
    return `${computeOperationalStateVersion(state)}|${normalizeMode(modeValue)}`;
  };

  async function updatePredictions(customState = null, force = false, modeOverride = null) {
    const stateToUse = customState || operationalState;
    const targetMode = normalizeMode(modeOverride || activeModeRef.current);
    if (targetMode === "REAL" && !isAuthenticated) {
      return null;
    }

    const inputValidation = validateHospitalOperationalInput(stateToUse);
    if (!inputValidation.valid) {
      const invalidFields = Object.keys(inputValidation.errors || {}).join(", ");
      const valErr = new Error(
        invalidFields
          ? `Prediction failed due to invalid input (${invalidFields}).`
          : "Prediction failed due to invalid input."
      );
      valErr.isValidationError = true;
      valErr.status = 422;
      valErr.category = "validation";
      setError(valErr);
      setModelStatus({ ...IDLE_MODEL_STATUS });
      return null;
    }
    const isOperatorConfirmed = Boolean(operationalStateConfirmedRef.current);
    const currentSig = getPredictionSignature(stateToUse, targetMode);

    // Deduplicate: skip if identical input + mode already predicted without errors unless forced
    if (
      !force &&
      currentSig === lastPredictionSignatureRef.current &&
      activeEnvelope &&
      activeEnvelope.mode === targetMode &&
      !error
    ) {
      return activeEnvelope.results;
    }

    // Skip if an identical request for this exact snapshot + mode is already in-flight
    if (!force && isUpdatingPredictionsRef.current && currentSig === lastPredictionSignatureRef.current) {
      return;
    }

    // Check mode-isolated cache before issuing a network call when not forcing
    if (!force && typeof sessionStorage !== "undefined") {
      const cached = readPredictionCache(sessionStorage, targetMode, stateToUse);
      if (cached) {
        if (targetMode !== activeModeRef.current) return null;
        setActiveEnvelope(cached);
        setError(null);
        setIsCachedResponse(true);
        setCachedDisplayedAt(new Date().toISOString());
        setLastRefreshedAt(cached.retrieved_at || null);
        setLastUpdated(formatUpdatedTime(cached.model_generated_at || cached.retrieved_at));
        setModelStatus(computeModelStatusFromResults(cached.results, targetMode));
        lastPredictionSignatureRef.current = currentSig;
        return cached.results;
      }
    }

    // Abort any earlier in-flight prediction request to prevent stale race conditions
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
    }
    const controller = new AbortController();
    abortControllerRef.current = controller;

    const reqId = ++activePredictionReqIdRef.current;
    const requestIdStr = `${targetMode.toLowerCase()}-req-${reqId}-${Date.now()}`;
    isUpdatingPredictionsRef.current = true;
    lastPredictionSignatureRef.current = currentSig;

    setLoading(true);
    setError(null);
    setIsStaleOnError(false);
    setModelStatus({
      forecast: "updating",
      waiting_time: "updating",
      crowding_risk: "updating",
      flow_pattern: "updating",
      surge_detection: "updating",
    });

    try {
      const res =
        targetMode === "REAL"
          ? await erflowApi.getDashboardOverview(stateToUse, { signal: controller.signal })
          : generateDemoPredictions(stateToUse);

      // Discard response if aborted, superseded by a newer request, or mode switched mid-flight
      if (
        controller.signal.aborted ||
        reqId !== activePredictionReqIdRef.current ||
        targetMode !== activeModeRef.current
      ) {
        return null;
      }

      if (res) {
        const retrievedIso = new Date().toISOString();
        const modelGenIso =
          targetMode === "REAL"
            ? res?.generated_at ?? null
            : res?.forecast?.generated_at ?? retrievedIso;

        const envelope = buildPredictionEnvelope({
          mode: targetMode,
          results: res,
          operationalState: stateToUse,
          requestId: requestIdStr,
          modelVersion: res?.forecast?.model_version || (targetMode === "REAL" ? "2.0.0" : "demo-1.0.0"),
          dataVersion:
            res?.forecast?.forecast_source ||
            (targetMode === "REAL"
              ? (isOperatorConfirmed ? "OPERATOR_CONFIRMED_TELEMETRY" : "HOSPITAL_STATE_TELEMETRY")
              : "DEMO_CONFIGURED_HISTORY"),
          generatedAt: modelGenIso,
          retrievedAt: retrievedIso,
        });

        if (!isMountedRef.current) return null;
        setActiveEnvelope(envelope);
        setError(null);
        setIsStaleOnError(false);
        setConsecutiveRetries(0);
        setIsCachedResponse(false);
        setCachedDisplayedAt(null);
        setLastRefreshedAt(retrievedIso);
        setLastUpdated(formatUpdatedTime(modelGenIso || retrievedIso));
        setModelStatus(computeModelStatusFromResults(res, targetMode));

        if (typeof sessionStorage !== "undefined") {
          writePredictionCache(sessionStorage, envelope);
        }
        return res;
      }
    } catch (err) {
      if (
        !isMountedRef.current ||
        err?.isAborted ||
        err?.name === "AbortError" ||
        controller.signal.aborted ||
        targetMode !== activeModeRef.current
      ) {
        return null;
      }
      if (reqId === activePredictionReqIdRef.current) {
        console.warn("Central prediction update failed:", err.message);
        const stateSig = computeOperationalStateVersion(stateToUse);
        const preserveStale = shouldPreserveStaleOnRefreshError({
          previousEnvelope: activeEnvelope,
          currentMode: targetMode,
          currentInputSignature: stateSig,
        });
        if (!preserveStale) {
          setActiveEnvelope(null);
          setIsCachedResponse(false);
          setCachedDisplayedAt(null);
        }
        setIsStaleOnError(preserveStale);
        setError(err);
        if (err?.isAuthError || err?.isPermissionError || err?.isValidationError) {
          setModelStatus({ ...IDLE_MODEL_STATUS });
        } else {
          setModelStatus({
            forecast: "error",
            waiting_time: "error",
            crowding_risk: "error",
            flow_pattern: "error",
            surge_detection: "error",
          });
        }
      }
    } finally {
      if (reqId === activePredictionReqIdRef.current) {
        isUpdatingPredictionsRef.current = false;
        if (isMountedRef.current) {
          setLoading(false);
        }
        if (abortControllerRef.current === controller) {
          abortControllerRef.current = null;
        }
      }
    }
    return null;
  }

  async function refreshModulePrediction(moduleKey, options = {}) {
    const validModules = ["forecast", "waiting_time", "crowding_risk", "flow_pattern", "surge_detection"];
    if (!validModules.includes(moduleKey)) {
      return null;
    }

    const stateToUse = options?.customState || operationalState;
    const targetMode = normalizeMode(options?.modeOverride || activeModeRef.current);
    if (targetMode === "REAL" && !isAuthenticated) {
      return null;
    }

    const inputValidation = validateHospitalOperationalInput(stateToUse);
    if (!inputValidation.valid) {
      return null;
    }

    if (moduleRefreshAbortRef.current[moduleKey]) {
      moduleRefreshAbortRef.current[moduleKey].abort();
    }
    const controller = new AbortController();
    moduleRefreshAbortRef.current[moduleKey] = controller;

    setModuleRefreshing((prev) => ({ ...prev, [moduleKey]: true }));
    setModelStatus((prev) => ({ ...prev, [moduleKey]: "updating" }));

    try {
      let moduleResult = null;
      if (targetMode === "DEMO") {
        const demoAll = generateDemoPredictions(stateToUse, options?.horizon || "24h");
        moduleResult = demoAll?.[moduleKey] || null;
      } else if (moduleKey === "waiting_time") {
        moduleResult = await erflowApi.getWaitingTime(stateToUse, { signal: controller.signal });
      } else if (moduleKey === "crowding_risk") {
        moduleResult = await erflowApi.getCrowdingRisk(stateToUse, { signal: controller.signal });
      } else if (moduleKey === "flow_pattern") {
        moduleResult = await erflowApi.getFlowPatterns(stateToUse, { signal: controller.signal });
      } else if (moduleKey === "surge_detection") {
        moduleResult = await erflowApi.getSurgeDetection(stateToUse, { signal: controller.signal });
      } else if (moduleKey === "forecast") {
        moduleResult = await erflowApi.getPatientForecast(
          stateToUse,
          options?.horizon || "24h",
          "real",
          { signal: controller.signal, coverageLevel: options?.coverageLevel }
        );
      }

      if (controller.signal.aborted || !isMountedRef.current || targetMode !== activeModeRef.current) {
        return null;
      }

      if (moduleResult) {
        const isModuleMissingHistory =
          moduleKey === "forecast" &&
          (moduleResult.is_available === false ||
            ["MISSING_HISTORY", "INSUFFICIENT_HISTORY", "EMPTY_HISTORY"].includes(moduleResult.error_code));
        const nextModuleEngineStatus = isModuleMissingHistory
          ? "unavailable"
          : String(moduleResult.model_name || "").includes("(Fallback)")
          ? "fallback"
          : "success";

        const retrievedIso = new Date().toISOString();
        setActiveEnvelope((prevEnvelope) => {
          const baseResults =
            prevEnvelope && prevEnvelope.mode === targetMode && prevEnvelope.results
              ? { ...prevEnvelope.results }
              : { engine_status: {} };
          const nextEngineStatus = {
            ...(baseResults.engine_status || {}),
            [moduleKey]: nextModuleEngineStatus,
          };
          const nextResults = {
            ...baseResults,
            [moduleKey]: moduleResult,
            engine_status: nextEngineStatus,
            degraded_mode: Object.values(nextEngineStatus).some((s) => s !== "success"),
          };
          const nextEnvelope = buildPredictionEnvelope({
            mode: targetMode,
            results: nextResults,
            operationalState: stateToUse,
            requestId: `${targetMode.toLowerCase()}-mod-${moduleKey}-${Date.now()}`,
            modelVersion: moduleResult.model_version || prevEnvelope?.model_version || "2.0.0",
            dataVersion: prevEnvelope?.data_version || "HOSPITAL_STATE_TELEMETRY",
            generatedAt: moduleResult.generated_at ?? prevEnvelope?.model_generated_at ?? null,
            retrievedAt: retrievedIso,
          });
          if (typeof sessionStorage !== "undefined") {
            writePredictionCache(sessionStorage, nextEnvelope);
          }
          setModelStatus(computeModelStatusFromResults(nextResults, targetMode));
          return nextEnvelope;
        });
        setLastRefreshedAt(retrievedIso);
        setIsCachedResponse(false);
        setCachedDisplayedAt(null);
        return moduleResult;
      }
    } catch (err) {
      if (err?.isAborted || err?.name === "AbortError" || controller.signal.aborted) {
        return null;
      }
      if (isMountedRef.current && targetMode === activeModeRef.current) {
        setModelStatus((prev) => ({ ...prev, [moduleKey]: "error" }));
      }
      throw err;
    } finally {
      if (moduleRefreshAbortRef.current[moduleKey] === controller) {
        delete moduleRefreshAbortRef.current[moduleKey];
      }
      if (isMountedRef.current) {
        setModuleRefreshing((prev) => ({ ...prev, [moduleKey]: false }));
      }
    }
    return null;
  }

  async function retryPredictions() {
    if (!canTriggerManualRetry({ loading, consecutiveRetries })) {
      return null;
    }
    setConsecutiveRetries((c) => c + 1);
    return updatePredictions(operationalState, true);
  }

  const resetToBaseline = () => {
    setOperationalState(DEFAULT_OPERATIONAL_STATE);
    clearOperationalStateConfirmation();
  };

  // Clear cached predictions on logout and trigger fresh REAL predictions once authenticated
  useEffect(() => {
    if (authStatus === "loading") return;
    if (!isAuthenticated) {
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
        abortControllerRef.current = null;
      }
      isUpdatingPredictionsRef.current = false;
      lastPredictionSignatureRef.current = "";
      setActiveEnvelope(null);
      setError(null);
      setIsStaleOnError(false);
      setConsecutiveRetries(0);
      setLastUpdated(null);
      setLastRefreshedAt(null);
      setIsCachedResponse(false);
      setCachedDisplayedAt(null);
      setModelStatus({ ...IDLE_MODEL_STATUS });
      if (typeof sessionStorage !== "undefined") {
        clearPredictionCache(sessionStorage, "REAL");
      }
      return;
    }
    if (activeMode === "REAL") {
      updatePredictions(operationalState, false, "REAL");
    }
  }, [isAuthenticated, authStatus]);

  // Enforce strict REAL/DEMO isolation on mount and mode switch
  useEffect(() => {
    const previousMode = prevModeRef.current;
    prevModeRef.current = activeMode;

    if (previousMode === null) {
      if (activeMode === "REAL" && !isAuthenticated) {
        return;
      }
      if (!activeEnvelope || activeEnvelope.mode !== activeMode) {
        updatePredictions(operationalState, false, activeMode);
      }
      return;
    }

    if (previousMode !== activeMode) {
      // 1. Abort any in-flight request from previous mode
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
        abortControllerRef.current = null;
      }
      Object.values(moduleRefreshAbortRef.current).forEach((c) => c.abort());
      moduleRefreshAbortRef.current = {};
      setModuleRefreshing({});
      // 2. Immediately invalidate in-memory predictions and clear incompatible cache
      isUpdatingPredictionsRef.current = false;
      lastPredictionSignatureRef.current = "";
      setActiveEnvelope(null);
      setError(null);
      setIsStaleOnError(false);
      setConsecutiveRetries(0);
      setLastUpdated(null);
      setLastRefreshedAt(null);
      setIsCachedResponse(false);
      setCachedDisplayedAt(null);
      setModelStatus({ ...IDLE_MODEL_STATUS });
      if (typeof sessionStorage !== "undefined") {
        clearPredictionCache(sessionStorage, previousMode);
      }
      // 3. Force fresh prediction fetch in the new active mode (if permitted by auth state)
      if (activeMode === "DEMO" || isAuthenticated) {
        updatePredictions(operationalState, true, activeMode);
      }
    }
  }, [activeMode, isAuthenticated]);

  // Synchronize operational state updates across browser tabs cleanly
  useEffect(() => {
    if (typeof window === "undefined") return undefined;
    const handleStorage = (event) => {
      if (event.key !== "erflow_operational_state" || !event.newValue) return;
      try {
        const nextState = JSON.parse(event.newValue);
        if (nextState && typeof nextState === "object") {
          if (abortControllerRef.current) abortControllerRef.current.abort();
          setOperationalStateState(nextState);
          operationalStateConfirmedRef.current = false;
          setOperationalStateConfirmedState(false);
          setActiveEnvelope(null);
          setIsCachedResponse(false);
          setCachedDisplayedAt(null);
          setLastUpdated(null);
          setLastRefreshedAt(null);
          setModelStatus({ ...IDLE_MODEL_STATUS });
          setError(null);
          setIsStaleOnError(false);
          if (typeof sessionStorage !== "undefined") clearPredictionCache(sessionStorage, "REAL");
          try { sessionStorage.removeItem(OPERATIONAL_INPUT_CONFIRMATION_KEY); } catch { /* Storage is optional. */ }
          if (activeModeRef.current === "DEMO") updatePredictions(nextState, true, "DEMO");
        }
      } catch {
        // Ignore malformed storage payload
      }
    };
    window.addEventListener("storage", handleStorage);
    return () => window.removeEventListener("storage", handleStorage);
  }, []);

  const inputValidationCheck = validateHospitalOperationalInput(operationalState);
  const initializationStatus = useMemo(() => {
    if (activeMode === "REAL" && authStatus !== "loading" && !isAuthenticated) {
      return "unauthenticated";
    }
    if (!inputValidationCheck.valid) {
      return "awaiting_inputs";
    }
    if (loading && !predictions) {
      return "loading";
    }
    if (error && !predictions) {
      return "error";
    }
    if (!predictions) {
      return "pending";
    }
    const engineStatuses = predictions.engine_status ? Object.values(predictions.engine_status) : [];
    const hasEngineIssue = Boolean(predictions.degraded_mode) || engineStatuses.some((s) => s !== "success");
    return hasEngineIssue ? "partial" : "ready";
  }, [activeMode, authStatus, isAuthenticated, inputValidationCheck.valid, loading, predictions, error]);

  const value = useMemo(() => ({
    operationalState,
    setOperationalState,
    operationalStateConfirmed,
    confirmOperationalState,
    predictions,
    predictionMeta,
    hasRunPredictions,
    initializationStatus,
    loading,
    moduleRefreshing,
    error,
    isStaleOnError,
    consecutiveRetries,
    lastUpdated,
    lastRefreshedAt,
    isCachedResponse,
    cachedDisplayedAt,
    modelStatus,
    updatePredictions,
    refreshModulePrediction,
    retryPredictions,
    resetToBaseline,
    defaultOperationalState: DEFAULT_OPERATIONAL_STATE,
  }), [
    operationalState,
    operationalStateConfirmed,
    predictions,
    predictionMeta,
    hasRunPredictions,
    initializationStatus,
    loading,
    moduleRefreshing,
    error,
    isStaleOnError,
    consecutiveRetries,
    lastUpdated,
    lastRefreshedAt,
    isCachedResponse,
    cachedDisplayedAt,
    modelStatus,
  ]);

  return <ERContext.Provider value={value}>{children}</ERContext.Provider>;
}

export function useERContext() {
  return useContext(ERContext);
}
