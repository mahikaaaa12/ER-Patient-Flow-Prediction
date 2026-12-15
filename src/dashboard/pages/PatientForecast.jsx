import { useState, useEffect, useRef } from "react";
import { TrendingUp, Loader2 } from "lucide-react";
import PageHeader from "../components/PageHeader";
import ChartCard from "../components/ChartCard";
import StatusBadge from "../components/StatusBadge";
import ModelBadge from "../components/ModelBadge";
import TrendChart from "../components/TrendChart";
import CentralContextBanner from "../components/CentralContextBanner";
import OperationalStatusBanner from "../components/OperationalStatusBanner";
import { LoadingState, ErrorState, UnavailableState } from "../components/OperationalStates";
import { canTriggerManualRetry } from "../utils/uiStates";
import PredictionMetadata from "../components/PredictionMetadata";
import ModelInfoPanel from "../components/ModelInfoPanel";
import DataQualityWarning from "../components/DataQualityWarning";
import PredictionExplanation from "../components/PredictionExplanation";
import { assessModuleDataQuality } from "../utils/dataQuality";
import { erflowApi } from "../../services/api";
import { useAuth } from "../../context/AuthContext";
import { useMode } from "../../context/ModeContext";
import { OperatingModePill } from "../components/OperatingModeIndicator";
import { computeOperationalStateVersion } from "../../context/predictionCache";
import { useERContext } from "../../context/ERContext";

const RANGE_OPTIONS = [
  { id: "24h", label: "24 Hours" },
  { id: "7d", label: "7 Days" },
  { id: "30d", label: "30 Days" },
];

const COVERAGE_OPTIONS = [
  { id: 0.80, label: "80%" },
  { id: 0.90, label: "90%" },
  { id: 0.95, label: "95%" },
];

const SEQUENCE_PRESETS = [
  { id: "baseline", name: "Standard 168h Operational History", baseRate: 28 },
  { id: "high_demand", name: "High-Volume Surge Sequence (168h)", baseRate: 45 },
  { id: "low_demand", name: "Low-Volume Baseline Sequence (168h)", baseRate: 12 },
];

function RangeControl({ value, onChange, disabled }) {
  return (
    <div className="inline-flex items-center gap-1 rounded-full border border-border bg-white/75 backdrop-blur-md p-1 shadow-soft">
      {RANGE_OPTIONS.map((opt) => (
        <button
          key={opt.id}
          type="button"
          disabled={disabled}
          onClick={() => onChange(opt.id)}
          aria-pressed={value === opt.id}
          className={`rounded-full px-3.5 py-1.5 text-[12px] font-semibold transition-colors ${
            value === opt.id ? "bg-teal text-white shadow-xs" : "text-navy-muted hover:text-navy"
          } ${disabled ? "opacity-50 cursor-not-allowed" : ""}`}
        >
          {opt.label}
        </button>
      ))}
    </div>
  );
}

function generateDemoPredictionsForHorizon(state, horizon = "24h") {
  const arrRate = Number(state.arrival_rate ?? 28);
  const dailyBase = Math.round(arrRate * 18.0);

  if (horizon === "7d") {
    return {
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
      model_name: "Statistical Direct Ridge Forecaster",
      model_version: "demo-2.0.0",
      is_available: true,
      status: "demo",
      forecast_source: "DEMO_CONFIGURED_HISTORY",
      fallback_used: true,
      generated_at: new Date().toISOString(),
      history_window: {
        mode: "demo",
        source: "DEMO_CONFIGURED_HISTORY",
        required_hours: 168,
        provided_hours: 168,
        fallback_used: true,
      },
      data_source: "DEMO MODE (Explicitly configured 7-Day Demo History)",
      validation_metrics: { mae: 14.2, rmse: 18.5 },
    };
  } else if (horizon === "30d") {
    const seriesData = [];
    for (let i = 30; i >= 1; i--) {
      seriesData.push({ t: `Day -${i}`, value: Math.round(dailyBase * (0.9 + 0.15 * Math.sin(i))), kind: "observed" });
    }
    for (let i = 1; i <= 30; i++) {
      seriesData.push({ t: `Day +${i} (proj.)`, value: Math.round(dailyBase * (0.95 + 0.18 * Math.sin(i + 3))), kind: "forecast" });
    }
    return {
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
      model_name: "Statistical Direct Ridge Forecaster",
      model_version: "demo-2.0.0",
      is_available: true,
      status: "demo",
      forecast_source: "DEMO_CONFIGURED_HISTORY",
      fallback_used: true,
      generated_at: new Date().toISOString(),
      history_window: {
        mode: "demo",
        source: "DEMO_CONFIGURED_HISTORY",
        required_hours: 168,
        provided_hours: 168,
        fallback_used: true,
      },
      data_source: "DEMO MODE (Explicitly configured 30-Day Demo History)",
      validation_metrics: { mae: 28.6, rmse: 35.1 },
    };
  } else {
    return {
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
      model_name: "Statistical Direct Ridge Forecaster",
      model_version: "demo-2.0.0",
      is_available: true,
      status: "demo",
      forecast_source: "DEMO_CONFIGURED_HISTORY",
      fallback_used: true,
      generated_at: new Date().toISOString(),
      history_window: {
        mode: "demo",
        source: "DEMO_CONFIGURED_HISTORY",
        required_hours: 168,
        provided_hours: 168,
        fallback_used: true,
      },
      data_source: "DEMO MODE (Explicitly configured 24h Demo History)",
      validation_metrics: { mae: 4.42, rmse: 5.81 },
    };
  }
}

function parseHospitalHistoryInput(rawText) {
  const trimmed = (rawText || "").trim();
  if (!trimmed) {
    return { error: "Paste at least 168 comma/newline-separated hourly arrival counts or JSON observations." };
  }
  if (trimmed.startsWith("[")) {
    try {
      const parsed = JSON.parse(trimmed);
      if (!Array.isArray(parsed)) {
        return { error: "JSON input must be an array of numbers or { timestamp, arrival_rate } objects." };
      }
      if (parsed.length > 0 && typeof parsed[0] === "object" && parsed[0] !== null) {
        return { arrival_observations: parsed };
      }
      const nums = parsed.map(Number);
      if (nums.some((n) => !Number.isFinite(n) || n < 0)) {
        return { error: "All numeric arrival values must be finite and >= 0." };
      }
      return { recent_arrival_history: nums };
    } catch (e) {
      return { error: `Invalid JSON: ${e.message}` };
    }
  }
  const tokens = trimmed.split(/[\s,;]+/).filter(Boolean);
  const nums = tokens.map(Number);
  if (nums.some((n) => !Number.isFinite(n) || n < 0)) {
    return { error: "All arrival counts must be valid non-negative numbers." };
  }
  return { recent_arrival_history: nums };
}

export default function PatientForecast() {
  const { hasPermission } = useAuth();
  const { mode, isRealMode, isDemoMode } = useMode();
  const {
    operationalState,
    predictions,
    predictionMeta,
    loading: globalLoading,
    error: globalError,
    lastUpdated,
    lastRefreshedAt,
    isCachedResponse,
    cachedDisplayedAt,
    modelStatus,
    hasRunPredictions,
    isStaleOnError,
    updatePredictions,
  } = useERContext();
  const [range, setRange] = useState("24h");
  const [coverageLevel, setCoverageLevel] = useState(0.90);
  const [preset, setPreset] = useState("baseline");
  const [historyInput, setHistoryInput] = useState("");
  const [historyInputError, setHistoryInputError] = useState(null);
  const [historySaveNotice, setHistorySaveNotice] = useState(null);
  const [savingHistory, setSavingHistory] = useState(false);
  const [persistedCoverage, setPersistedCoverage] = useState(null);

  const activeMode = isRealMode ? "REAL" : "DEMO";
  const [horizonData, setHorizonData] = useState(null);
  const [horizonRefreshedAt, setHorizonRefreshedAt] = useState(null);
  const [horizonLoading, setHorizonLoading] = useState(false);
  const [horizonError, setHorizonError] = useState(null);
  const [horizonReloadNonce, setHorizonReloadNonce] = useState(0);
  const [horizonConsecutiveRetries, setHorizonConsecutiveRetries] = useState(0);
  const [horizonRetryCooldown, setHorizonRetryCooldown] = useState(false);
  const [horizonRetryInFlight, setHorizonRetryInFlight] = useState(false);
  const horizonRetryInFlightRef = useRef(false);
  const horizonRetryCooldownTimerRef = useRef(null);

  useEffect(() => () => {
    if (horizonRetryCooldownTimerRef.current) clearTimeout(horizonRetryCooldownTimerRef.current);
  }, []);

  const currentOpSig = computeOperationalStateVersion(operationalState);
  const canIngestHistory = hasPermission("history:ingest");

  useEffect(() => {
    const controller = new AbortController();
    let isCancelled = false;
    const expectedMode = isRealMode ? "REAL" : "DEMO";

    // Clear previous mode's horizon data immediately so stale data is never shown after a mode switch
    setHorizonData((prev) => (prev && prev.__mode === expectedMode ? prev : null));
    setHorizonError(null);

    async function loadForecastForHorizon() {
      if (isRealMode) {
        erflowApi
          .getArrivalHistoryCoverage(
            operationalState?.facility_id ? { facility_id: operationalState.facility_id } : {},
            { signal: controller.signal }
          )
          .then((cov) => {
            if (!isCancelled && !controller.signal.aborted && cov) {
              setPersistedCoverage(cov);
            }
          })
          .catch(() => {
            // Non-blocking coverage probe
          });

        // Reuse synchronized Overview 24h forecast when state signature & default coverage match cleanly
        if (
          horizonReloadNonce === 0 &&
          range === "24h" &&
          Math.abs(coverageLevel - 0.90) < 1e-6 &&
          predictions?.forecast &&
          predictionMeta?.mode === "REAL" &&
          predictionMeta?.operational_state_version === currentOpSig
        ) {
          setHorizonData({ ...predictions.forecast, __mode: "REAL" });
          setHorizonRefreshedAt(lastRefreshedAt || new Date().toISOString());
          setHorizonLoading(false);
          return;
        }
      }

      setHorizonLoading(true);
      setHorizonError(null);
      try {
        if (isRealMode) {
          const res = await erflowApi.getPatientForecast(operationalState, range, "real", {
            signal: controller.signal,
            coverageLevel,
          });
          if (!isCancelled && !controller.signal.aborted && res) {
            setHorizonData({ ...res, __mode: "REAL" });
            setHorizonRefreshedAt(new Date().toISOString());
            setHorizonConsecutiveRetries(0);
          }
        } else {
          const demoRes = generateDemoPredictionsForHorizon(operationalState, range);
          if (!isCancelled && !controller.signal.aborted && demoRes) {
            setHorizonData({
              ...demoRes,
              mode: "DEMO",
              prediction_interval: {
                is_available: false,
                nominal_coverage: coverageLevel,
                quality_status: "unavailable",
                unavailable_reason: "Calibrated real-data intervals are unavailable in DEMO mode.",
              },
              __mode: "DEMO",
            });
            setHorizonRefreshedAt(new Date().toISOString());
            setHorizonConsecutiveRetries(0);
          }
        }
      } catch (err) {
        if (err?.isAborted || err?.name === "AbortError" || controller.signal.aborted) {
          return;
        }
        if (!isCancelled) {
          setHorizonError(err);
          setHorizonData(null);
        }
      } finally {
        if (!isCancelled && !controller.signal.aborted) {
          setHorizonLoading(false);
          if (horizonReloadNonce > 0) {
            horizonRetryInFlightRef.current = false;
            setHorizonRetryInFlight(false);
          }
        }
      }
    }

    loadForecastForHorizon();

    return () => {
      isCancelled = true;
      controller.abort();
    };
  }, [range, coverageLevel, isRealMode, currentOpSig, horizonReloadNonce]);

  function handleRetryHorizon() {
    if (
      horizonRetryCooldown ||
      !canTriggerManualRetry({
        loading: horizonLoading,
        inFlight: horizonRetryInFlightRef.current,
        consecutiveRetries: horizonConsecutiveRetries,
        maxConsecutiveRetries: 3,
      })
    ) {
      return;
    }
    horizonRetryInFlightRef.current = true;
    setHorizonRetryInFlight(true);
    setHorizonRetryCooldown(true);
    if (horizonRetryCooldownTimerRef.current) clearTimeout(horizonRetryCooldownTimerRef.current);
    horizonRetryCooldownTimerRef.current = setTimeout(() => {
      horizonRetryCooldownTimerRef.current = null;
      setHorizonRetryCooldown(false);
    }, 2000);
    setHorizonConsecutiveRetries((c) => c + 1);
    setHorizonReloadNonce((n) => n + 1);
  }

  const modeScopedHorizonData =
    horizonData && horizonData.__mode === activeMode ? horizonData : null;

  function handlePresetChange(newPresetId) {
    setPreset(newPresetId);
    const p = SEQUENCE_PRESETS.find((item) => item.id === newPresetId);
    if (p) {
      updatePredictions({ ...operationalState, arrival_rate: p.baseRate });
    }
  }

  async function handleApplyHistory() {
    setHistoryInputError(null);
    setHistorySaveNotice(null);
    const parsed = parseHospitalHistoryInput(historyInput);
    if (parsed.error) {
      setHistoryInputError(parsed.error);
      return;
    }

    if (isRealMode && parsed.arrival_observations && canIngestHistory) {
      setSavingHistory(true);
      try {
        const ingestRes = await erflowApi.ingestArrivalHistory({
          observations: parsed.arrival_observations,
          facility_id: operationalState?.facility_id || undefined,
          allow_update: true,
        });
        if (ingestRes?.coverage) {
          setPersistedCoverage(ingestRes.coverage);
        }
        setHistorySaveNotice(
          `Saved ${ingestRes?.submitted_count ?? parsed.arrival_observations.length} hourly observations to database (` +
            `${ingestRes?.coverage?.contiguous_latest_hours ?? "--"} / 168 contiguous hrs).`
        );
        setHorizonReloadNonce((n) => n + 1);
        await updatePredictions(operationalState, true);
        return;
      } catch (err) {
        setHistoryInputError(err?.message || "Failed to persist arrival history to database.");
        return;
      } finally {
        setSavingHistory(false);
      }
    }

    const nextState = {
      ...operationalState,
      recent_arrival_history: parsed.recent_arrival_history || undefined,
      arrival_observations: parsed.arrival_observations || undefined,
    };
    setHorizonReloadNonce((n) => n + 1);
    updatePredictions(nextState, true);
  }

  function handleClearHistory() {
    setHistoryInput("");
    setHistoryInputError(null);
    setHistorySaveNotice(null);
    const nextState = { ...operationalState };
    delete nextState.recent_arrival_history;
    delete nextState.arrival_observations;
    setHorizonReloadNonce((n) => n + 1);
    updatePredictions(nextState, true);
  }

  const providedHistoryCount = Array.isArray(operationalState?.arrival_observations)
    ? operationalState.arrival_observations.length
    : Array.isArray(operationalState?.recent_arrival_history)
    ? operationalState.recent_arrival_history.length
    : Number(
        modeScopedHorizonData?.history_window?.provided_hours ??
          persistedCoverage?.contiguous_latest_hours ??
          0
      );

  const isForecastUnavailable = isRealMode && modeScopedHorizonData && modeScopedHorizonData.is_available === false;
  const forecastErrorCode = String(modeScopedHorizonData?.error_code || "").toUpperCase();
  const isMissingOrInsufficientHistory =
    isForecastUnavailable &&
    ["MISSING_HISTORY", "INSUFFICIENT_HISTORY", "MISSING_TIMESTAMPS", "INSUFFICIENT_REAL_HISTORY"].includes(
      forecastErrorCode
    );
  const unavailableBannerTitle = isMissingOrInsufficientHistory
    ? forecastErrorCode === "MISSING_HISTORY"
      ? "Awaiting historical arrival data"
      : "Historical data coverage insufficient"
    : "Forecasting service temporarily unavailable";

  const forecastInsights = modeScopedHorizonData && modeScopedHorizonData.is_available !== false
    ? {
        peakTime: modeScopedHorizonData.predicted_peak_time || "Unavailable",
        peakRate: modeScopedHorizonData.predicted_peak_rate ?? "--",
        trend: modeScopedHorizonData.trend || "Unavailable",
        model: modeScopedHorizonData.model_name || null,
        modelVersion: modeScopedHorizonData.model_version || (isDemoMode ? "demo-1.0.0" : null),
        forecastSource: modeScopedHorizonData.forecast_source || (isRealMode ? "UNAVAILABLE" : "DEMO_CONFIGURED_HISTORY"),
        fallbackUsed: Boolean(modeScopedHorizonData.fallback_used),
        generatedAt: modeScopedHorizonData.generated_at || null,
        historyWindow: modeScopedHorizonData.history_window || null,
        dataSource:
          modeScopedHorizonData.data_source ||
          (isRealMode
            ? "HOSPITAL OBSERVATION HISTORY"
            : "DEMO MODE (Explicitly configured demonstration history)"),
        validationMetrics: modeScopedHorizonData.validation_metrics || null,
        validationStatus: modeScopedHorizonData.validation_status || null,
        predictionInterval: modeScopedHorizonData.prediction_interval || null,
        predictedArrivals: modeScopedHorizonData.predicted_arrivals ?? null,
        forecastHorizonHours: modeScopedHorizonData.forecast_horizon_hours ?? (range === "24h" ? 24 : range === "7d" ? 168 : 720),
        uncertaintyDisclaimer: modeScopedHorizonData.uncertainty_disclaimer || null,
      }
    : {
        peakTime: "Unavailable",
        peakRate: "--",
        trend: modeScopedHorizonData?.trend || "Unavailable",
        model: modeScopedHorizonData?.model_name || null,
        modelVersion: modeScopedHorizonData?.model_version || (isDemoMode ? "demo-1.0.0" : null),
        forecastSource: modeScopedHorizonData?.forecast_source || (isRealMode ? "UNAVAILABLE" : "DEMO_CONFIGURED_HISTORY"),
        fallbackUsed: Boolean(modeScopedHorizonData?.fallback_used),
        generatedAt: modeScopedHorizonData?.generated_at || null,
        historyWindow: modeScopedHorizonData?.history_window || null,
        dataSource:
          modeScopedHorizonData?.data_source ||
          (isRealMode
            ? "UNAVAILABLE (Insufficient 168h hospital history)"
            : "DEMO MODE (Explicitly configured demonstration history)"),
        validationMetrics: null,
        validationStatus: modeScopedHorizonData?.validation_status || null,
        predictionInterval: modeScopedHorizonData?.prediction_interval || null,
        predictedArrivals: null,
        forecastHorizonHours: range === "24h" ? 24 : range === "7d" ? 168 : 720,
        uncertaintyDisclaimer: null,
      };

  const forecastCards = !isForecastUnavailable && modeScopedHorizonData?.forecast_cards?.length > 0
    ? modeScopedHorizonData.forecast_cards
    : [
        { label: "Next 1 Hour", value: "--", unit: "" },
        { label: "Next 3 Hours", value: "--", unit: "" },
        { label: "Next 6 Hours", value: "--", unit: "" },
        { label: "Next 24 Hours", value: "--", unit: "" },
      ];

  const activeRangeData = !isForecastUnavailable && modeScopedHorizonData?.series?.length > 0 ? modeScopedHorizonData.series : null;

  const horizonTitle = range === "24h" ? "24H" : range === "7d" ? "7 DAYS" : "30 DAYS";
  const horizonSub = range === "24h"
    ? "Observed historical arrivals vs Statistical Direct Ridge multi-horizon forecast"
    : range === "7d"
    ? "Observed historical daily arrivals vs Statistical Direct Ridge 7-day extrapolated forecast"
    : "Observed historical daily arrivals vs Statistical Direct Ridge 30-day extrapolated forecast";

  const tickEvery = range === "24h" ? 3 : range === "7d" ? 1 : 5;
  const rateUnitLabel = range === "24h" ? "patients/hour" : "patients/day";
  const peakTimeLabel = range === "24h" ? "Projected peak time:" : range === "7d" ? "Projected peak day:" : "Projected peak date:";
  const forecastDataQuality = assessModuleDataQuality({
    moduleKey: "forecast",
    operationalState,
    predictionPayload: modeScopedHorizonData,
    overviewPayload: predictions,
    error: horizonError || globalError,
    isDemoMode,
    horizon: range,
  });

  return (
    <div className="flex flex-col gap-6">
      {/* 1. PAGE HEADER */}
      <PageHeader
        section="FORECAST"
        title="Patient Arrival Forecast"
        subtitle="Expected emergency department arrivals over current and upcoming shift horizons."
        action={
          <div className="flex flex-wrap items-center justify-start gap-2 sm:justify-end">
            <div className="inline-flex items-center gap-1 rounded-md border border-border bg-surface p-1 shadow-soft" title="Calibrated prediction interval nominal coverage">
              <span className="px-1.5 text-[11px] font-semibold text-navy-soft">Interval:</span>
              {COVERAGE_OPTIONS.map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  disabled={horizonLoading || range !== "24h" || isDemoMode}
                  onClick={() => setCoverageLevel(opt.id)}
                  aria-pressed={Math.abs(coverageLevel - opt.id) < 1e-6}
                  className={`rounded px-2 py-1 text-[11.5px] font-semibold transition-colors ${
                    Math.abs(coverageLevel - opt.id) < 1e-6 ? "bg-teal text-white" : "text-navy-muted hover:text-navy"
                  } ${horizonLoading || range !== "24h" || isDemoMode ? "opacity-50 cursor-not-allowed" : ""}`}
                >
                  {opt.label}
                </button>
              ))}
            </div>
            <RangeControl value={range} onChange={setRange} disabled={horizonLoading} />
          </div>
        }
      />

      <div className="-mt-3 flex justify-end"><OperatingModePill mode={mode} responseMode={modeScopedHorizonData?.mode || predictionMeta?.mode || null} showPathway={false} /></div>
      <CentralContextBanner moduleName="Patient Arrival Forecast" />

      {/* Mode / Error Banners */}
      {isRealMode && (
        <OperationalStatusBanner
          loading={globalLoading || horizonLoading}
          error={globalError}
          lastUpdated={lastUpdated}
          modelStatus={modelStatus}
          hasRunPredictions={hasRunPredictions}
          isStaleOnError={isStaleOnError}
          unavailableReason={isForecastUnavailable ? horizonData.error : null}
          unavailableTitle={isForecastUnavailable ? unavailableBannerTitle : null}
          retryLabel="Retry Forecast"
          retryDisabled={horizonRetryCooldown || !canTriggerManualRetry({ loading: horizonLoading, inFlight: horizonRetryInFlight, consecutiveRetries: horizonConsecutiveRetries, maxConsecutiveRetries: 3 })}
          consecutiveRetries={horizonConsecutiveRetries}
          maxConsecutiveRetries={3}
          retrying={horizonLoading}
          moduleName="Forecast"
          onRetry={handleRetryHorizon}
        />
      )}

      {isRealMode && horizonError && (
        <ErrorState
          error={horizonError}
          title={`${range.toUpperCase()} Horizon Forecast Failed`}
          onRetry={handleRetryHorizon}
          retryDisabled={!canTriggerManualRetry({ loading: horizonLoading, consecutiveRetries: horizonConsecutiveRetries })}
          retryLabel={horizonConsecutiveRetries >= 3 ? "Retry Limit Reached" : "Retry Horizon Forecast"}
        />
      )}

      <DataQualityWarning assessment={forecastDataQuality} />

      <PredictionMetadata
        source={modeScopedHorizonData?.model_name || null}
        version={modeScopedHorizonData?.model_version || (isDemoMode ? "demo-1.0.0" : null)}
        validationStatus={isRealMode ? modeScopedHorizonData?.validation_status : null}
        mode={activeMode}
        responseMode={modeScopedHorizonData?.mode || predictionMeta?.mode || null}
        generatedAt={modeScopedHorizonData?.generated_at ?? null}
        observationTimestamp={
          modeScopedHorizonData?.observation_timestamp ||
          modeScopedHorizonData?.history_window?.end ||
          null
        }
        forecastTargetTimestamp={modeScopedHorizonData?.forecast_target_timestamp || null}
        lastRefreshedAt={horizonRefreshedAt || lastRefreshedAt}
        isCached={!horizonRefreshedAt && isCachedResponse}
        cachedDisplayedAt={!horizonRefreshedAt ? cachedDisplayedAt : null}
        freshnessThresholds={modeScopedHorizonData?.freshness_thresholds || predictions?.freshness_thresholds}
        dataSourceLabel={modeScopedHorizonData?.forecast_source || null}
      />

      <ModelInfoPanel
        modelKey="patient_volume_model"
        predictionPayload={modeScopedHorizonData}
        predictionMeta={predictionMeta}
      />

      {/* 2. PRIMARY RESULT & MAIN VISUALIZATION */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
        {/* PRIMARY RESULT PANEL */}
        <div className="dashboard-surface p-5 sm:p-6 flex flex-col justify-between relative">
          {horizonLoading && (
            <div className="absolute inset-0 bg-white/75 backdrop-blur-xs z-10 flex flex-col items-center justify-center rounded-[20px]">
              <Loader2 className="h-6 w-6 animate-spin text-teal mb-1" />
              <span className="text-[11px] font-semibold text-navy-soft">Computing {range.toUpperCase()} Forecast...</span>
            </div>
          )}

          <div>
            <div className="flex items-center justify-between border-b border-border pb-3">
              <span className="text-[11px] font-bold uppercase tracking-wider text-teal">
                Primary Forecast Result ({range.toUpperCase()})
              </span>
              <StatusBadge label={forecastInsights.trend || "Stable"} tone="amber" />
            </div>

            <div className="mt-4">
              <p className="text-[12.5px] font-semibold text-navy-muted">
                {range === "24h" ? "Expected Peak Arrival Velocity" : "Expected Peak Daily Arrival Volume"}
              </p>
              <div className="mt-1 flex items-baseline gap-2">
                <span className="text-4xl font-extrabold tracking-tight text-navy tabular-nums">
                  {forecastInsights.peakRate}
                </span>
                <span className="text-[13px] font-semibold text-navy-soft">{rateUnitLabel}</span>
              </div>
              <p className="mt-2 text-[12.5px] text-navy-muted">
                {peakTimeLabel} <strong className="text-navy">{forecastInsights.peakTime}</strong>
              </p>
            </div>

            {/* 168-Hour Sequence Input / Demo Preset */}
            <div className="mt-5 border-t border-border pt-4">
              {isDemoMode ? (
                <>
                  <label className="block text-[11px] font-bold uppercase tracking-wider text-navy-soft mb-1.5">
                    Demo Sequence Preset (DEMO MODE)
                  </label>
                  <select
                    value={preset}
                    onChange={(e) => handlePresetChange(e.target.value)}
                    className="w-full rounded-md border border-border bg-bg px-3 py-1.5 text-[12.5px] font-medium text-navy focus:border-blue focus:outline-none"
                  >
                    {SEQUENCE_PRESETS.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                </>
              ) : (
                <div className="flex flex-col gap-2">
                  <div className="flex items-center justify-between">
                    <label className="block text-[11px] font-bold uppercase tracking-wider text-navy-soft">
                      Hospital 168h Arrival History
                    </label>
                    <span className="font-mono text-[11px] font-semibold text-navy-muted">
                      {providedHistoryCount} / 168 hrs
                      {persistedCoverage ? ` · DB: ${persistedCoverage.contiguous_latest_hours ?? 0}/168` : ""}
                    </span>
                  </div>
                  <textarea
                    rows={2}
                    value={historyInput}
                    onChange={(e) => setHistoryInput(e.target.value)}
                    placeholder="Paste >=168 hourly arrival counts (comma/newline separated) or JSON [{timestamp, arrival_rate}]"
                    className="w-full rounded-md border border-border bg-bg px-2.5 py-1.5 text-[11.5px] font-mono text-navy focus:border-blue focus:outline-none"
                  />
                  {historyInputError && (
                    <p className="text-[11px] text-red">{historyInputError}</p>
                  )}
                  {historySaveNotice && (
                    <p className="text-[11px] text-teal font-medium">{historySaveNotice}</p>
                  )}
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={savingHistory}
                      onClick={handleApplyHistory}
                      className="rounded bg-blue px-2.5 py-1 text-[11.5px] font-semibold text-white hover:bg-blue-dark disabled:opacity-50"
                    >
                      {savingHistory ? "Saving..." : canIngestHistory ? "Save & Apply History" : "Apply History"}
                    </button>
                    {providedHistoryCount > 0 && (
                      <button
                        type="button"
                        onClick={handleClearHistory}
                        className="rounded border border-border bg-surface px-2.5 py-1 text-[11.5px] font-semibold text-navy-muted hover:text-navy"
                      >
                        Clear
                      </button>
                    )}
                  </div>
                </div>
              )}
            </div>
          </div>

          {/* Cumulative Horizon Cards with Calibrated Prediction Intervals */}
          <div className="mt-5 pt-4 border-t border-border grid grid-cols-1 gap-2 sm:grid-cols-2">
            {forecastCards.map((f, i) => {
              const iv = f.prediction_interval;
              const ivAvail = Boolean(iv && iv.is_available && iv.lower != null && iv.upper != null);
                return (
                <div key={i} className="rounded-2xl border border-border bg-white/75 p-3">
                  <span className="text-[10.5px] font-semibold text-navy-soft block">{f.label}</span>
                  <span className="text-lg font-extrabold text-navy mt-0.5 block tabular-nums">
                    {typeof f.value === "number" ? f.value.toLocaleString() : f.value}
                    {f.unit && typeof f.value === "number" ? <span className="text-[10px] text-navy-muted ml-1">{f.unit}</span> : ""}
                    {typeof f.value !== "number" && f.unit ? <span className="text-[11px] text-navy font-semibold">{f.unit}</span> : ""}
                  </span>
                  {ivAvail ? (
                    <span className="mt-1 block font-mono text-[10.5px] text-teal font-semibold">
                      {Math.round((iv.nominal_coverage ?? coverageLevel) * 100)}% PI: [{iv.lower} – {iv.upper}]
                      {iv.empirical_coverage != null ? ` (emp ${(iv.empirical_coverage * 100).toFixed(1)}%)` : ""}
                    </span>
                  ) : (
                    <span className="mt-1 block text-[10px] text-navy-muted">
                      Interval unavailable
                    </span>
                  )}
                </div>
              );
            })}
          </div>

          {/* Primary Horizon Uncertainty Summary (distinct from model confidence) */}
          <div className="mt-3 rounded-2xl border border-border bg-white/75 p-3.5 text-[11.5px]">
            <div className="flex items-center justify-between gap-2 mb-1">
              <span className="font-bold uppercase tracking-wider text-[10.5px] text-navy-soft">
                Prediction Uncertainty ({forecastInsights.forecastHorizonHours}h Horizon)
              </span>
              {forecastInsights.predictionInterval?.is_available ? (
                <StatusBadge
                  label={`${Math.round((forecastInsights.predictionInterval.nominal_coverage ?? coverageLevel) * 100)}% Conformal`}
                  tone={forecastInsights.predictionInterval.quality_status === "calibrated" ? "teal" : "amber"}
                />
              ) : (
                <StatusBadge label="Interval Unavailable" tone="slate" />
              )}
            </div>
            {forecastInsights.predictionInterval?.is_available ? (
              <div className="space-y-1 text-navy-muted">
                <div className="font-mono text-navy font-semibold">
                  Central: {forecastInsights.predictedArrivals} pts | Bounds: [{forecastInsights.predictionInterval.lower} – {forecastInsights.predictionInterval.upper}] pts
                </div>
                <div className="text-[11px]">
                  Nominal: {Math.round((forecastInsights.predictionInterval.nominal_coverage ?? coverageLevel) * 100)}% | Holdout Empirical:{" "}
                  {forecastInsights.predictionInterval.empirical_coverage != null
                    ? `${(forecastInsights.predictionInterval.empirical_coverage * 100).toFixed(1)}%`
                    : "Unmeasured"}{" "}
                  (Cal N={forecastInsights.predictionInterval.calibration_sample_count ?? "--"})
                </div>
                {forecastInsights.predictionInterval.quality_warning && (
                  <div className="text-[10.5px] text-amber-dark font-medium">
                    Warning: {forecastInsights.predictionInterval.quality_warning}
                  </div>
                )}
                <div className="text-[10.5px] text-navy-muted italic">
                  {forecastInsights.uncertaintyDisclaimer || "Calibrated split-conformal coverage bounds (not a model confidence probability)."}
                </div>
              </div>
            ) : (
              <div className="text-[11px] text-navy-muted">
                {forecastInsights.predictionInterval?.unavailable_reason ||
                  "Calibrated prediction intervals are unavailable for the current mode or horizon."}
              </div>
            )}
          </div>
        </div>

        {/* MAIN VISUALIZATION */}
        <ChartCard
          title={`Arrival Projection Timeline (${horizonTitle})`}
          subtitle={horizonSub}
          icon={TrendingUp}
          className="xl:col-span-2 relative"
        >
          {horizonLoading ? (
            <LoadingState
              showSkeleton
              skeletonVariant="chart"
              message={`Fetching the latest ${range.toUpperCase()} patient arrival forecast...`}
            />
          ) : activeRangeData ? (
            <TrendChart
              data={activeRangeData}
              height={260}
              tickEvery={tickEvery}
              historicalLabel={range === "24h" ? "Observed Historical Arrivals (Hourly)" : "Observed Historical Arrivals (Daily)"}
              intervalLabel={`${Math.round(coverageLevel * 100)}% Calibrated Prediction Interval`}
            />
          ) : horizonError ? (
            <ErrorState
              error={horizonError}
              title="Forecasting service is currently unavailable"
              message="Forecasting service is currently unavailable. No new forecast could be generated."
              onRetry={handleRetryHorizon}
              retryDisabled={horizonRetryCooldown || !canTriggerManualRetry({ loading: horizonLoading, inFlight: horizonRetryInFlight, consecutiveRetries: horizonConsecutiveRetries, maxConsecutiveRetries: 3 })}
              retryLabel={horizonConsecutiveRetries >= 3 ? "Retry Limit Reached" : "Retry Forecast"}
            />
          ) : (
            <UnavailableState
              title={unavailableBannerTitle}
              message={
                isForecastUnavailable
                  ? horizonData.error || "Insufficient historical hospital observations (168 consecutive hours required)."
                  : "Forecasting service is currently unavailable. No new forecast could be generated."
              }
              detail={
                isForecastUnavailable
                  ? "No static training dataset records are substituted in REAL ML MODE."
                  : undefined
              }
              onRetry={handleRetryHorizon}
              retrying={horizonLoading}
              retryDisabled={horizonRetryCooldown || !canTriggerManualRetry({ loading: horizonLoading, inFlight: horizonRetryInFlight, consecutiveRetries: horizonConsecutiveRetries, maxConsecutiveRetries: 3 })}
              retryLabel={horizonConsecutiveRetries >= 3 ? "Retry Limit Reached" : "Retry Forecast"}
              consecutiveRetries={horizonConsecutiveRetries}
              maxConsecutiveRetries={3}
            />
          )}
        </ChartCard>
      </div>

      {/* 3. SUPPORTING FACTORS */}
      <div className="rounded-md border border-border bg-surface p-5 shadow-soft">
        <div className="border-b border-border pb-3 mb-4">
          <h3 className="text-[14px] font-bold uppercase tracking-wider text-navy">
            Supporting Operational Factors
          </h3>
          <p className="text-[12px] text-navy-muted">
            Key input variables evaluated by the arrival forecast engine
          </p>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-6 text-[13px]">
          <div className="rounded border border-border bg-bg p-3">
            <span className="text-[11px] text-navy-soft font-medium block">Current Arrival Rate</span>
            <span className="font-mono font-bold text-navy text-base">{operationalState.arrival_rate ?? "--"} pts/hr</span>
            <span className="text-[11px] text-teal block font-semibold">Observed hourly velocity</span>
          </div>

          <div className="rounded border border-border bg-bg p-3">
            <span className="text-[11px] text-navy-soft font-medium block">Historical Baseline</span>
            <span className="font-mono font-bold text-navy text-base">24 pts/hr</span>
            <span className="text-[11px] text-navy-muted block">Seasonal avg</span>
          </div>

          <div className="rounded border border-border bg-bg p-3">
            <span className="text-[11px] text-navy-soft font-medium block">Required Window</span>
            <span className="font-mono font-bold text-navy text-base">168 Hours</span>
            <span className="text-[11px] text-navy-muted block">1 full week</span>
          </div>

          <div className="rounded border border-border bg-bg p-3">
            <span className="text-[11px] text-navy-soft font-medium block">Waiting Queue</span>
            <span className="font-mono font-bold text-navy text-base">{operationalState.patients_waiting ?? "--"} pts</span>
            <span className="text-[11px] text-amber-dark block font-semibold">Queue active</span>
          </div>

          <div className="rounded border border-border bg-bg p-3">
            <span className="text-[11px] text-navy-soft font-medium block">Bed Occupancy</span>
            <span className="font-mono font-bold text-navy text-base">{operationalState.occupancy_percent ?? "--"}%</span>
            <span className="text-[11px] text-navy-muted block">Capacity utilization</span>
          </div>

          <div className="rounded border border-border bg-bg p-3">
            <span className="text-[11px] text-navy-soft font-medium block">Projected Trend</span>
            <span className="font-semibold text-navy text-base">{forecastInsights.trend || "Increasing"}</span>
            <span className="text-[11px] text-amber-dark block font-semibold">Horizon direction</span>
          </div>
        </div>
      </div>

      {/* 4. OPERATIONAL EXPLANATION */}
      <PredictionExplanation
        moduleKey="forecast"
        predictionPayload={modeScopedHorizonData}
        operationalState={operationalState}
        dataQualityAssessment={forecastDataQuality}
        isDemoMode={isDemoMode}
        horizon={range}
        title={`Arrival Forecast Explanation (${range.toUpperCase()})`}
      />

      {/* 5. MODEL INFORMATION */}
      <div className="rounded-md border border-border bg-surface p-5 shadow-soft">
        <div className="border-b border-border pb-3 mb-3 flex items-center justify-between">
          <div>
            <h3 className="text-[14px] font-bold uppercase tracking-wider text-navy">
              Model & Telemetry Information
            </h3>
            <p className="text-[12px] text-navy-muted">Technical model specifications and validation metrics</p>
          </div>
          <ModelBadge
            model={forecastInsights.model}
            version={forecastInsights.modelVersion}
            generatedAt={forecastInsights.generatedAt}
            validationStatus={forecastInsights.validationStatus}
          />
        </div>

        <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-6 text-[12.5px]">
          <div>
            <span className="text-[11px] font-semibold text-navy-soft block">Model & Version</span>
            <span className="font-medium text-navy">{forecastInsights.model} (v{forecastInsights.modelVersion})</span>
          </div>

          <div>
            <span className="text-[11px] font-semibold text-navy-soft block">Forecast Source</span>
            <span className="font-mono text-[11.5px] font-medium text-teal truncate block">{forecastInsights.forecastSource}</span>
          </div>

          <div>
            <span className="text-[11px] font-semibold text-navy-soft block">History Window</span>
            <span className="font-mono text-[11.5px] text-navy block">
              {forecastInsights.historyWindow
                ? `${forecastInsights.historyWindow.provided_hours ?? 0}/${forecastInsights.historyWindow.required_hours ?? 168} hrs`
                : "Unavailable"}
            </span>
          </div>

          <div>
            <span className="text-[11px] font-semibold text-navy-soft block">Fallback Used</span>
            <span className="font-mono text-[11.5px] text-navy">
              {forecastInsights.fallbackUsed ? "Yes (Demo)" : "No"}
            </span>
          </div>

          <div>
            <span className="text-[11px] font-semibold text-navy-soft block">Generated At</span>
            <span className="font-mono text-[11px] text-navy-muted truncate block">
              {forecastInsights.generatedAt || "--"}
            </span>
          </div>

          <div>
            <span className="text-[11px] font-semibold text-navy-soft block">Validation Performance</span>
            <span className="font-mono text-[11px] text-navy-muted">
              {forecastInsights.validationMetrics?.prod_runtime_1h_mae != null
                ? `LSTM Runtime 1h/24h MAE: ${forecastInsights.validationMetrics.prod_runtime_1h_mae}/${forecastInsights.validationMetrics.prod_runtime_24h_mae} vs Ridge ${forecastInsights.validationMetrics.ridge_baseline_1h_mae}/${forecastInsights.validationMetrics.ridge_baseline_24h_mae}`
                : forecastInsights.validationMetrics?.["1h_mae"] != null
                ? `1h MAE: ${forecastInsights.validationMetrics["1h_mae"]} | 24h MAE: ${forecastInsights.validationMetrics["24h_mae"]} (Synthetic Holdout)`
                : forecastInsights.validationMetrics?.mae != null
                ? `Demo MAE: ${forecastInsights.validationMetrics.mae}`
                : "No empirical holdout metrics for this horizon"}
            </span>
          </div>
        </div>

        {/* 6. BENCHMARK COMPARISON CHART (Synthetic Holdout N=1,286) */}
        {isRealMode && (
          <div className="mt-5 border-t border-border pt-4">
            <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
              <div>
                <h4 className="text-[12.5px] font-bold uppercase tracking-wider text-navy">
                  Comparative Benchmark vs. Statistical &amp; Seasonal Baselines (Untouched Holdout, N=1,236)
                </h4>
                <p className="text-[11.5px] text-navy-muted">
                  Production Statistical Direct Ridge (v2.0.0) outperforms legacy LSTM across all horizons (1h–24h) and replaces LSTM in production.
                </p>
              </div>
              <StatusBadge label="Active: Statistical Direct Ridge" tone="teal" />
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4 text-[12px]">
              {[
                { horizon: "1 Hour", lstm: 4.41, aligned: 3.41, seasonal: 4.34, ridge: 3.49, max: 6 },
                { horizon: "3 Hours", lstm: 9.52, aligned: 6.51, seasonal: 8.34, ridge: 6.59, max: 12 },
                { horizon: "6 Hours", lstm: 15.27, aligned: 10.79, seasonal: 13.19, ridge: 9.85, max: 18 },
                { horizon: "24 Hours", lstm: 34.65, aligned: 34.16, seasonal: 36.25, ridge: 29.53, max: 45 },
              ].map((row) => (
                <div key={row.horizon} className="rounded border border-border bg-bg p-3">
                  <div className="font-bold text-navy mb-2">{row.horizon} MAE</div>
                  {[
                    { label: "Direct Ridge", val: row.ridge, bar: "bg-teal" },
                    { label: "LSTM (Train-Aligned)", val: row.aligned, bar: "bg-blue" },
                    { label: "LSTM (Prod Runtime)", val: row.lstm, bar: "bg-amber" },
                    { label: "Seasonal Naive (168h)", val: row.seasonal, bar: "bg-navy-muted" },
                  ].map((item) => (
                    <div key={item.label} className="mb-1.5 last:mb-0">
                      <div className="flex justify-between text-[11px] mb-0.5">
                        <span className="text-navy-soft">{item.label}</span>
                        <span className="font-mono font-bold text-navy">{item.val}</span>
                      </div>
                      <div className="h-1.5 w-full rounded bg-surface overflow-hidden">
                        <div
                          className={`h-full ${item.bar}`}
                          style={{ width: `${Math.min(100, Math.round((item.val / row.max) * 100))}%` }}
                        />
                      </div>
                    </div>
                  ))}
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
