import { DATA_QUALITY_STATUS } from "./dataQuality.js";

function formatNumberSafe(val, digits = 0) {
  if (val === null || val === undefined || val === "") return null;
  const num = Number(val);
  if (!Number.isFinite(num)) return null;
  return digits > 0 ? Number(num.toFixed(digits)) : Math.round(num);
}

/**
 * Normalize verified model feature attribution entries without ever fabricating
 * missing attributions or turning statistical weights into causal claims.
 */
export function extractVerifiedAttributions(predictionPayload) {
  if (!predictionPayload || typeof predictionPayload !== "object") {
    return { available: false, items: [] };
  }
  const exp = predictionPayload.explanation;
  if (!exp || typeof exp !== "object") {
    return { available: false, items: [] };
  }

  const rawList = Array.isArray(exp.top_contributing_features)
    ? exp.top_contributing_features
    : Array.isArray(exp.top_factors)
    ? exp.top_factors
    : [];

  const validItems = rawList
    .filter((f) => f && typeof f === "object" && f.feature)
    .map((f) => {
      const hasContrib = f.contribution !== undefined && f.contribution !== null && Number.isFinite(Number(f.contribution));
      const hasImportance = f.importance !== undefined && f.importance !== null && Number.isFinite(Number(f.importance));
      const dir = String(f.direction || "").toLowerCase();
      const increases = dir.includes("increase") || (hasContrib && Number(f.contribution) > 0);
      return {
        feature: String(f.feature),
        associationDirection: increases ? "associated_higher" : "associated_lower",
        associationText: increases
          ? `${f.feature} is associated with higher predicted strain in historical patterns.`
          : `${f.feature} is associated with lower predicted strain in historical patterns.`,
        rawContribution: hasContrib ? Number(f.contribution) : null,
        rawImportance: hasImportance ? Number(f.importance) : null,
      };
    });

  return {
    available: validItems.length > 0,
    items: validItems,
  };
}

function buildInputObservationsSummary(operationalState) {
  if (!operationalState || typeof operationalState !== "object") {
    return "Operational department snapshot was not supplied.";
  }
  const parts = [];
  const occ = formatNumberSafe(operationalState.occupancy_percent);
  const arr = formatNumberSafe(operationalState.arrival_rate);
  const waitPts = formatNumberSafe(operationalState.patients_waiting);
  const beds = formatNumberSafe(operationalState.available_beds);
  const docs = formatNumberSafe(operationalState.available_doctors);
  const nurses = formatNumberSafe(operationalState.available_nurses);

  if (occ !== null) parts.push(`${occ}% bed occupancy`);
  if (waitPts !== null) parts.push(`${waitPts} patients waiting`);
  if (arr !== null) parts.push(`${arr} patients/hr current arrival rate`);
  if (beds !== null) parts.push(`${beds} available beds`);
  if (docs !== null && nurses !== null) parts.push(`${docs} physicians and ${nurses} nurses on shift`);

  return parts.length > 0
    ? `Observed inputs include ${parts.join(", ")}.`
    : "Required department input measurements are unavailable or incomplete.";
}

function appendMissingCaveat(baseText, dataQualityAssessment) {
  if (!dataQualityAssessment || dataQualityAssessment.isComplete) {
    return baseText;
  }
  const missing = dataQualityAssessment.missingSignals || [];
  const missingNote =
    missing.length > 0
      ? ` Missing or unavailable information: ${missing.join(", ")}.`
      : " Some supporting data or historical observations are incomplete.";
  return `${baseText}${missingNote}`;
}

/**
 * Build a nontechnical, non-causal, non-prescriptive explanation tailored to hospital administrators,
 * alongside an optional technical details object for engineers and analysts.
 */
export function buildPredictionExplanation({
  moduleKey,
  predictionPayload = null,
  operationalState = null,
  baselineState = null,
  baselinePayload = null,
  dataQualityAssessment = null,
  isDemoMode = false,
  horizon = "24h",
} = {}) {
  const modeLabel = isDemoMode ? "DEMO SIMULATION" : "REAL OPERATING PATHWAY";
  const isPartial = Boolean(dataQualityAssessment && dataQualityAssessment.status === DATA_QUALITY_STATUS.PARTIAL);
  const isMissingData = Boolean(
    dataQualityAssessment &&
      (dataQualityAssessment.status === DATA_QUALITY_STATUS.MISSING_REQUIRED ||
        dataQualityAssessment.status === DATA_QUALITY_STATUS.UNAVAILABLE ||
        dataQualityAssessment.status === DATA_QUALITY_STATUS.INSUFFICIENT_HISTORY)
  );

  const demoDisclaimer = isDemoMode
    ? "Demo simulation active: estimates below illustrate simulated behavior and do not reflect live hospital predictions."
    : null;

  // 1. PATIENT ARRIVAL FORECAST
  if (moduleKey === "forecast" || moduleKey === "patient_volume") {
    const horizonName = horizon === "7d" ? "next 7 days" : horizon === "30d" ? "next 30 days" : "next 24 hours";
    const isAvail = predictionPayload && predictionPayload.is_available !== false;
    const totalArrivals =
      formatNumberSafe(predictionPayload?.predicted_arrivals) ??
      formatNumberSafe(predictionPayload?.horizons?.total_24h) ??
      formatNumberSafe(predictionPayload?.horizons?.total_7d) ??
      formatNumberSafe(predictionPayload?.horizons?.total_30d);

    const peakRate = formatNumberSafe(predictionPayload?.predicted_peak_rate, 1);
    const peakTime = predictionPayload?.predicted_peak_time;
    const iv = predictionPayload?.prediction_interval;
    const hasInterval = Boolean(iv && iv.is_available && iv.lower !== null && iv.upper !== null);
    const covPct = iv?.nominal_coverage ? Math.round(iv.nominal_coverage * 100) : 90;

    const hw = predictionPayload?.history_window;
    const obsHours = hw?.provided_hours ?? null;
    const reqHours = hw?.required_hours ?? 168;

    let whatPredicted;
    if (!isAvail || totalArrivals === null) {
      whatPredicted = `An arrival estimate for the ${horizonName} is currently unavailable.`;
    } else {
      whatPredicted = `The model estimates approximately ${totalArrivals} arrivals during the selected ${horizonName} forecast period.`;
      if (peakRate !== null && peakTime) {
        whatPredicted += ` Peak arrival volume is estimated near ${peakRate} ${horizon === "24h" ? "patients/hour" : "patients/day"} around ${peakTime}.`;
      }
      if (hasInterval) {
        whatPredicted += ` Expected range (${covPct}% historical error interval): ${Math.round(iv.lower)} to ${Math.round(iv.upper)} arrivals.`;
      }
    }

    const supportingInfo = isDemoMode
      ? "Supported by an explicitly configured demonstration hourly arrival baseline rather than live hospital history."
      : obsHours !== null
      ? `Supported by ${obsHours} hours of recorded patient arrival history (out of ${reqHours} required hours). ${buildInputObservationsSummary(operationalState)}`
      : `Supported by hospital arrival history when available. ${buildInputObservationsSummary(operationalState)}`;

    const contributingConditions = isAvail
      ? "Forecast estimates reflect recurring time-of-day, day-of-week, and recent 1-week arrival volume trends observed in historical data (statistical patterns rather than causal guarantees)."
      : "No forecast drivers can be reported because required historical arrival records are absent or incomplete.";

    let uncertainties = hasInterval
      ? `The ${Math.round(iv.lower)}–${Math.round(iv.upper)} range reflects how widely past out-of-sample predictions differed from actual arrivals; sudden community events or ambulance diversions are not modeled.`
      : iv?.unavailable_reason
      ? `Expected range is unavailable: ${iv.unavailable_reason}`
      : "Empirical prediction bounds are unavailable for this horizon or mode.";
    if (isPartial || isMissingData) {
      uncertainties = appendMissingCaveat(uncertainties, dataQualityAssessment);
    }

    const nextConsiderations = isAvail
      ? "Operational leaders may review staffing rosters and bed-turnover readiness ahead of projected higher-volume hours as part of routine shift planning."
      : "Managers may wish to verify the arrival history feed before relying on automated volume projections for staffing decisions.";

    const vm = predictionPayload?.validation_metrics;
    const technicalMetrics = [
      { label: "Prediction Model", value: predictionPayload?.model_name || "Unavailable" },
      { label: "Model Version", value: predictionPayload?.model_version || "Unavailable" },
      { label: "Forecast Source", value: predictionPayload?.forecast_source || "Unavailable" },
      { label: "History Window", value: obsHours !== null ? `${obsHours} / ${reqHours} hrs` : "Unavailable" },
      { label: "Uncertainty Method", value: predictionPayload?.uncertainty_method || "Not applied" },
      {
        label: "Empirical Coverage",
        value: iv?.empirical_coverage != null ? `${(iv.empirical_coverage * 100).toFixed(1)}% (n=${iv.calibration_sample_count ?? "?"})` : "Unavailable",
      },
      {
        label: "Holdout Benchmark Error",
        value: vm?.ridge_baseline_1h_mae != null ? `1h MAE ${vm.ridge_baseline_1h_mae} / 24h MAE ${vm.ridge_baseline_24h_mae}` : "Unavailable",
      },
    ];

    return {
      moduleKey,
      modeLabel,
      demoDisclaimer,
      isPartial,
      isMissingData,
      attributionAvailable: false,
      sections: {
        whatPredicted,
        supportingInfo,
        contributingConditions,
        uncertainties,
        nextConsiderations,
      },
      epistemicLabels: {
        prediction: "Forecast Estimate",
        observation: "Recorded Arrival History",
        association: "Historical Time-of-Day & Trend Association",
        consideration: "Non-Prescriptive Shift Planning Consideration",
      },
      technicalMetrics,
    };
  }

  // 2. CROWDING RISK
  if (moduleKey === "crowding_risk") {
    const level = predictionPayload?.crowding_level;
    const score = formatNumberSafe(predictionPayload?.crowding_score);
    const windowStr = predictionPayload?.expected_window || "upcoming 3 hours";
    const attr = extractVerifiedAttributions(predictionPayload);

    const whatPredicted =
      level && score !== null
        ? `The system estimates ${level.toUpperCase()} department crowding pressure (${score}/100 index) for the ${windowStr} window.`
        : "Crowding risk level is currently unavailable or awaiting backend evaluation.";

    const supportingInfo = buildInputObservationsSummary(operationalState);

    let contributingConditions;
    if (attr.available) {
      const topList = attr.items.slice(0, 3).map((i) => i.associationText).join(" ");
      contributingConditions = `Model attribution indicates statistical associations (not proven causation): ${topList}`;
    } else {
      contributingConditions =
        "Detailed model feature attribution is unavailable for this crowding prediction; no contributor rankings were fabricated.";
    }

    let uncertainties =
      "Crowding index values summarize statistical patterns from training records and may shift rapidly with ambulance arrivals or inpatient discharge delays.";
    uncertainties = appendMissingCaveat(uncertainties, dataQualityAssessment);

    const nextConsiderations =
      level === "CRITICAL" || level === "HIGH" || level === "High" || level === "Critical"
        ? "Operational managers may consider reviewing bed-turnover bottlenecks, inpatient transfer queues, and upcoming shift coverage with charge nurses."
        : "Operational teams may continue standard department monitoring and periodically review waiting-room volume.";

    const probs = predictionPayload?.probabilities;
    const technicalMetrics = [
      { label: "Model", value: predictionPayload?.model_name || "Unavailable" },
      { label: "Version", value: predictionPayload?.model_version || "Unavailable" },
      { label: "Risk Index", value: score !== null ? `${score} / 100` : "Unavailable" },
      {
        label: "Class Probabilities",
        value: probs ? Object.entries(probs).map(([k, v]) => `${k}: ${Math.round(Number(v) * 100)}%`).join(", ") : "Unavailable",
      },
      {
        label: "TreeSHAP Attributions",
        value: attr.available ? attr.items.map((i) => `${i.feature} (${i.rawContribution ?? i.rawImportance ?? "verified"})`).join("; ") : "Unavailable",
      },
    ];

    return {
      moduleKey,
      modeLabel,
      demoDisclaimer,
      isPartial,
      isMissingData,
      attributionAvailable: attr.available,
      sections: {
        whatPredicted,
        supportingInfo,
        contributingConditions,
        uncertainties,
        nextConsiderations,
      },
      epistemicLabels: {
        prediction: "Crowding Strain Estimate",
        observation: "Department Occupancy & Staffing Snapshot",
        association: attr.available ? "Statistical Feature Association" : "Attribution Unavailable",
        consideration: "Operational Review Consideration",
      },
      technicalMetrics,
    };
  }

  // 3. WAITING TIME
  if (moduleKey === "waiting_time") {
    const waitMin = formatNumberSafe(predictionPayload?.waiting_time_minutes);
    const pred1h = formatNumberSafe(predictionPayload?.predicted_1h);
    const predPeak = formatNumberSafe(predictionPayload?.predicted_peak);
    const trend = predictionPayload?.trend;
    const attr = extractVerifiedAttributions(predictionPayload);

    const whatPredicted =
      waitMin !== null
        ? `The model estimates an average triage wait of approximately ${waitMin} minutes${pred1h !== null ? ` (${pred1h} minutes projected in 1 hour` : ""}${predPeak !== null ? `; shift peak near ${predPeak} minutes)` : pred1h !== null ? ")" : ""}. Overall trend is ${trend || "unchanged"}.`
        : "Expected waiting time could not be calculated from available observations.";

    const supportingInfo = buildInputObservationsSummary(operationalState);

    const contributingConditions = attr.available
      ? `Observed statistical associations (not causal proof): ${attr.items.slice(0, 3).map((i) => i.associationText).join(" ")}`
      : "Model feature attribution is unavailable for this waiting-time estimate; displayed department counts reflect inputs only.";

    let uncertainties =
      "Individual patient wait times vary substantially by clinical acuity (triage priority), and sudden high-acuity arrivals can extend delays for lower-acuity visits.";
    uncertainties = appendMissingCaveat(uncertainties, dataQualityAssessment);

    const nextConsiderations =
      trend === "Increasing"
        ? "Department leaders may consider evaluating intake workflow pacing and staffing flexibility alongside clinical triage priorities."
        : "Teams may continue routine triage queue monitoring.";

    const technicalMetrics = [
      { label: "Model", value: predictionPayload?.model_name || "Unavailable" },
      { label: "Version", value: predictionPayload?.model_version || "Unavailable" },
      { label: "Predicted Wait (Current / 1h / Peak)", value: waitMin !== null ? `${waitMin} / ${pred1h ?? "--"} / ${predPeak ?? "--"} min` : "Unavailable" },
      {
        label: "TreeSHAP Attributions",
        value: attr.available ? attr.items.map((i) => `${i.feature} (${i.rawContribution ?? i.rawImportance ?? "verified"})`).join("; ") : "Unavailable",
      },
    ];

    return {
      moduleKey,
      modeLabel,
      demoDisclaimer,
      isPartial,
      isMissingData,
      attributionAvailable: attr.available,
      sections: {
        whatPredicted,
        supportingInfo,
        contributingConditions,
        uncertainties,
        nextConsiderations,
      },
      epistemicLabels: {
        prediction: "Wait-Time Estimate",
        observation: "Queue & Staffing Observations",
        association: attr.available ? "Statistical Feature Association" : "Attribution Unavailable",
        consideration: "Operational Planning Consideration",
      },
      technicalMetrics,
    };
  }

  // 4. FLOW PATTERNS
  if (moduleKey === "flow_pattern") {
    const patternName = predictionPayload?.pattern_name;
    const sim = formatNumberSafe(predictionPayload?.similarity_score, 2);
    const dist = formatNumberSafe(predictionPayload?.centroid_distance, 2);
    const margin = formatNumberSafe(predictionPayload?.distance_margin, 2);

    const whatPredicted = patternName
      ? `Current emergency department conditions match the "${patternName}" operational demand pattern.`
      : "Operational demand pattern assignment is currently unavailable.";

    const estFields = predictionPayload?.data_quality?.estimated_fields || [];
    const supportingInfo = `${buildInputObservationsSummary(operationalState)}${
      estFields.length > 0 ? ` Note: ${estFields.join(", ")} was estimated by the waiting-time model because a direct observation was omitted.` : ""
    }`;

    const contributingConditions = patternName
      ? "Pattern assignment is determined by grouping current arrival rate, occupancy, severity, and staffing balance against similar historical shifts."
      : "Cluster assignment drivers are unavailable.";

    let uncertainties =
      "Practical limitation: Flow pattern grouping shows how closely today resembles typical historical demand clusters—it is a descriptive similarity match, not a calibrated risk probability or clinical forecast.";
    if (margin !== null && margin < 0.15) {
      uncertainties += " Current metrics sit near the boundary between two demand patterns.";
    }
    uncertainties = appendMissingCaveat(uncertainties, dataQualityAssessment);

    const nextConsiderations =
      "Managers can use pattern labels as historical context when comparing today's workload against typical low-, medium-, or high-demand shifts.";

    const technicalMetrics = [
      { label: "Model", value: predictionPayload?.model_name || "Unavailable" },
      { label: "Assigned Cluster ID", value: predictionPayload?.cluster_id != null ? `#${predictionPayload.cluster_id}` : "Unavailable" },
      { label: "Similarity Index 1/(1+d)", value: sim !== null ? String(sim) : "Unavailable" },
      { label: "Centroid Distance (Euclidean SD)", value: dist !== null ? `${dist}` : "Unavailable" },
      { label: "Nearest-Boundary Margin", value: margin !== null ? `${margin}` : "Unavailable" },
      {
        label: "PCA Coordinates",
        value: predictionPayload?.current_point ? `(${predictionPayload.current_point.x}, ${predictionPayload.current_point.y})` : "Unavailable",
      },
    ];

    return {
      moduleKey,
      modeLabel,
      demoDisclaimer,
      isPartial,
      isMissingData,
      attributionAvailable: Boolean(patternName),
      sections: {
        whatPredicted,
        supportingInfo,
        contributingConditions,
        uncertainties,
        nextConsiderations,
      },
      epistemicLabels: {
        prediction: "Pattern Similarity Match (Non-Probabilistic)",
        observation: "Multi-Metric Shift Profile",
        association: "Historical Cluster Proximity",
        consideration: "Situational Context Consideration",
      },
      technicalMetrics,
    };
  }

  // 5. SURGE DETECTION
  if (moduleKey === "surge_detection") {
    const isSurge = Boolean(predictionPayload?.is_surge);
    const alertState = predictionPayload?.alert_state || (isSurge ? "SURGE_DETECTED" : "NORMAL");
    const rate = formatNumberSafe(predictionPayload?.current_arrival_rate);
    const baseline = predictionPayload?.normal_arrival_rate;
    const triggered = Array.isArray(predictionPayload?.triggered_signals) ? predictionPayload.triggered_signals : [];

    const signalPlainLabels = {
      cluster_anomaly: "unusual combination of arrivals, crowding, and waiting pressure",
      statistical_anomaly: "arrival pace unusually above the normal baseline for this hour",
      operational_threshold: "elevated bed occupancy near or above capacity threshold",
    };

    const whatPredicted = predictionPayload
      ? isSurge
        ? `Surge screening indicates elevated surge activity (${alertState.replace(/_/g, " ")}), with incoming volume around ${rate ?? "--"} patients/hour compared with a typical range of ${baseline || "--"} patients/hour.`
        : alertState === "ELEVATED_RISK" || alertState === "RECOVERY"
        ? `Surge screening shows ${alertState.replace(/_/g, " ").toLowerCase()} without acute surge thresholds firing across arrival velocity.`
        : `No acute patient surge was detected (${rate ?? "--"} patients/hour vs typical ${baseline || "--"} patients/hour).`
      : "Surge detection status is unavailable.";

    const supportingInfo = buildInputObservationsSummary(operationalState);

    let contributingConditions;
    if (triggered.length > 0) {
      const readable = triggered.map((k) => signalPlainLabels[k] || k);
      contributingConditions = `Contributing signals observed: ${readable.join("; ")}. These represent statistical threshold checks rather than clinical triage diagnoses.`;
    } else if (predictionPayload?.signals) {
      contributingConditions = "None of the primary surge threshold signals (arrival spike, multi-metric strain, or high bed occupancy) exceeded acute alert thresholds.";
    } else {
      contributingConditions = "Detailed surge signal breakdown metadata is unavailable for this response.";
    }

    let uncertainties =
      "Limitation: Surge thresholds are calibrated on historical baseline patterns; brief hourly fluctuations or incomplete telemetry signals can trigger false positives or delay alerts.";
    uncertainties = appendMissingCaveat(uncertainties, dataQualityAssessment);

    const nextConsiderations = isSurge
      ? "Charge nurses and department managers may consider confirming actual waiting-room inflow and reviewing surge contingency plans with clinical leadership."
      : alertState === "ELEVATED_RISK" || alertState === "RECOVERY"
      ? "Leaders may wish to monitor intake pacing and bed turnover before modifying staffing."
      : "Continue normal shift monitoring.";

    const technicalMetrics = [
      { label: "Detector", value: predictionPayload?.model_name || "Hybrid K-Means & Statistical Surge Detector" },
      { label: "Alert State", value: alertState },
      { label: "Diurnal Z-Score", value: predictionPayload?.arrival_z_score != null ? String(predictionPayload.arrival_z_score) : "Unavailable" },
      { label: "Triggered Signals", value: triggered.length > 0 ? triggered.join(", ") : "None" },
      { label: "Detection Methodology", value: predictionPayload?.detection_methodology || "Unavailable" },
    ];

    return {
      moduleKey,
      modeLabel,
      demoDisclaimer,
      isPartial,
      isMissingData,
      attributionAvailable: Boolean(predictionPayload?.signals || triggered.length > 0),
      sections: {
        whatPredicted,
        supportingInfo,
        contributingConditions,
        uncertainties,
        nextConsiderations,
      },
      epistemicLabels: {
        prediction: "Anomaly Screen Result",
        observation: "Arrival Velocity & Bed Occupancy",
        association: "Triggered Statistical & Threshold Checks",
        consideration: "Operational Escalation Review",
      },
      technicalMetrics,
    };
  }

  // 6. SCENARIO SIMULATOR
  const scnWait = formatNumberSafe(predictionPayload?.waiting_time?.waiting_time_minutes ?? predictionPayload?.waiting_time_minutes);
  const curWait = formatNumberSafe(baselinePayload?.waiting_time?.waiting_time_minutes);
  const scnCrowd = predictionPayload?.crowding_risk?.crowding_level;
  const scnScore = formatNumberSafe(predictionPayload?.crowding_risk?.crowding_score);
  const attr = extractVerifiedAttributions(predictionPayload?.waiting_time || predictionPayload);

  const whatPredicted = predictionPayload
    ? `Simulated What-If Result (not a real hospital observation): under your hypothetical inputs, projected wait time is ${scnWait ?? "--"} minutes${curWait !== null && scnWait !== null ? ` (baseline ${curWait} minutes)` : ""}${scnCrowd ? ` and crowding risk is ${scnCrowd}${scnScore !== null ? ` (${scnScore}/100)` : ""}` : ""}.`
    : "Adjust scenario sliders and run simulation to estimate hypothetical outcomes.";

  const supportingInfo = `Hypothetical inputs tested vs current baseline (${buildInputObservationsSummary(operationalState)}${
    baselineState ? ` vs baseline ${baselineState.occupancy_percent ?? "--"}% occupancy` : ""
  }).`;

  const contributingConditions = attr.available
    ? `Statistical associations in the scenario output: ${attr.items.slice(0, 3).map((i) => i.associationText).join(" ")}`
    : "Detailed scenario attribution metadata is unavailable; changes reflect model responses to your hypothetical inputs.";

  let uncertainties =
    "Limitation: Scenario outputs are hypothetical 'what-if' model projections holding unadjusted variables constant. They do not alter live hospital records or guarantee real-world outcomes.";
  uncertainties = appendMissingCaveat(uncertainties, dataQualityAssessment);

  const nextConsiderations =
    "Use scenario comparisons to explore potential staffing or bed-capacity trade-offs with operational leadership before making schedule adjustments.";

  return {
    moduleKey: "scenario_simulator",
    modeLabel: isDemoMode ? "DEMO SCENARIO SIMULATOR" : "WHAT-IF SIMULATION (REAL ML)",
    demoDisclaimer,
    isPartial,
    isMissingData,
    attributionAvailable: attr.available,
    sections: {
      whatPredicted,
      supportingInfo,
      contributingConditions,
      uncertainties,
      nextConsiderations,
    },
    epistemicLabels: {
      prediction: "Hypothetical What-If Estimate",
      observation: "Baseline vs User-Adjusted Inputs",
      association: attr.available ? "Simulated Statistical Association" : "Attribution Unavailable",
      consideration: "Planning Exploration Only",
    },
    technicalMetrics: [
      { label: "Simulation Pathway", value: isDemoMode ? "Client Deterministic Formula" : "FastAPI Scenario Endpoint" },
      { label: "Scenario Wait", value: scnWait !== null ? `${scnWait} min` : "Unavailable" },
      { label: "Scenario Crowding", value: scnCrowd ? `${scnCrowd} (${scnScore ?? "--"}/100)` : "Unavailable" },
    ],
  };
}
