import { useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import {
  AlertTriangle,
  ArrowRight,
  ArrowUpRight,
  ArrowDownRight,
  RefreshCw,
  RotateCcw,
  Play,
  Zap,
  Sliders,
  CheckCircle2,
  Info,
  ShieldAlert,
  Users,
  Clock,
  TrendingUp,
} from "lucide-react";
import PageHeader from "../components/PageHeader";
import StatusBadge from "../components/StatusBadge";
import ModelBadge from "../components/ModelBadge";
import StepperControl from "../components/StepperControl";
import CentralContextBanner from "../components/CentralContextBanner";
import OperationalStatusBanner from "../components/OperationalStatusBanner";
import { LoadingState, ErrorState, DegradedState, EmptyState } from "../components/OperationalStates";
import { canTriggerManualRetry, hasFiniteNumber, isEngineFallbackOrFailed } from "../utils/uiStates";
import PredictionMetadata from "../components/PredictionMetadata";
import DataQualityWarning from "../components/DataQualityWarning";
import PredictionExplanation from "../components/PredictionExplanation";
import { assessModuleDataQuality } from "../utils/dataQuality";
import { validateHospitalOperationalInput } from "../../services/apiError";
import { erflowApi } from "../../services/api";
import { useMode } from "../../context/ModeContext";
import { OperatingModePill } from "../components/OperatingModeIndicator";
import { useERContext } from "../../context/ERContext";

// ─── Preset Scenario Definitions ──────────────────────────────────────────────
const PRESET_SCENARIOS = {
  quiet: {
    label: "Quiet Shift",
    description: "Low arrivals, high bed availability, light triage queue.",
    state: {
      arrival_rate: 10,
      patients_waiting: 5,
      occupancy_percent: 25,
      available_beds: 15,
      available_doctors: 8,
      available_nurses: 12,
      severity_level: 2.0,
      hour_of_day: 3,
      day_of_week: 2,
      month: 7,
    },
  },
  busy: {
    label: "Busy Evening",
    description: "Moderate volume with peak evening arrival velocity.",
    state: {
      arrival_rate: 28,
      patients_waiting: 25,
      occupancy_percent: 78,
      available_beds: 8,
      available_doctors: 5,
      available_nurses: 9,
      severity_level: 3.0,
      hour_of_day: 18,
      day_of_week: 4,
      month: 7,
    },
  },
  surge: {
    label: "Surge Scenario",
    description: "Severe influx, near-capacity occupancy, elevated queue.",
    state: {
      arrival_rate: 52,
      patients_waiting: 58,
      occupancy_percent: 96,
      available_beds: 2,
      available_doctors: 3,
      available_nurses: 5,
      severity_level: 4.2,
      hour_of_day: 20,
      day_of_week: 5,
      month: 7,
    },
  },
};

// ─── Demo-mode deterministic simulation engine ─────────────────────────────────
function computeDemoPredictions(controls) {
  const arr = controls.arrival_rate ?? 28;
  const occ = controls.occupancy_percent ?? 78;
  const wait = controls.patients_waiting ?? 24;
  const beds = controls.available_beds ?? 8;
  const docs = controls.available_doctors ?? 5;
  const nurses = controls.available_nurses ?? 9;
  const acuity = controls.severity_level ?? 3.0;
  const hour = controls.hour_of_day ?? 18;

  const totalStaff = Math.max(1, docs + nurses);
  const ptsPerStaff = wait / totalStaff;
  const ptsPerBed = wait / (Math.max(1, beds) + 1);

  let timeModifier = 0;
  if (hour >= 17 && hour <= 21) timeModifier = 10;
  else if (hour >= 1 && hour <= 5) timeModifier = -15;

  const rawWait =
    12 + wait * 1.2 + arr * 0.5 + ptsPerStaff * 8.0 + ptsPerBed * 6.0 + (acuity - 3.0) * 10.0 + timeModifier;
  const waitTime = Math.max(5, Math.round(rawWait));

  const rawScore = occ * 0.5 + Math.min(40, ptsPerStaff * 12) + (arr / 50) * 20 + (acuity - 3.0) * 5;
  const score = Math.min(100, Math.max(10, Math.round(rawScore)));
  const level = score >= 85 ? "CRITICAL" : score >= 70 ? "HIGH" : score >= 45 ? "MODERATE" : "LOW";
  const isSurge = arr > 40 || occ > 88 || ptsPerStaff > 4.0;

  let pattern_name = "Medium Demand";
  let cluster_id = 1;
  if (arr >= 38 || occ >= 85 || wait >= 35) { pattern_name = "High Demand"; cluster_id = 0; }
  else if (arr <= 15 && occ <= 50 && wait <= 10) { pattern_name = "Low Demand"; cluster_id = 2; }

  const top_factors = [
    { feature: "Patients Waiting", direction: wait > 20 ? "increases" : "decreases", importance: 0.45 },
    { feature: "Occupancy Rate",   direction: occ > 75 ? "increases" : "decreases", importance: 0.25 },
    { feature: "Staffing Load",    direction: ptsPerStaff > 2.5 ? "increases" : "decreases", importance: 0.18 },
    { feature: "Arrival Velocity", direction: arr > 30 ? "increases" : "decreases", importance: 0.12 },
  ];

  const demoIso = new Date().toISOString();
  return {
    overall_pressure_score: score,
    pressure_level: level,
    mode: "DEMO",
    generated_at: demoIso,
    observation_timestamp: controls?.observation_timestamp || null,
    waiting_time:    { waiting_time_minutes: waitTime, trend: arr > 30 || wait > 25 ? "Increasing" : "Stable", model_name: "Scenario Simulator (Demo Formula)", model_version: "demo-1.0.0", mode: "DEMO", generated_at: demoIso, explanation: { top_factors } },
    crowding_risk:   { crowding_level: level, crowding_score: score, model_name: "Scenario Simulator (Demo Formula)", model_version: "demo-1.0.0", mode: "DEMO", generated_at: demoIso, explanation: { top_factors } },
    flow_pattern:    { pattern_name, cluster_id, model_name: "Scenario Simulator (Demo Formula)", model_version: "demo-1.0.0", mode: "DEMO", generated_at: demoIso },
    surge_detection: { status: isSurge ? "ANOMALOUS SURGE DETECTED" : "NORMAL OPERATIONAL LOAD", is_surge: isSurge, severity: isSurge ? (arr > 50 || occ > 90 ? "High" : "Moderate") : "Low", model_name: "Scenario Simulator (Demo Formula)", model_version: "demo-1.0.0", mode: "DEMO", generated_at: demoIso },
    patient_forecast: { horizons: { "3h": Math.round(arr * 2.2) }, model_name: "Scenario Simulator (Demo Formula)", model_version: "demo-1.0.0", mode: "DEMO", generated_at: demoIso },
  };
}

// ─── Helpers ──────────────────────────────────────────────────────────────────
function crowdingTone(level) {
  const l = (level || "").toUpperCase();
  if (l === "CRITICAL" || l === "HIGH") return "red";
  if (l === "MODERATE") return "amber";
  return "green";
}

function DeltaTag({ diff, unit = "", isReverseGood = false }) {
  if (diff === null || diff === undefined) return null;
  const isUp = diff > 0;
  const isDown = diff < 0;

  // For waiting time or pressure score, negative diff (decrease) is good (teal/green)
  let cls = "text-navy-muted";
  if (isReverseGood) {
    cls = isDown ? "text-teal font-bold" : isUp ? "text-amber-dark font-bold" : "text-navy-muted";
  } else {
    cls = isUp ? "text-amber-dark font-bold" : isDown ? "text-teal font-bold" : "text-navy-muted";
  }

  return (
    <span className={`inline-flex items-center gap-0.5 text-[11.5px] ${cls}`}>
      {isUp ? <ArrowUpRight className="h-3 w-3" /> : isDown ? <ArrowDownRight className="h-3 w-3" /> : null}
      {diff > 0 ? `+${diff}` : diff}{unit}
    </span>
  );
}

function BaselineRow({ label, value }) {
  return (
    <div className="flex items-center justify-between border-b border-border py-2 last:border-b-0">
      <span className="text-[12.5px] font-medium text-navy-soft">{label}</span>
      <span className="font-mono text-[13px] font-bold text-navy">{value}</span>
    </div>
  );
}

function CompareRow({ label, baseline, scenario, diff, unit = "", diffUnit = "", isReverseGood = false, isLast = false }) {
  return (
    <div className={`flex flex-col gap-1.5 py-3 sm:grid sm:grid-cols-[1fr_auto_auto_auto] sm:items-center sm:gap-4 sm:py-2.5 ${isLast ? "" : "border-b border-border"}`}>
      <span className="text-[12.5px] font-semibold sm:font-medium text-navy sm:text-navy-soft">{label}</span>
      <div className="flex flex-wrap items-center justify-between gap-2 sm:contents">
        <span className="font-mono text-[12px] text-navy-muted sm:text-right">
          <span className="mr-1 text-[10.5px] font-sans text-navy-soft sm:hidden">Base:</span>
          {baseline}{unit}
        </span>
        <span className="font-mono text-[13px] font-bold text-navy sm:text-right">
          <span className="mr-1 text-[10.5px] font-sans font-normal text-navy-soft sm:hidden">Scenario:</span>
          {scenario}{unit}
        </span>
        <div className="sm:text-right">
          <DeltaTag diff={diff} unit={diffUnit} isReverseGood={isReverseGood} />
        </div>
      </div>
    </div>
  );
}

// ─── Main Component ───────────────────────────────────────────────────────────
export default function ScenarioSimulator() {
  const location = useLocation();
  const navigate = useNavigate();
  const { mode, isRealMode, isDemoMode } = useMode();
  const activeMode = isRealMode ? "REAL" : "DEMO";
  const { predictions, predictionMeta, operationalState } = useERContext();

  const BASELINE_STATE = operationalState;

  // Check if opened from Orchestrator recommendation simulation button
  const passedIntervention = location.state?.intervention || null;
  const passedSuggestedState = location.state?.suggestedState || null;

  const [baselineData, setBaselineData] = useState(
    predictions && predictionMeta?.mode === activeMode ? predictions : null
  );
  const [baselineOrch, setBaselineOrch] = useState(null);
  const [scenarioData, setScenarioData] = useState(null);
  const [scenarioOrch, setScenarioOrch] = useState(null);
  const [scenarioRefreshedAt, setScenarioRefreshedAt] = useState(null);
  const [loadingScenario, setLoadingScenario] = useState(false);
  const [apiError, setApiError] = useState(null);
  const [consecutiveRetries, setConsecutiveRetries] = useState(0);
  const [activePreset, setActivePreset] = useState(passedIntervention ? "intervention" : "custom");
  const [scenarioControls, setScenarioControls] = useState(passedSuggestedState || BASELINE_STATE);
  const scenarioAbortRef = useRef(null);
  const scenarioReqIdRef = useRef(0);
  const activeModeRef = useRef(activeMode);
  activeModeRef.current = activeMode;

  // Clear previous-mode baseline/scenario results immediately when mode flips
  useEffect(() => {
    if (scenarioAbortRef.current) {
      scenarioAbortRef.current.abort();
      scenarioAbortRef.current = null;
    }
    setBaselineData(predictions && predictionMeta?.mode === activeMode ? predictions : null);
    setBaselineOrch(null);
    setScenarioData(null);
    setScenarioOrch(null);
    setApiError(null);
  }, [activeMode]);

  // Initialise baseline predictions & orchestrator pressure score
  useEffect(() => {
    const controller = new AbortController();
    let alive = true;
    const targetMode = activeMode;
    async function init() {
      if (predictions && predictionMeta?.mode === targetMode) {
        setBaselineData(predictions);
      } else {
        setBaselineData(null);
      }
      try {
        if (targetMode === "REAL") {
          const [overviewRes, orchRes] = await Promise.all([
            erflowApi.getDashboardOverview(BASELINE_STATE, { signal: controller.signal }),
            erflowApi.getOrchestratorAnalysis(BASELINE_STATE, { signal: controller.signal }).catch(() => null),
          ]);
          if (alive && !controller.signal.aborted && activeModeRef.current === targetMode) {
            setBaselineData(overviewRes);
            if (orchRes) setBaselineOrch(orchRes);
          }
        } else {
          const demoRes = computeDemoPredictions(BASELINE_STATE);
          if (alive && !controller.signal.aborted && activeModeRef.current === targetMode) {
            setBaselineData(demoRes);
            setBaselineOrch(demoRes);
          }
        }
      } catch {
        /* keep null if aborted or unreachable */
      }
    }
    init();
    return () => {
      alive = false;
      controller.abort();
    };
  }, [activeMode, predictions, predictionMeta?.mode, operationalState]);

  // Run initial simulation on mount or mode change
  useEffect(() => {
    runSimulation(scenarioControls);
  }, [activeMode]);

  async function runSimulation(controls = scenarioControls, options = {}) {
    if (scenarioAbortRef.current) {
      scenarioAbortRef.current.abort();
    }
    const controller = new AbortController();
    scenarioAbortRef.current = controller;
    const reqId = ++scenarioReqIdRef.current;
    const targetMode = activeModeRef.current;

    if (!options.isRetry) {
      setConsecutiveRetries(0);
    }
    setLoadingScenario(true);
    setApiError(null);
    try {
      if (targetMode === "REAL") {
        const [overviewRes, orchRes] = await Promise.all([
          erflowApi.getDashboardOverview(controls, { signal: controller.signal }),
          erflowApi.getOrchestratorAnalysis(controls, { signal: controller.signal }).catch(() => null),
        ]);
        if (
          controller.signal.aborted ||
          reqId !== scenarioReqIdRef.current ||
          activeModeRef.current !== targetMode
        ) {
          return;
        }
        setScenarioData(overviewRes);
        setScenarioRefreshedAt(new Date().toISOString());
        setConsecutiveRetries(0);
        if (orchRes) setScenarioOrch(orchRes);
      } else {
        const demoRes = computeDemoPredictions(controls);
        if (reqId === scenarioReqIdRef.current && activeModeRef.current === targetMode) {
          setScenarioData(demoRes);
          setScenarioRefreshedAt(new Date().toISOString());
          setConsecutiveRetries(0);
          setScenarioOrch(demoRes);
        }
      }
    } catch (err) {
      if (err?.isAborted || err?.name === "AbortError" || controller.signal.aborted) {
        return;
      }
      if (reqId === scenarioReqIdRef.current && activeModeRef.current === targetMode) {
        setApiError(err);
        setScenarioData(null);
        setScenarioOrch(null);
      }
    } finally {
      if (reqId === scenarioReqIdRef.current && activeModeRef.current === targetMode) {
        setLoadingScenario(false);
        if (scenarioAbortRef.current === controller) {
          scenarioAbortRef.current = null;
        }
      }
    }
  }

  function handleRetrySimulation() {
    if (!canTriggerManualRetry({ loading: loadingScenario, consecutiveRetries })) {
      return;
    }
    setConsecutiveRetries((c) => c + 1);
    runSimulation(scenarioControls, { isRetry: true });
  }

  const resetToBaseline = () => {
    setActivePreset("custom");
    setScenarioControls(BASELINE_STATE);
    runSimulation(BASELINE_STATE);
  };

  const applyPreset = (key) => {
    setActivePreset(key);
    const s = PRESET_SCENARIOS[key]?.state;
    if (s) { setScenarioControls(s); runSimulation(s); }
  };

  const updateControl = (field, val) =>
    setScenarioControls((prev) => ({ ...prev, [field]: val }));

  // ── Derived comparison values ──
  const curWait = hasFiniteNumber(baselineData?.waiting_time?.waiting_time_minutes)
    ? Math.round(baselineData.waiting_time.waiting_time_minutes)
    : null;
  const scnWait = hasFiniteNumber(scenarioData?.waiting_time?.waiting_time_minutes)
    ? Math.round(scenarioData.waiting_time.waiting_time_minutes)
    : null;
  const diffWait = curWait != null && scnWait != null ? scnWait - curWait : null;
  const waitImprovePct =
    curWait != null && curWait > 0 && scnWait != null
      ? Math.round(((curWait - scnWait) / curWait) * 100)
      : null;

  const curCrowd = baselineData?.crowding_risk?.crowding_level ?? "--";
  const scnCrowd = scenarioData?.crowding_risk?.crowding_level ?? "--";
  const curScore = baselineData?.crowding_risk?.crowding_score ?? null;
  const scnScore = scenarioData?.crowding_risk?.crowding_score ?? null;
  const diffScore = curScore != null && scnScore != null ? scnScore - curScore : null;

  // Pressure score comparison (never substitute hardcoded scores if engines failed)
  const curPressure = baselineOrch?.overall_pressure_score ?? baselineData?.crowding_risk?.crowding_score ?? null;
  const scnPressure = scenarioOrch?.overall_pressure_score ?? scenarioData?.crowding_risk?.crowding_score ?? null;
  const diffPressure =
    scnPressure != null && curPressure != null ? Number((scnPressure - curPressure).toFixed(1)) : null;

  const partialSimulationEngines = scenarioData?.engine_status
    ? Object.entries(scenarioData.engine_status)
        .filter(([k, s]) => {
          const isForecastHistoryGap =
            k === "forecast" &&
            scenarioData?.forecast?.is_available === false &&
            ["MISSING_HISTORY", "INSUFFICIENT_HISTORY", "EMPTY_HISTORY"].includes(
              scenarioData?.forecast?.error_code
            );
          if (isForecastHistoryGap) return false;
          const engineCheck = isEngineFallbackOrFailed({
            overviewPayload: scenarioData,
            engineKey: k,
            modelPayload: scenarioData?.[k],
          });
          return engineCheck.blocked || s === "failed" || s === "fallback" || s === "unavailable";
        })
        .map(([k]) => k)
    : [];

  // Staff Ratios
  const curDocRatio = Number((BASELINE_STATE.patients_waiting / Math.max(1, BASELINE_STATE.available_doctors)).toFixed(1));
  const scnDocRatio = Number((scenarioControls.patients_waiting / Math.max(1, scenarioControls.available_doctors)).toFixed(1));
  const diffDocRatio = Number((scnDocRatio - curDocRatio).toFixed(1));

  const curNurseRatio = Number(((BASELINE_STATE.patients_waiting + (BASELINE_STATE.occupancy_percent / 100) * 35) / Math.max(1, BASELINE_STATE.available_nurses)).toFixed(1));
  const scnNurseRatio = Number(((scenarioControls.patients_waiting + (scenarioControls.occupancy_percent / 100) * 35) / Math.max(1, scenarioControls.available_nurses)).toFixed(1));
  const diffNurseRatio = Number((scnNurseRatio - curNurseRatio).toFixed(1));

  const curArr = BASELINE_STATE.arrival_rate;
  const scnArr = scenarioControls.arrival_rate;
  const diffArr = scnArr - curArr;

  const curFlow = baselineData?.flow_pattern?.pattern_name ?? "--";
  const scnFlow = scenarioData?.flow_pattern?.pattern_name ?? "--";

  const curSurge = baselineData?.surge_detection?.is_surge ? "Surge" : "Normal";
  const scnSurge = scenarioData?.surge_detection?.is_surge ? "Surge" : "Normal";

  const scenarioValidationCheck = validateHospitalOperationalInput(scenarioControls);
  const scenarioDataQuality = assessModuleDataQuality({
    moduleKey: "scenario_simulator",
    operationalState: scenarioControls,
    predictionPayload: scenarioData?.data_quality ? scenarioData : scenarioData?.waiting_time || scenarioData,
    overviewPayload: scenarioData,
    validationErrors: scenarioValidationCheck.valid ? null : scenarioValidationCheck.errors,
    error: apiError,
    isDemoMode,
  });

  return (
    <div className="flex flex-col gap-6">
      {/* Page Header */}
      <PageHeader
        section="SIMULATION ENGINE"
        title="ER Scenario Simulator"
        subtitle="Test operational interventions, evaluate baseline vs. what-if scenarios, and measure projected workload impact."
        action={<ModelBadge model="Multi-Model Scenario Engine" />}
      />

      <div className="-mt-3 flex justify-end"><OperatingModePill mode={mode} responseMode={predictionMeta?.mode || null} showPathway={false} /></div>
      <CentralContextBanner moduleName="ER Scenario Simulator" />

      {/* Simulation Safety & Operational Isolation Banner */}
      <div className="flex items-center gap-2.5 rounded-lg border border-purple-300 bg-purple-50/70 p-3.5 text-[12px] text-purple-900 shadow-soft">
        <Info className="h-4.5 w-4.5 shrink-0 text-purple-700" />
        <p className="leading-relaxed">
          <strong className="font-bold text-purple-950">Hypothetical Simulation Environment:</strong> Simulation adjustments and projected metrics represent what-if models for exploration only. They do <strong>NOT</strong> alter live hospital operational telemetry or modify real Action Queue task records.
        </p>
      </div>

      {/* Mode / error banners */}
      {isRealMode && apiError && (
        <ErrorState
          error={apiError}
          title="Scenario Simulation Service Failed"
          onRetry={handleRetrySimulation}
          retryDisabled={!canTriggerManualRetry({ loading: loadingScenario, consecutiveRetries })}
          retryLabel={consecutiveRetries >= 3 ? "Retry Limit Reached" : "Retry Simulation"}
        />
      )}

      {isRealMode && !apiError && partialSimulationEngines.length > 0 && (
        <DegradedState
          variant="partial"
          affectedItems={partialSimulationEngines}
          message="Some simulation prediction engines returned degraded or fallback results. Impact comparison may be incomplete."
        />
      )}

      <PredictionMetadata
        source={
          scenarioData
            ? scenarioData.waiting_time?.model_name
              ? `Scenario Simulator (${scenarioData.waiting_time.model_name})`
              : isDemoMode
                ? "Scenario Simulator (Demo Formula)"
                : null
            : null
        }
        version={scenarioData?.model_versions?.waiting_time || scenarioData?.waiting_time?.model_version || (isDemoMode ? "demo-1.0.0" : null)}
        validationStatus={isRealMode ? scenarioData?.validation_statuses?.waiting_time || scenarioData?.waiting_time?.validation_status : null}
        mode={activeMode}
        responseMode={scenarioData?.mode || (scenarioData && isDemoMode ? "DEMO" : null)}
        generatedAt={scenarioData?.generated_at ?? null}
        observationTimestamp={scenarioData?.observation_timestamp || scenarioData?.forecast?.observation_timestamp || null}
        forecastTargetTimestamp={scenarioData?.forecast_target_timestamp || scenarioData?.forecast?.forecast_target_timestamp || null}
        lastRefreshedAt={scenarioRefreshedAt}
        freshnessThresholds={scenarioData?.freshness_thresholds}
      />

      <DataQualityWarning assessment={scenarioDataQuality} />

      {/* SPECIAL INTERVENTION BANNER (When launched from Orchestrator Recommendation) */}
      {passedIntervention && (
        <div className="rounded-lg border border-blue/40 bg-blue-tint/60 p-4 shadow-soft">
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between border-b border-blue/20 pb-3">
            <div className="flex items-center gap-2.5">
              <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-blue text-white font-bold">
                ⚡
              </span>
              <div>
                <div className="flex items-center gap-2">
                  <span className="rounded bg-blue px-2 py-0.5 text-[10px] font-bold uppercase text-white">
                    WHAT-IF SIMULATION (HYPOTHETICAL)
                  </span>
                  <span className="font-mono text-[11px] font-bold text-blue uppercase">
                    {passedIntervention.category}
                  </span>
                </div>
                <h3 className="text-[15px] font-bold text-navy mt-0.5">
                  Testing Recommendation: {passedIntervention.title}
                </h3>
              </div>
            </div>

            <button
              type="button"
              onClick={() => navigate("/dashboard/orchestrator")}
              className="inline-flex items-center gap-1 text-[12px] font-semibold text-blue hover:text-blue-dark"
            >
              ← Back to Command Center
            </button>
          </div>

          <div className="mt-3 text-[12.5px] text-navy">
            <p className="font-medium">
              <strong className="text-blue-dark">Suggested Action:</strong> {passedIntervention.recommended_action}
            </p>
            <p className="mt-1 text-[11.5px] text-navy-soft">
              Scenario controls below have been pre-populated with suggested intervention deltas. Projections are purely hypothetical and do not alter actual department action queue records. Click <strong>"Run Scenario"</strong> to evaluate projected workload improvement.
            </p>
          </div>
        </div>
      )}

      {/* STEP 1 & STEP 2: Baseline vs Scenario Inputs */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* STEP 1: CURRENT BASELINE */}
        <div className="lg:col-span-4">
          <div className="dashboard-surface p-5 sm:p-6 h-full flex flex-col">
            <div className="flex items-center justify-between border-b border-border pb-3 mb-3">
              <div>
                <span className="text-[10.5px] font-bold uppercase tracking-wider text-navy-soft block">
                  STEP 1
                </span>
                <h3 className="text-[14px] font-bold text-navy">Current Baseline</h3>
              </div>
              <StatusBadge label="Live Telemetry" tone="teal" />
            </div>

            <div className="flex-1 flex flex-col justify-between">
              <div>
                <BaselineRow label="Occupancy" value={`${BASELINE_STATE.occupancy_percent}%`} />
                <BaselineRow label="Patients waiting" value={`${BASELINE_STATE.patients_waiting} pts`} />
                <BaselineRow label="Available beds" value={`${BASELINE_STATE.available_beds} beds`} />
                <BaselineRow label="Active physicians" value={`${BASELINE_STATE.available_doctors} MD/DO`} />
                <BaselineRow label="Active nurses" value={`${BASELINE_STATE.available_nurses} RN`} />
                <BaselineRow label="Arrival velocity" value={`${BASELINE_STATE.arrival_rate} pts/hr`} />
                <BaselineRow label="Acuity level" value={`ESI ${BASELINE_STATE.severity_level?.toFixed(1)}`} />
              </div>

              <div className="mt-4 pt-3 border-t border-border grid grid-cols-2 gap-2.5">
                <div className="rounded-2xl border border-border bg-white/75 p-3">
                  <span className="text-[10.5px] font-semibold text-navy-soft block">Baseline Wait</span>
                  <span className="text-lg font-extrabold text-navy tabular-nums">
                    {curWait != null ? `${curWait} min` : "--"}
                  </span>
                </div>
                <div className="rounded-2xl border border-border bg-white/75 p-3">
                  <span className="text-[10.5px] font-semibold text-navy-soft block">Crowding Risk</span>
                  <span className="text-lg font-extrabold text-navy">{curCrowd}</span>
                </div>
              </div>
            </div>
          </div>
        </div>

        {/* STEP 2: SCENARIO INTERVENTION CONTROLS */}
        <div className="lg:col-span-8">
          <div className="dashboard-surface p-5 sm:p-6 h-full flex flex-col">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between border-b border-border pb-3 mb-4">
              <div>
                <span className="text-[10.5px] font-bold uppercase tracking-wider text-navy-soft block">
                  STEP 2
                </span>
                <h3 className="text-[14px] font-bold text-navy">Simulated Intervention Controls</h3>
                <p className="text-[12px] text-navy-muted mt-0.5">
                  Modify staffing, bed capacity, or queue parameters to simulate operational changes.
                </p>
              </div>

              {/* Preset quick-select */}
              <div className="flex items-center gap-1.5 flex-wrap shrink-0">
                <button
                  type="button"
                  onClick={resetToBaseline}
                  className="inline-flex min-h-9 sm:min-h-0 items-center gap-1 rounded-full border border-border bg-white/80 px-3 py-1.5 text-[11.5px] font-semibold text-navy-muted hover:bg-white hover:text-navy transition-colors"
                >
                  <RotateCcw className="h-3 w-3" /> Reset
                </button>
                {Object.keys(PRESET_SCENARIOS).map((key) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => applyPreset(key)}
                    className={`min-h-9 sm:min-h-0 rounded-full border px-3 py-1.5 text-[11.5px] font-semibold transition-colors ${
                      activePreset === key
                        ? "border-teal bg-teal-tint text-[#003C50]"
                        : "border-border bg-white/80 text-navy-muted hover:bg-white hover:text-navy"
                    }`}
                  >
                    {PRESET_SCENARIOS[key].label}
                  </button>
                ))}
              </div>
            </div>

            {/* Input grid */}
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 sm:gap-4 lg:grid-cols-4 flex-1">
              <StepperControl
                label="Available Physicians"
                unit="MD"
                value={scenarioControls.available_doctors}
                onChange={(v) => updateControl("available_doctors", v)}
                min={1} max={25} step={1}
              />
              <StepperControl
                label="Available Nurses"
                unit="RN"
                value={scenarioControls.available_nurses}
                onChange={(v) => updateControl("available_nurses", v)}
                min={1} max={40} step={1}
              />
              <StepperControl
                label="Available Beds"
                unit="beds"
                value={scenarioControls.available_beds}
                onChange={(v) => updateControl("available_beds", v)}
                min={0} max={50} step={1}
              />
              <StepperControl
                label="Patients Waiting"
                unit="pts"
                value={scenarioControls.patients_waiting}
                onChange={(v) => updateControl("patients_waiting", v)}
                min={0} max={150} step={1}
              />
              <StepperControl
                label="Occupancy"
                unit="%"
                value={scenarioControls.occupancy_percent}
                onChange={(v) => updateControl("occupancy_percent", v)}
                min={0} max={100} step={1}
              />
              <StepperControl
                label="Expected Arrivals"
                unit="pts/hr"
                value={scenarioControls.arrival_rate}
                onChange={(v) => updateControl("arrival_rate", v)}
                min={0} max={100} step={1}
              />
              <StepperControl
                label="Patient Acuity"
                unit="lvl"
                value={scenarioControls.severity_level}
                onChange={(v) => updateControl("severity_level", v)}
                min={1.0} max={5.0} step={0.1}
              />
              <StepperControl
                label="Hour of Day"
                unit=":00"
                value={scenarioControls.hour_of_day}
                onChange={(v) => updateControl("hour_of_day", v)}
                min={0} max={23} step={1}
              />
            </div>

            {/* STEP 3: RUN SIMULATION */}
            <div className="mt-5 pt-4 border-t border-border flex items-center justify-between gap-4">
              <div className="flex items-center gap-2">
                <span className="rounded bg-amber-tint border border-amber/30 px-2 py-0.5 text-[10px] font-bold uppercase text-amber-dark">
                  SIMULATION / WHAT-IF
                </span>
                <p className="text-[12px] text-navy-muted">
                  Simulated values are model projections for operational planning.
                </p>
              </div>
              <button
                type="button"
                onClick={() => runSimulation()}
                disabled={loadingScenario}
                className="inline-flex items-center gap-2 rounded-full bg-teal px-6 py-2.5 text-[13.5px] font-bold text-white shadow-soft hover:bg-blue-dark disabled:opacity-50 disabled:cursor-not-allowed transition-colors shrink-0"
              >
                {loadingScenario ? (
                  <>
                    <RefreshCw className="h-4 w-4 animate-spin" />
                    Running simulation…
                  </>
                ) : (
                  <>
                    <Play className="h-4 w-4 fill-white" />
                    Run Scenario
                  </>
                )}
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* STEP 4: PROJECTED IMPACT & BASELINE VS SIMULATION COMPARISON */}
      {loadingScenario && !scenarioData ? (
        <LoadingState
          showSkeleton
          skeletonVariant="cards"
          message="Running isolated what-if scenario simulation against prediction engines..."
        />
      ) : !scenarioData && !apiError ? (
        <EmptyState
          title="No scenario simulation generated yet"
          description="Adjust capacity or arrival parameters above and click Run Scenario to compute projected impact."
        />
      ) : scenarioData && (
        <div className="flex flex-col gap-5">
          {/* POTENTIAL IMPROVEMENT SUMMARY BANNER */}
          <div className="rounded-lg border border-teal/40 bg-teal-tint/50 p-4 shadow-soft">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex items-center gap-3">
                <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-teal text-white">
                  <TrendingUp className="h-5 w-5" />
                </span>
                <div>
                  <div className="flex items-center gap-2">
                    <span className="text-[10.5px] font-bold uppercase tracking-wider text-teal-dark">
                      POTENTIAL OPERATIONAL IMPROVEMENT
                    </span>
                    <span className="rounded bg-teal/20 px-2 py-0.5 font-mono text-[10px] font-bold text-teal-dark">
                      SIMULATION / WHAT-IF
                    </span>
                  </div>
                  <h3 className="text-base font-bold text-navy mt-0.5">
                    Operational Strain Reduction Summary
                  </h3>
                </div>
              </div>

              {diffWait !== null && (
                <div className="flex items-center gap-4 border-t border-teal/20 pt-2 sm:border-t-0 sm:pt-0">
                  <div className="text-right">
                    <span className="text-[11px] font-semibold text-navy-soft block">Wait Time Delta</span>
                    <span className="font-mono text-lg font-bold text-teal">
                      {diffWait < 0 ? `↓ ${Math.abs(diffWait)} min` : diffWait > 0 ? `↑ ${diffWait} min` : "No Change"}
                      {waitImprovePct !== null && diffWait < 0 && (
                        <span className="text-xs font-semibold text-teal-dark ml-1">({waitImprovePct}% improvement)</span>
                      )}
                    </span>
                  </div>
                  {diffPressure !== null && (
                    <div className="text-right border-l border-teal/20 pl-4">
                      <span className="text-[11px] font-semibold text-navy-soft block">Pressure Index</span>
                      <span className="font-mono text-lg font-bold text-navy">
                        {curPressure} → {scnPressure}
                        <span className="text-xs font-semibold text-teal-dark ml-1">({diffPressure} pts)</span>
                      </span>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>

          {/* Primary impact metrics */}
          <div className="dashboard-surface p-5 sm:p-6">
            <div className="flex items-center justify-between border-b border-border pb-3 mb-4">
              <h3 className="text-[16px] font-bold text-navy">
                Projected Operational Impact
              </h3>
              <span className="rounded-full border border-amber/40 bg-amber-tint px-3 py-1 text-[11px] font-bold text-amber-dark uppercase">
                SIMULATION / WHAT-IF
              </span>
            </div>

            <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-5 sm:gap-4">
              {/* Waiting Time */}
              <div className="rounded-2xl border border-border bg-white/75 p-4 flex flex-col gap-1">
                <span className="text-[11px] font-bold uppercase tracking-wider text-navy-soft">Waiting Time</span>
                <span className="font-mono text-2xl font-bold text-navy mt-1">
                  {scnWait != null ? `${scnWait} min` : "--"}
                </span>
                <div className="flex items-center gap-2 mt-1">
                  <span className="text-[11px] text-navy-muted">Baseline {curWait != null ? `${curWait} min` : "--"}</span>
                  <DeltaTag diff={diffWait} unit=" min" isReverseGood={true} />
                </div>
              </div>

              {/* Crowding Risk */}
              <div className="rounded-2xl border border-border bg-white/75 p-4 flex flex-col gap-1">
                <span className="text-[11px] font-bold uppercase tracking-wider text-navy-soft">Crowding Risk</span>
                <div className="mt-1">
                  <StatusBadge label={scnCrowd} tone={crowdingTone(scnCrowd)} size="lg" />
                </div>
                <div className="flex items-center gap-2 mt-1">
                  <span className="text-[11px] text-navy-muted">Baseline {curCrowd}</span>
                  <DeltaTag diff={diffScore} unit=" pts" isReverseGood={true} />
                </div>
              </div>

              {/* Arrival Rate */}
              <div className="rounded-2xl border border-border bg-white/75 p-4 flex flex-col gap-1">
                <span className="text-[11px] font-bold uppercase tracking-wider text-navy-soft">Arrival Rate</span>
                <span className="font-mono text-2xl font-bold text-navy mt-1">{scnArr} /hr</span>
                <div className="flex items-center gap-2 mt-1">
                  <span className="text-[11px] text-navy-muted">Baseline {curArr} /hr</span>
                  <DeltaTag diff={diffArr} unit=" /hr" />
                </div>
              </div>

              {/* Flow Pattern */}
              <div className="rounded border border-border bg-bg p-3.5 flex flex-col gap-1">
                <span className="text-[11px] font-bold uppercase tracking-wider text-navy-soft">Flow Pattern</span>
                <span className="font-mono text-sm font-bold text-navy mt-1 leading-snug">{scnFlow}</span>
                <div className="flex items-center gap-1 mt-1">
                  <span className="text-[11px] text-navy-muted">from</span>
                  <span className="text-[11px] font-medium text-navy-soft">{curFlow}</span>
                </div>
              </div>

              {/* Surge Status */}
              <div className="rounded border border-border bg-bg p-3.5 flex flex-col gap-1">
                <span className="text-[11px] font-bold uppercase tracking-wider text-navy-soft">Surge Status</span>
                <div className="mt-1">
                  <StatusBadge
                    label={scnSurge}
                    tone={scnSurge === "Surge" ? "red" : "green"}
                    size="lg"
                  />
                </div>
                <div className="flex items-center gap-1 mt-1">
                  <span className="text-[11px] text-navy-muted">Baseline: {curSurge}</span>
                </div>
              </div>
            </div>
          </div>

          {/* Side-by-side comparison table */}
          <div className="dashboard-surface p-5 sm:p-6">
            <h3 className="text-[16px] font-bold text-navy border-b border-border pb-3 mb-1">
              Baseline vs Scenario Comparison
            </h3>

            {/* Column headers (desktop/tablet) */}
            <div className="hidden sm:grid sm:grid-cols-[1fr_auto_auto_auto] items-center gap-4 py-2 border-b border-border">
              <span className="text-[11px] font-bold uppercase tracking-wider text-navy-soft">Metric</span>
              <span className="text-[11px] font-bold uppercase tracking-wider text-navy-soft text-right">Baseline</span>
              <span className="text-[11px] font-bold uppercase tracking-wider text-navy-soft text-right">Scenario (What-If)</span>
              <span className="text-[11px] font-bold uppercase tracking-wider text-navy-soft text-right">Change</span>
            </div>

            <CompareRow
              label="Overall Department Pressure Score"
              baseline={curPressure}
              scenario={scnPressure}
              diff={diffPressure}
              unit=" / 100"
              diffUnit=" pts"
              isReverseGood={true}
            />

            <CompareRow
              label="Expected Waiting Time"
              baseline={curWait != null ? curWait : "--"}
              scenario={scnWait != null ? scnWait : "--"}
              diff={diffWait}
              unit=" min"
              diffUnit=" min"
              isReverseGood={true}
            />

            <CompareRow
              label="Crowding Risk Score"
              baseline={curScore != null ? curScore : "--"}
              scenario={scnScore != null ? scnScore : "--"}
              diff={diffScore}
              unit=" / 100"
              diffUnit=" pts"
              isReverseGood={true}
            />

            <CompareRow
              label="Physician Workload Ratio"
              baseline={`${curDocRatio} pts/MD`}
              scenario={`${scnDocRatio} pts/MD`}
              diff={diffDocRatio}
              diffUnit=" pts/MD"
              isReverseGood={true}
            />

            <CompareRow
              label="Nursing Workload Ratio"
              baseline={`${curNurseRatio} pts/RN`}
              scenario={`${scnNurseRatio} pts/RN`}
              diff={diffNurseRatio}
              diffUnit=" pts/RN"
              isReverseGood={true}
            />

            <CompareRow
              label="Bed Occupancy"
              baseline={BASELINE_STATE.occupancy_percent}
              scenario={scenarioControls.occupancy_percent}
              diff={scenarioControls.occupancy_percent - BASELINE_STATE.occupancy_percent}
              unit="%"
              diffUnit="%"
              isReverseGood={true}
            />

            <CompareRow
              label="Available Staffed Beds"
              baseline={`${BASELINE_STATE.available_beds} beds`}
              scenario={`${scenarioControls.available_beds} beds`}
              diff={scenarioControls.available_beds - BASELINE_STATE.available_beds}
              diffUnit=" beds"
            />

            <CompareRow
              label="Patient Arrival Velocity"
              baseline={`${curArr} /hr`}
              scenario={`${scnArr} /hr`}
              diff={diffArr}
              diffUnit=" /hr"
            />

            <CompareRow
              label="Flow Regime Cluster"
              baseline={curFlow}
              scenario={scnFlow}
              diff={null}
              isLast={true}
            />
          </div>

          {/* Plain-Language What-If Scenario Explanation */}
          <PredictionExplanation
            moduleKey="scenario_simulator"
            predictionPayload={scenarioData}
            baselinePayload={baselineData}
            operationalState={scenarioControls}
            baselineState={BASELINE_STATE}
            dataQualityAssessment={scenarioDataQuality}
            isDemoMode={isDemoMode}
            title="What-If Scenario Explanation"
          />

          {/* Safety Disclaimer for Simulation */}
          <div className="rounded-md border border-border bg-bg p-3.5 text-[11.5px] text-navy-soft flex items-center gap-2">
            <Info className="h-4 w-4 text-blue shrink-0" />
            <span>
              <strong className="text-navy uppercase">SIMULATION / WHAT-IF NOTICE:</strong> These values represent model-projected outcomes for resource management planning. They do not constitute actual patient records or guaranteed future clinical outcomes.
            </span>
          </div>
        </div>
      )}
    </div>
  );
}
