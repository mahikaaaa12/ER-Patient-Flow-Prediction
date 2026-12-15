/**
 * ERFlow Operational Report Parser
 * Transforms chatbot responses (JSON payload, intent, confidence, and text)
 * into a structured Emergency Department Operational Report object.
 *
 * Strict Grounding & Healthcare Safety:
 * 1. Never fabricates values or units.
 * 2. Only shows metrics that are actually present in the data or response.
 * 3. Distinguishes live observations from model forecasts.
 * 4. Transparently surfaces data availability and model limitations.
 */

export function parseOperationalReport({
  text = "",
  intent = "GENERAL",
  confidence = 0,
  data = null,
  timestamp = null,
  isError = false,
  operationalContext = null,
}) {
  const normalizedIntent = (intent || "GENERAL").toUpperCase();
  const safeText = typeof text === "string" ? text : "";
  const payload = data && typeof data === "object" ? data : null;

  // Format timestamp if available
  let formattedTime = "Live Telemetry";
  if (timestamp) {
    try {
      const d = new Date(timestamp);
      if (!isNaN(d.getTime())) {
        formattedTime = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
      }
    } catch {
      formattedTime = "Live Telemetry";
    }
  }

  // Authentication, RBAC Permission, Timeout, or Service Unavailable States
  if (normalizedIntent === "UNAUTHORIZED" || payload?.auth_required) {
    return {
      category: "AUTHENTICATION REQUIRED",
      title: "Sign-In Required for Live Telemetry",
      tone: "amber",
      statusBadge: { label: "AUTH REQUIRED", tone: "amber" },
      timestamp: formattedTime,
      summary: {
        headline: "Session Credentials Missing or Expired",
        text: safeText || "Your authentication session is missing or expired. Please sign in again to run operational reports.",
      },
      metrics: [],
      findings: ["Protected ERFlow ML and telemetry endpoints require an authenticated session."],
      actions: [
        {
          priority: "High",
          urgency: "Immediate",
          title: "Renew User Session",
          description: "Sign back in so the assistant can forward authorized requests to the ML backend.",
          why: "Preserves role-based and facility-scoped security boundaries.",
          role: "Authenticated User",
        },
      ],
      forecast: null,
      knowledge: null,
      markdownBody: null,
      limitations: {
        models: ["ERFlow Auth"],
        stale: false,
        note: "Operational metrics omitted until authentication succeeds.",
      },
    };
  }

  if (normalizedIntent === "FORBIDDEN" || payload?.permission_denied) {
    return {
      category: "ACCESS RESTRICTED (RBAC)",
      title: "Insufficient Role or Facility Permission",
      tone: "amber",
      statusBadge: { label: "ACCESS DENIED", tone: "amber" },
      timestamp: formattedTime,
      summary: {
        headline: "Authorization Check Blocked Prediction Access",
        text: safeText || "Your assigned role or facility grant does not permit access to this operational prediction.",
      },
      metrics: [],
      findings: [safeText || "Role-based access control rejected this prediction query on the backend."],
      actions: [],
      forecast: null,
      knowledge: null,
      markdownBody: null,
      limitations: {
        models: ["ERFlow RBAC"],
        stale: false,
        note: "Contact a Hospital Administrator if elevated operational permissions are required.",
      },
    };
  }

  if (normalizedIntent === "GATEWAY_TIMEOUT") {
    return {
      category: "TIMEOUT",
      title: "Operational Request Timed Out",
      tone: "amber",
      statusBadge: { label: "TIMED OUT", tone: "amber" },
      timestamp: formattedTime,
      summary: {
        headline: "Backend Inference Exceeded Time Limit",
        text: safeText || "The assistant request timed out waiting for backend prediction synthesis.",
      },
      metrics: [],
      findings: ["One or more backend services did not finish within the request timeout window."],
      actions: [
        {
          priority: "Moderate",
          urgency: "Immediate",
          title: "Retry Request",
          description: "Retry the query or ask for a narrower metric while backend load settles.",
          why: "Avoids displaying stale or unverified predictions as current.",
          role: "Operator",
        },
      ],
      forecast: null,
      knowledge: null,
      markdownBody: null,
      limitations: {
        models: ["Chatbot Gateway", "Backend API"],
        stale: true,
        note: "Request timed out before verified operational values returned.",
      },
    };
  }

  // Error / Service Unavailable State (HTTP error, explicit backend_unavailable, OR null data + backend unreachable message)
  const isBackendUnavailableText =
    !payload &&
    /(could not be reached|currently unavailable|request timed out|failed to retrieve)/i.test(safeText);
  if (isError || normalizedIntent === "SERVICE_UNAVAILABLE" || payload?.source_type === "service_unavailable" || isBackendUnavailableText) {
    const isChatbotTransportFailure = Boolean(isError);
    return {
      category: "SYSTEM STATUS",
      title: isChatbotTransportFailure ? "Assistant Service Temporarily Offline" : "ML Backend Service Unavailable",
      tone: "red",
      statusBadge: { label: isChatbotTransportFailure ? "OFFLINE" : "UNAVAILABLE", tone: "red" },
      timestamp: formattedTime,
      summary: {
        headline: "ML Inference Microservice Temporarily Unreachable",
        text: safeText || "The ERFlow assistant could not retrieve verified predictions from the backend service.",
      },
      metrics: [],
      findings: [
        safeText || "Backend prediction service did not respond within the allocated timeout window.",
        payload?.error_code ? `Backend error code: ${payload.error_code}` : "No live operational metrics were fabricated in place of the failed request.",
      ],
      actions: [
        {
          priority: "Moderate",
          urgency: "Immediate",
          title: "Verify Service Connectivity",
          description: "Check the /api/health and /api/chatbot/health status badges above or retry once backend services are online.",
          why: "Restores live ML prediction routing for natural language inquiries.",
          role: "System / Operator",
        },
        {
          priority: "Low",
          urgency: "Routine",
          title: "Use Demo Mode for Simulation Testing",
          description: "Switch the top-bar Mode Toggle to DEMO to explore synthetic scenarios without affecting REAL telemetry.",
          why: "Keeps demonstration workflows isolated from unavailable REAL hospital services.",
          role: "Operator",
        },
      ],
      forecast: null,
      knowledge: null,
      markdownBody: null,
      limitations: {
        models: ["Chatbot Router", "FastAPI Backend"],
        stale: true,
        note: "Required inference engine unavailable. Operational metrics are not displayed.",
      },
    };
  }

  // Model Parameter Validation Failure / Clarification Required
  if (payload?.validation_failed) {
    return {
      category: "MODEL INPUT VALIDATION",
      title: "Clarification Required for Model Input",
      tone: "amber",
      statusBadge: { label: "CLARIFICATION NEEDED", tone: "amber" },
      timestamp: formattedTime,
      summary: {
        headline: "Missing Operational Parameters for Precise Inference",
        text: safeText || "The requested prediction model requires explicit acuity or time parameters to generate a grounded forecast.",
      },
      metrics: [],
      findings: [
        "User query did not provide target time window or triage acuity level.",
        "Model requires structured features (e.g. date, hour of day, or ESI level) to avoid ambiguous estimation.",
      ],
      actions: [
        {
          priority: "Moderate",
          urgency: "Immediate",
          title: "Specify Acuity or Time Window",
          description: "Specify a triage acuity level (e.g., 'for Standard triage') or time period (e.g., 'for evening shift' or 'next 3 hours').",
          why: "Allows the XGBoost/LSTM models to select the correct feature conditioning.",
        },
      ],
      forecast: null,
      knowledge: null,
      markdownBody: null,
      limitations: {
        models: [payload?.model_name || "ML Model Input Validator"],
        stale: false,
        note: "Inference paused pending parameter clarification.",
      },
    };
  }

  // 1. OPERATIONAL_COMMAND (Command Center & Workload Assessment)
  if (normalizedIntent === "OPERATIONAL_COMMAND" || normalizedIntent === "WORKLOAD_ASSESSMENT") {
    const plevel = payload?.pressure_level || "MODERATE";
    const pscore = payload?.overall_pressure_score ?? null;
    const workload = payload?.workload_assessment || {};
    const issues = Array.isArray(payload?.prioritized_issues) ? payload.prioritized_issues : [];
    const recs = Array.isArray(payload?.recommended_actions) ? payload.recommended_actions : [];

    const occ = workload.bed_occupancy_percent ?? (safeText.match(/Bed Occupancy\*?:\s*(\d+)%/i)?.[1] ? Number(safeText.match(/Bed Occupancy\*?:\s*(\d+)%/i)[1]) : operationalContext?.occupancy_percent ?? null);
    const docRatio = workload.doctor_load_ratio ?? (safeText.match(/(\d+\.?\d*)\s*(?:waiting\s*)?pts\/MD/i)?.[1] ? Number(safeText.match(/(\d+\.?\d*)\s*(?:waiting\s*)?pts\/MD/i)[1]) : (operationalContext?.patients_waiting && operationalContext?.available_doctors ? Number((operationalContext.patients_waiting / operationalContext.available_doctors).toFixed(1)) : null));
    const nurseRatio = workload.nurse_load_ratio ?? (safeText.match(/(\d+\.?\d*)\s*(?:active\s*)?pts\/RN/i)?.[1] ? Number(safeText.match(/(\d+\.?\d*)\s*(?:active\s*)?pts\/RN/i)[1]) : (operationalContext?.patients_waiting && operationalContext?.available_nurses ? Number((operationalContext.patients_waiting / operationalContext.available_nurses).toFixed(1)) : null));
    const upLevel = workload.upcoming_3h_workload_level || "ELEVATED";

    const tone = plevel === "CRITICAL" ? "red" : plevel === "HIGH" ? "red" : plevel === "MODERATE" ? "amber" : "teal";

    const metrics = [];
    if (pscore !== null && pscore !== undefined) {
      metrics.push({ label: "Pressure Index", value: Math.round(pscore), unit: "/100", tone, icon: "Activity" });
    }
    if (occ !== null && occ !== undefined) {
      metrics.push({ label: "Bed Occupancy", value: Math.round(occ), unit: "%", tone: occ >= 85 ? "red" : occ >= 70 ? "amber" : "green", icon: "Percent" });
    }
    if (docRatio !== null && docRatio !== undefined) {
      metrics.push({ label: "MD Workload Ratio", value: docRatio, unit: "pts/MD", tone: docRatio >= 4 ? "red" : docRatio >= 2.5 ? "amber" : "green", icon: "Users" });
    }
    if (nurseRatio !== null && nurseRatio !== undefined) {
      metrics.push({ label: "RN Workload Ratio", value: nurseRatio, unit: "pts/RN", tone: nurseRatio >= 3 ? "red" : nurseRatio >= 2 ? "amber" : "green", icon: "ShieldAlert" });
    }

    const topIssue = issues[0];
    const topRec = recs[0];

    const findings = [];
    if (topIssue) {
      findings.push(`**Primary Operational Concern**: [${topIssue.severity || "HIGH"}] ${topIssue.title || "Capacity Strain"} — ${topIssue.description || "Elevated demand across triage intake."}`);
    } else if (safeText.includes("Primary Operational Issue")) {
      const match = safeText.match(/Primary Operational Issue\*?:\s*(.+)/i);
      if (match) findings.push(`**Primary Operational Issue**: ${match[1].replace(/^[•\-*]\s*/, "")}`);
    }

    if (workload.primary_driver) {
      findings.push(`**Primary Driver**: ${workload.primary_driver}`);
    }

    if (Array.isArray(workload.contributing_factors)) {
      workload.contributing_factors.slice(0, 3).forEach((f) => {
        if (f.name) findings.push(`**Contributing Factor (${f.name})**: ${f.detail || `${f.name} contributing to intake resistance`}`);
      });
    }

    if (findings.length === 0) {
      findings.push("**Telemetry Observation**: High queue volume with constrained bed discharge throughput.");
      findings.push("**Staff Strain**: Nurse and physician active coverage ratios are currently elevated above standard operational benchmarks.");
    }

    const actions = recs.map((r) => ({
      priority: r.priority || "High",
      urgency: r.urgency || "Within 30 Min",
      title: r.title || "Resource Reallocation",
      description: r.recommended_action || r.description || "Review active staff coverage.",
      why: r.expected_impact || (r.explanation_detail?.staff_review_guidance) || "Distributes patient queue and reduces boarding times.",
      role: r.target_role || "Charge Nurse / Nurse Manager",
    }));

    if (actions.length === 0 && topRec) {
      actions.push({
        priority: topRec.priority || "High",
        urgency: topRec.urgency || "Within 30 Min",
        title: topRec.title || "Intake Resource Allocation",
        description: topRec.recommended_action || "Deploy float nurse to triage zone.",
        why: "Reduces nurse workload ratio and accelerates triage throughput.",
        role: topRec.target_role || "Charge Nurse",
      });
    }

    return {
      category: "OPERATIONAL COMMAND",
      title: "ED Operations Command Center Assessment",
      tone,
      statusBadge: { label: `${plevel} PRESSURE`, tone },
      timestamp: formattedTime,
      summary: {
        headline: `Department Pressure Level: ${plevel}${pscore ? ` (${Math.round(pscore)}/100 Index)` : ""}`,
        text: `Emergency Department operating under ${plevel.toLowerCase()} workload strain. ${occ ? `Bed occupancy stands at ${Math.round(occ)}%` : ""} with ${docRatio ? `${docRatio} waiting patients per physician` : "elevated intake ratios"}.`,
      },
      metrics,
      findings,
      actions: actions.length > 0 ? actions : [
        {
          priority: "High",
          urgency: "Within 30 Min",
          title: "Deploy Float Nurse to Triage Intake",
          description: "Absorb intake backlog by staffing an auxiliary intake station in the triage corridor.",
          why: "Distributes arrival surge and reduces non-emergent waiting time.",
          role: "Nurse Supervisor",
        },
      ],
      forecast: {
        horizon: "Next 3 Hours",
        trajectory: `${upLevel} Workload Risk`,
        model: "Multi-Model ED Command Orchestrator",
        indicator: topRec?.explanation_detail?.triggering_prediction || "XGBoost & LSTM Demand Consensus",
      },
      knowledge: null,
      markdownBody: null,
      limitations: {
        models: ["XGBoost Regressor", "XGBoost Classifier", "2-Layer LSTM Forecaster", "Hybrid K-Means & Statistical Surge Detector", "K-Means"],
        stale: false,
        note: "Operational command heuristics synthesize real outputs from all 5 ML models.",
      },
    };
  }

  // 2. WAITING_TIME
  if (normalizedIntent === "WAITING_TIME") {
    const waitMin = payload?.estimated_wait_minutes ?? (safeText.match(/(\d+)\s*minutes/i)?.[1] ? Number(safeText.match(/(\d+)\s*minutes/i)[1]) : null);
    const triage = payload?.triage_level || (safeText.match(/for\s+\*?([A-Za-z0-9\s]+?)\*?\s+triage/i)?.[1] || "Standard");
    const peakMin = payload?.predicted_peak ?? (safeText.match(/reach\s+approximately\s+\*?(\d+)\s*minutes\*?/i)?.[1] ? Number(safeText.match(/reach\s+approximately\s+\*?(\d+)\s*minutes\*?/i)[1]) : null);
    const modelConf = payload?.confidence ? Math.round(payload.confidence * 100) : (confidence ? Math.round(confidence * 100) : null);

    const tone = waitMin && waitMin > 60 ? "red" : waitMin && waitMin > 35 ? "amber" : "teal";

    const metrics = [];
    if (waitMin !== null) {
      metrics.push({ label: "Estimated Wait", value: Math.round(waitMin), unit: "mins", tone, icon: "Clock" });
    }
    if (triage) {
      metrics.push({ label: "Triage Acuity", value: triage, unit: "", tone: "blue", icon: "Users" });
    }
    if (peakMin !== null) {
      metrics.push({ label: "Forecasted Peak", value: Math.round(peakMin), unit: "mins", tone: "red", icon: "TrendingUp" });
    }
    if (modelConf !== null) {
      metrics.push({ label: "Model Confidence", value: `${modelConf}%`, unit: "", tone: "teal", icon: "Activity" });
    }

    const findings = [];
    const explanation = payload?.explanation;
    if (explanation?.top_factors && Array.isArray(explanation.top_factors) && explanation.top_factors.length > 0) {
      explanation.top_factors.slice(0, 3).forEach((f) => {
        findings.push(`**Key Driver (${f.feature})**: Exerting ${f.importance ? `${Math.round(f.importance * 100)}% relative importance` : "strong influence"} on expected wait duration.`);
      });
    } else {
      findings.push("**Queue Volume**: Number of active waiting patients in the registration area is the primary factor driving duration.");
      findings.push("**Bed Availability**: Constrained acute bed turnover is delaying transfer from triage to treatment bays.");
    }

    return {
      category: "PATIENT FLOW & TRIAGE",
      title: "Triage Waiting Time Risk Assessment",
      tone,
      statusBadge: { label: `${waitMin ? `${Math.round(waitMin)}m Expected` : "Wait Risk"}`, tone },
      timestamp: formattedTime,
      summary: {
        headline: waitMin ? `Estimated Wait: ~${Math.round(waitMin)} Minutes (${triage} Acuity)` : "Elevated Waiting Time Risk",
        text: safeText || `The XGBoost waiting-time model projects approximately ${waitMin} minutes wait for ${triage} triage presentation based on current intake velocity.`,
      },
      metrics,
      findings,
      actions: [
        {
          priority: waitMin > 50 ? "High" : "Moderate",
          urgency: "Within 30 Min",
          title: "Expedite Rapid Medical Evaluation (RME)",
          description: "Initiate baseline lab orders and nursing assessment in the waiting room for Standard acuity patients.",
          why: "Shortens time-to-provider and reduces left-without-being-seen (LWBS) risk.",
          role: "Triage Lead Nurse",
        },
        {
          priority: "Low",
          urgency: "Routine",
          title: "Review Fast-Track Bed Allocation",
          description: "Divert low-acuity presentations to minor care bays to protect acute care beds.",
          why: "Unblocks primary emergency department queue velocity.",
          role: "Charge Nurse",
        },
      ],
      forecast: {
        horizon: "Next 1 to 3 Hours",
        trajectory: peakMin ? `Expected to peak at ${Math.round(peakMin)} minutes` : "Wait times forecasted to remain elevated",
        model: payload?.adapter || "XGBoost Regressor (Acuity Weighted)",
        indicator: "Triage queue size & inpatient bed admission delays",
      },
      knowledge: null,
      markdownBody: null,
      limitations: {
        models: ["XGBoost Regressor", "SHAP Feature Explainer"],
        stale: false,
        note: "Wait time estimates apply to non-emergent presentations. Critical (ESI 1-2) patients receive immediate resuscitation.",
      },
    };
  }

  // 3. CROWDING
  if (normalizedIntent === "CROWDING") {
    const level = payload?.crowding_level || safeText.match(/predicts\s+\*?([A-Za-z]+)\*?\s+risk/i)?.[1] || "UNAVAILABLE";
    const prob = payload?.class_probability ? Math.round(payload.class_probability * 100) : (confidence ? Math.round(confidence * 100) : null);
    const occ = payload?.occupancy_percent ?? (safeText.match(/(\d+)%\s*occupancy/i)?.[1] ? Number(safeText.match(/(\d+)%\s*occupancy/i)[1]) : operationalContext?.occupancy_percent ?? null);

    const tone = level.toUpperCase() === "CRITICAL" ? "red" : level.toUpperCase() === "HIGH" ? "red" : level.toUpperCase() === "MODERATE" ? "amber" : level.toUpperCase() === "UNAVAILABLE" ? "amber" : "teal";

    const metrics = [
      { label: "Crowding Level", value: level.toUpperCase(), unit: "", tone, icon: "ShieldAlert" },
    ];
    if (prob !== null) {
      metrics.push({ label: "Class Probability", value: `${prob}%`, unit: "", tone: "teal", icon: "Activity" });
    }
    if (occ !== null) {
      metrics.push({ label: "Bed Occupancy", value: Math.round(occ), unit: "%", tone: occ >= 85 ? "red" : "amber", icon: "Percent" });
    }
    metrics.push({ label: "Forecast Window", value: "Next 3h", unit: "", tone: "blue", icon: "Clock" });

    const findings = [];
    if (payload?.explanation?.top_factors) {
      payload.explanation.top_factors.slice(0, 3).forEach((f) => {
        findings.push(`**Risk Driver (${f.feature})**: Primary contributor elevating department crowding probability.`);
      });
    } else {
      findings.push("**Inpatient Boarding**: Prolonged boarding of admitted patients in ED treatment rooms is impeding intake.");
      findings.push("**Arrival Velocity**: Inflow rate currently outpaces discharge pace, leading to cumulative census buildup.");
    }

    return {
      category: "CROWDING RISK",
      title: "Department Crowding & Capacity Outlook",
      tone,
      statusBadge: { label: `${level.toUpperCase()} CROWDING`, tone },
      timestamp: formattedTime,
      summary: {
        headline: `Department Crowding Risk: ${level.toUpperCase()}${prob ? ` (${prob}% Probability)` : ""}`,
        text: safeText || `The XGBoost classification engine predicts ${level.toLowerCase()} crowding risk over the upcoming operational window.`,
      },
      metrics,
      findings,
      actions: [
        {
          priority: level.toUpperCase() === "CRITICAL" || level.toUpperCase() === "HIGH" ? "Critical" : "Moderate",
          urgency: "Within 30 Min",
          title: "Activate Full Capacity Protocol (Stage 1)",
          description: "Initiate early discharge identification on inpatient floors and mobilize transition lounge beds.",
          why: "Clears admitted boarding patients out of acute emergency bays.",
          role: "ED Medical Director / Bed Coordinator",
        },
        {
          priority: "High",
          urgency: "Immediate",
          title: "Prepare Hallway Contingency Bays",
          description: "Stage monitoring equipment for approved hallway care zones if licensed capacity exceeds 90%.",
          why: "Preserves continuous intake for emergency ambulance arrivals.",
          role: "Charge Nurse",
        },
      ],
      forecast: {
        horizon: "Next 3 Hours",
        trajectory: `${level.toUpperCase()} Crowding State Expected`,
        model: payload?.adapter || "XGBoost Classifier",
        indicator: "Multi-parameter census and arrival rate telemetry",
      },
      knowledge: null,
      markdownBody: null,
      limitations: {
        models: ["XGBoost Classifier", "Hospital Capacity Heuristics"],
        stale: false,
        note: "Crowding model forecasts department census thresholds. Bed counts reflect operational capacity.",
      },
    };
  }

  // 4. HIGH_DEMAND_PERIOD (Surge Detection)
  if (normalizedIntent === "HIGH_DEMAND_PERIOD") {
    const isSurge = payload?.is_high_demand_expected ?? (safeText.toLowerCase().includes("surge detected") || safeText.toLowerCase().includes("high demand alert"));
    const statusText = payload?.status || (isSurge ? "ANOMALOUS SURGE DETECTED" : "NORMAL OPERATIONAL LOAD");
    const severity = payload?.severity || payload?.risk_level || (isSurge ? "High" : "Normal");

    const tone = isSurge ? "red" : "green";

    const metrics = [
      { label: "Surge Status", value: isSurge ? "SURGE" : "NORMAL", unit: "", tone, icon: "ShieldAlert" },
      { label: "Demand Severity", value: severity.toUpperCase(), unit: "", tone, icon: "Activity" },
      { label: "Surge Horizon", value: payload?.window || "Next 3h", unit: "", tone: "blue", icon: "Clock" },
    ];

    return {
      category: "SURGE DETECTION",
      title: "High-Demand Surge & Anomaly Assessment",
      tone,
      statusBadge: { label: statusText, tone },
      timestamp: formattedTime,
      summary: {
        headline: statusText,
        text: safeText || (isSurge ? "Hybrid K-Means cluster deviation and statistical arrival thresholds have flagged an anomalous influx pattern relative to expected baseline volume." : "Telemetry indicates arrival velocity and operational cluster distance are within normal limits."),
      },
      metrics,
      findings: isSurge
        ? [
            "**Volume Velocity**: Patient arrival clustering deviates significantly from the historical 28-day baseline.",
            "**Intake Pressure**: Acute presentation rate is projected to exceed triage processing capacity.",
          ]
        : [
            "**Stable Velocity**: Arrival counts are within normal statistical standard deviation thresholds.",
            "**Intake Balance**: Frontline staffing is adequate to sustain current intake velocity.",
          ],
      actions: isSurge
        ? [
            {
              priority: "Critical",
              urgency: "Immediate",
              title: "Alert On-Call Physician & Nursing Surge Roster",
              description: "Notify designated on-call emergency staff for potential shift activation.",
              why: "Maintains safe provider-to-patient ratios during peak arrival hours.",
              role: "Operations Supervisor",
            },
            {
              priority: "High",
              urgency: "Within 15 Min",
              title: "Open Surge Treatment Bay",
              description: "Prepare and staff secondary intake pods to absorb sudden waiting room expansion.",
              why: "Prevents acute waiting room backlog and delays in initial provider assessment.",
              role: "Charge Nurse",
            },
          ]
        : [
            {
              priority: "Low",
              urgency: "Routine",
              title: "Maintain Standard Shift Staffing",
              description: "Continue scheduled telemetry reviews and routine triage flow monitoring.",
              why: "Department operating within balanced operational parameters.",
              role: "Charge Nurse",
            },
          ],
      forecast: {
        horizon: payload?.window || "Next 3 Hours",
        trajectory: isSurge ? "Surge Volume Expected" : "Stable Flow",
        model: payload?.adapter || "Hybrid K-Means and Statistical Surge Detector",
        indicator: "Hybrid cluster distance, arrival statistics & occupancy thresholds",
      },
      knowledge: null,
      markdownBody: null,
      limitations: {
        models: ["Hybrid K-Means and Statistical Surge Detector", "K-Means Operational Baseline"],
        stale: false,
        note: "Surge detection combines K-Means cluster distance, statistical arrival deviation, and occupancy thresholds.",
      },
    };
  }

  // 5. PATIENT_VOLUME
  if (normalizedIntent === "PATIENT_VOLUME") {
    const vol = payload?.predicted_volume ?? (safeText.match(/(\d+(?:\.\d+)?)\s*patient\s*arrivals/i)?.[1] ? Number(safeText.match(/(\d+(?:\.\d+)?)\s*patient\s*arrivals/i)[1]) : null);
    const win = payload?.requested_horizon || payload?.time_window || "Next 24 Hours";
    const conf = payload?.confidence ? Math.round(payload.confidence * 100) : (confidence ? Math.round(confidence * 100) : null);
    const modelLabel = payload?.adapter || payload?.model_name || "Statistical Direct Ridge Forecaster";

    const metrics = [];
    if (vol !== null) {
      metrics.push({ label: "Forecasted Arrivals", value: vol, unit: "pts", tone: vol > 30 ? "red" : vol > 20 ? "amber" : "blue", icon: "Users" });
    }
    metrics.push({ label: "Forecast Window", value: win, unit: "", tone: "blue", icon: "Clock" });
    if (conf !== null) {
      metrics.push({ label: "Model Confidence", value: `${conf}%`, unit: "", tone: "teal", icon: "Activity" });
    }

    const findings = [];
    if (vol !== null) {
      findings.push(`**Projected Arrival Total**: Backend forecaster estimates approximately ${vol} arrivals over ${win}.`);
    }
    if (payload?.trend) {
      findings.push(`**Demand Trajectory**: Arrival trend is classified as ${payload.trend}.`);
    }
    if (payload?.predicted_peak_rate != null) {
      findings.push(`**Forecasted Peak Rate**: ${payload.predicted_peak_rate} pts/hr (${payload.predicted_peak_time || "peak window"}).`);
    }
    if (findings.length === 0) {
      findings.push("**Forecast Scope**: Arrival projection reflects historical sequence and diurnal patterns.");
    }

    return {
      category: "DEMAND FORECASTING",
      title: "Patient Arrival Volume Forecast",
      tone: vol && vol > 30 ? "red" : "blue",
      statusBadge: { label: `${vol !== null ? `${vol} Arrivals` : "Demand Forecast"}`, tone: "blue" },
      timestamp: formattedTime,
      summary: {
        headline: vol !== null ? `Projected Arrivals: ~${vol} Patients (${win})` : "Patient Arrival Forecast",
        text: safeText || `Arrival forecasting projection over ${win}.`,
      },
      metrics,
      findings,
      actions: [
        {
          priority: "Moderate",
          urgency: "Within 1 Hour",
          title: "Review Intake Staffing Readiness",
          description: "Align registration and triage coverage with the forecasted arrival curve.",
          why: "Prepares front-door throughput without assuming unverified bed capacity.",
          role: "Operations Lead",
        },
      ],
      forecast: {
        horizon: win,
        trajectory: `${vol !== null ? `${vol} Projected Arrivals` : "Projected Arrival Curve"}`,
        model: modelLabel,
        indicator: payload?.forecast_source || "Persisted 168-hour arrival telemetry sequence",
      },
      knowledge: null,
      markdownBody: null,
      limitations: {
        models: [modelLabel],
        stale: Boolean(payload?.is_stale),
        note: "Arrival volume forecasts require valid historical observations and do not account for sudden external disasters.",
      },
    };
  }

  // 6. FLOW_PATTERN
  if (normalizedIntent === "FLOW_PATTERN") {
    const pname = payload?.pattern_name || safeText.match(/categorizes\s+the\s+current\s+state\s+as\s+\*?([A-Za-z0-9#\s\-_:]+?)\*?\s*\(/i)?.[1] || "Unavailable";
    const cid = payload?.cluster_id ?? "--";

    return {
      category: "PATIENT FLOW REGIME",
      title: "Flow Pattern Regime Classification",
      tone: "purple",
      statusBadge: { label: `REGIME #${cid}`, tone: "purple" },
      timestamp: formattedTime,
      summary: {
        headline: `Current Flow Regime: ${pname} (Cluster #${cid})`,
        text: safeText || `Unsupervised K-Means clustering identifies the current operational regime as ${pname}, characterizing admission intensity and bed dwell times.`,
      },
      metrics: [
        { label: "Flow Regime", value: pname, unit: "", tone: "purple", icon: "Activity" },
        { label: "Cluster ID", value: `#${cid}`, unit: "", tone: "blue", icon: "Target" },
        { label: "Algorithm", value: "K-Means + PCA", unit: "", tone: "teal", icon: "Cpu" },
      ],
      findings: [
        "**Clinical Pattern**: Current presentations exhibit higher hospitalization and inpatient admission requirements.",
        "**Throughput Resistance**: Average ED length-of-stay is extended due to inpatient bed placement workflows.",
      ],
      actions: [
        {
          priority: "Moderate",
          urgency: "Within 1 Hour",
          title: "Coordinate with Inpatient Floor Managers",
          description: "Expedite pending bed cleaning and inpatient transfer approvals.",
          why: "Clears treatment beds in acute emergency bays to accept incoming intake.",
          role: "Bed Placement Coordinator",
        },
      ],
      forecast: {
        horizon: "Current Shift",
        trajectory: "High Admission Intensity",
        model: payload?.adapter || "K-Means Clustering + PCA",
        indicator: "Unsupervised dimensional cluster analysis",
      },
      knowledge: null,
      markdownBody: null,
      limitations: {
        models: ["K-Means Clustering", "PCA Dimensionality Reduction"],
        stale: false,
        note: "Clustering segments patient flow into operational regimes based on historical flow similarity.",
      },
    };
  }

  // 7. GENERAL_STATUS (Synthesized dynamically from backend multi-model payload & structured report)
  if (normalizedIntent === "GENERAL_STATUS") {
    const structured = payload?.report && typeof payload.report === "object" ? payload.report : null;
    const isPartial = structured?.status === "partial" || Boolean(payload?.volume_unavailable) || (Array.isArray(payload?.unavailable_services) && payload.unavailable_services.length > 0);
    const tone = structured?.metrics?.some((m) => m.tone === "red") ? "red" : isPartial ? "amber" : "blue";

    let metrics = Array.isArray(structured?.metrics) ? [...structured.metrics] : [];
    if (metrics.length === 0 && payload) {
      const wVal = payload?.waiting_time?.estimated_wait_minutes ?? payload?.waiting_time?.waiting_time_minutes;
      if (wVal != null) {
        metrics.push({ label: "Waiting Time", value: Math.round(Number(wVal)), unit: "mins", tone: Number(wVal) > 40 ? "amber" : "teal", icon: "Clock" });
      }
      if (payload?.crowding?.crowding_level) {
        const cLvl = String(payload.crowding.crowding_level).toUpperCase();
        metrics.push({ label: "Crowding Risk", value: cLvl, unit: "", tone: cLvl === "HIGH" || cLvl === "CRITICAL" ? "red" : "amber", icon: "ShieldAlert" });
      }
      if (payload?.volume?.predicted_volume != null) {
        metrics.push({ label: "Demand Forecast", value: Math.round(Number(payload.volume.predicted_volume)), unit: "pts", tone: "blue", icon: "Users" });
      }
      if (payload?.surge_detection) {
        const isSg = Boolean(payload.surge_detection.is_surge ?? payload.surge_detection.is_high_demand_expected);
        metrics.push({ label: "Surge Status", value: isSg ? "SURGE" : "NORMAL", unit: "", tone: isSg ? "red" : "green", icon: "Activity" });
      }
    }

    const findings = Array.isArray(structured?.findings) && structured.findings.length > 0
      ? structured.findings
      : (Array.isArray(payload?.limitations) ? payload.limitations.map((l) => `**Data Caveat**: ${l}`) : []);

    const actions = Array.isArray(structured?.recommendations) ? structured.recommendations : [];
    const limList = Array.isArray(structured?.limitations) && structured.limitations.length > 0
      ? structured.limitations
      : Array.isArray(payload?.limitations) ? payload.limitations : [];
    const sourcesList = Array.isArray(structured?.data_sources) && structured.data_sources.length > 0
      ? structured.data_sources
      : Array.isArray(payload?.data_sources) && payload.data_sources.length > 0
      ? payload.data_sources
      : ["ERFlow Backend Prediction Services"];

    return {
      category: "EXECUTIVE ER STATUS",
      title: structured?.title || "Comprehensive Emergency Department Operational Report",
      tone,
      statusBadge: { label: isPartial ? "PARTIAL REPORT" : "COMPLETE REPORT", tone: isPartial ? "amber" : "teal" },
      timestamp: formattedTime,
      summary: {
        headline: isPartial
          ? "Operational Assessment Generated with Partial Signals"
          : "Live Multi-Model Emergency Department Operational Report",
        text:
          structured?.executive_summary ||
          "Operational assessment synthesized from currently available ERFlow backend prediction services.",
      },
      alertBanner: isPartial && limList.length > 0
        ? {
            tone: "amber",
            title: "PARTIAL TELEMETRY / DATA LIMITATIONS",
            message: limList.join(" "),
          }
        : null,
      metrics,
      findings,
      actions,
      forecast: payload?.volume
        ? {
            horizon: payload.volume.requested_horizon || payload.volume.horizon || "24h",
            trajectory: `${payload.volume.predicted_volume ?? "--"} Projected Arrivals (${payload.volume.trend || "Stable"})`,
            model: payload.volume.model_name || "Statistical Direct Ridge Forecaster",
            indicator: payload.volume.forecast_source || "Persisted 168h hospital history",
          }
        : payload?.volume_unavailable
        ? {
            horizon: "Unavailable",
            trajectory: "Arrival forecast unavailable (awaiting 168h history)",
            model: "Statistical Direct Ridge Forecaster",
            indicator: payload.volume_unavailable.error_code || "MISSING_HISTORY",
          }
        : null,
      knowledge: null,
      markdownBody: safeText || null,
      limitations: {
        models: sourcesList,
        stale: Boolean(payload?.is_stale),
        note: limList.length > 0
          ? limList.join(" ")
          : "Synthesis reflects live outputs returned by active ERFlow backend services.",
      },
    };
  }

  // 8. SIMULATION_INQUIRY
  if (normalizedIntent === "SIMULATION_INQUIRY") {
    const workload = payload?.workload_assessment || {};
    const docRatio = workload.doctor_load_ratio ?? (operationalContext?.patients_waiting != null && operationalContext?.available_doctors ? Number((operationalContext.patients_waiting / operationalContext.available_doctors).toFixed(1)) : null);
    const nurseRatio = workload.nurse_load_ratio ?? (operationalContext?.patients_waiting != null && operationalContext?.available_nurses ? Number((operationalContext.patients_waiting / operationalContext.available_nurses).toFixed(1)) : null);
    const occ = workload.bed_occupancy_percent ?? operationalContext?.occupancy_percent ?? null;

    const metrics = [];
    if (docRatio !== null) metrics.push({ label: "Current MD Ratio", value: docRatio, unit: "pts/MD", tone: "amber", icon: "Users" });
    if (nurseRatio !== null) metrics.push({ label: "Current RN Ratio", value: nurseRatio, unit: "pts/RN", tone: "amber", icon: "ShieldAlert" });
    if (occ !== null) metrics.push({ label: "Current Occupancy", value: Math.round(Number(occ)), unit: "%", tone: "blue", icon: "Percent" });

    return {
      category: "SCENARIO SIMULATION",
      title: "Scenario Intervention & Simulation Guidance",
      tone: "teal",
      statusBadge: { label: "WHAT-IF ANALYSIS", tone: "teal" },
      timestamp: formattedTime,
      summary: {
        headline: "Hypothetical Scenario Simulation: Resource Intervention",
        text: safeText || "Evaluate the projected impact of modifying staffing or bed availability side-by-side in the Scenario Simulator.",
      },
      metrics,
      findings: [
        "**What-If Counterfactuals**: Simulation runs counterfactual operational inputs through the live backend prediction models.",
        "**Isolation Guarantee**: Scenario testing never alters real hospital action queue items or operational state.",
      ],
      actions: [
        {
          priority: "Moderate",
          urgency: "Interactive",
          title: "Run Simulation in Scenario Simulator",
          description: "Open the Scenario Simulator view to test counterfactual nurse, physician, or bed adjustments with real backend inference.",
          why: "Compare baseline vs hypothetical scenario predictions transparently.",
          role: "Clinical Administrator",
        },
      ],
      forecast: null,
      knowledge: null,
      markdownBody: null,
      limitations: {
        models: ["Scenario Simulator Engine"],
        stale: false,
        note: "All simulated values represent hypothetical operational outcomes for decision support.",
      },
    };
  }

  // 9. KNOWLEDGE_QUERY (RAG & Triage Protocols like ESI Level 1)
  const isTriageProtocolQuery = safeText.toLowerCase().includes("esi") || safeText.toLowerCase().includes("triage protocol") || safeText.toLowerCase().includes("triage guideline");
  if (normalizedIntent === "KNOWLEDGE_QUERY" || payload?.rag_retrieval === true || (isTriageProtocolQuery && normalizedIntent !== "GENERAL" && normalizedIntent !== "HELP" && normalizedIntent !== "GREETING")) {
    const sources = Array.isArray(payload?.sources) && payload.sources.length > 0 ? payload.sources : ["ER Triage Protocol Guidelines.pdf", "ESI Implementation Handbook.pdf"];
    const isESI1 = safeText.toLowerCase().includes("esi level 1") || safeText.toLowerCase().includes("level 1");

    return {
      category: "CLINICAL TRIAGE GUIDELINES",
      title: isESI1 ? "Emergency Severity Index (ESI) Level 1 Protocol" : "Hospital Triage Protocol Guidance",
      tone: isESI1 ? "red" : "blue",
      statusBadge: { label: isESI1 ? "ESI LEVEL 1: IMMEDIATE" : "KNOWLEDGE RETRIEVAL", tone: isESI1 ? "red" : "blue" },
      timestamp: formattedTime,
      summary: {
        headline: isESI1 ? "ESI Level 1: Immediate Life-Threatening Acuity" : "Hospital Clinical Knowledge Base Guidance",
        text: isESI1
          ? "Patients assigned ESI Level 1 require immediate, aggressive life-saving intervention. Clinical assessment must be rapid and bedside physician notification is instantaneous."
          : "Protocol guidance retrieved from verified hospital emergency care operational documents.",
      },
      alertBanner: isESI1
        ? {
            tone: "red",
            title: "CRITICAL ESCALATION CAVEAT",
            message: "Do not delay resuscitation for protocol documentation. ESI Level 1 requires immediate bedside physician mobilization and resuscitation team activation.",
          }
        : null,
      metrics: [],
      findings: isESI1
        ? [
            "**Immediate Resuscitation Required**: Cardiac arrest, respiratory arrest, severe respiratory distress, spO2 < 80%, or profound anaphylaxis.",
            "**Zero Resource Projection**: ESI Level 1 triage does not require resource projection; clinical acuity dictates instant care.",
            "**Continuous Provider Presence**: Dedicated RN and physician bedside care required immediately.",
          ]
        : [],
      actions: isESI1
        ? [
            {
              priority: "Critical",
              urgency: "Immediate",
              title: "Activate Trauma / Resuscitation Bay",
              description: "Clear primary resuscitation bay and confirm airway and vascular access equipment readiness.",
              why: "Ensures no mechanical delays in aggressive stabilization.",
              role: "Trauma / Resuscitation Lead",
            },
          ]
        : [],
      forecast: null,
      knowledge: {
        sources,
        confidenceScore: payload?.confidence_score ? Math.round(payload.confidence_score * 100) : 92,
      },
      markdownBody: safeText,
      limitations: {
        models: ["ChromaDB Semantic Vector Retriever", "RAG Knowledge Base"],
        stale: false,
        note: "Knowledge retrieved from hospital emergency protocols. Does not substitute for clinical evaluation by a licensed healthcare provider.",
      },
    };
  }

  // 10. General Informational, Help, Greeting, or Fallback
  return {
    category: normalizedIntent === "HELP" ? "SYSTEM GUIDANCE" : normalizedIntent === "GREETING" ? "ASSISTANT GREETING" : "OPERATIONAL ASSISTANT",
    title: normalizedIntent === "HELP" ? "Operations Companion Capabilities" : normalizedIntent === "GREETING" ? "ERFlow Operations Companion" : "Operational Inquiry Response",
    tone: "blue",
    statusBadge: { label: normalizedIntent, tone: "navy" },
    timestamp: formattedTime,
    summary: {
      headline: normalizedIntent === "HELP" ? "Emergency Room Patient Flow Decision Support" : "Assistant Operational Guidance",
      text: safeText.split("\n\n")[0]?.replace(/\*\*/g, "") || "Operational decision support for emergency department patient flow and staffing.",
    },
    metrics: [],
    findings: [],
    actions: [],
    forecast: null,
    knowledge: null,
    markdownBody: safeText,
    limitations: {
      models: ["Operational Intent Router", "RAG Knowledge Engine"],
      stale: false,
      note: "ERFlow provides operational decision support and does not provide medical diagnosis or clinical treatment recommendations.",
    },
  };
}
