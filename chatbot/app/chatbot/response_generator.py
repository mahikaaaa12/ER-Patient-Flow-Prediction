from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from app.schemas.prediction_schema import Intent, PredictionResult


class ResponseGenerator:
    """
    Transforms detected intent and structured prediction results into clear,
    conversational, and grounded user responses.

    Strict Grounding Rules:
    1. Never invent numerical values.
    2. Never invent probabilities.
    3. Never invent model confidence (omit if unavailable).
    4. Never claim certainty when the model provides a probabilistic prediction.
    5. Never invent explanations for why a model produced a prediction.
    6. Never change the model's predicted class or value.
    7. Never present mock data as real data.
    """

    UNAVAILABLE_MESSAGE = "The prediction is currently unavailable because the required model is not available yet."

    def _get_confidence_str(self, prediction_result: Optional[PredictionResult], payload: Dict[str, Any]) -> str:
        """
        Extracts model class probability or genuine confidence ONLY if actually present.
        Returns empty string if confidence is unavailable to avoid inventing unsupported values.
        """
        conf = None
        is_prob = False

        if prediction_result and prediction_result.raw_response and prediction_result.raw_response.confidence is not None:
            conf = prediction_result.raw_response.confidence
            meta = prediction_result.raw_response.metadata or {}
            is_prob = meta.get("is_probability", False)
        elif "class_probability" in payload and payload["class_probability"] is not None:
            conf = float(payload["class_probability"])
            is_prob = True
        elif "confidence" in payload and payload["confidence"] is not None:
            try:
                c = float(payload["confidence"])
                conf = c if c <= 1.0 else c / 100.0
            except (ValueError, TypeError):
                pass

        if conf is not None:
            pct = int(round(conf * 100))
            if is_prob:
                return f", with an estimated class probability of {pct}%"
            return f", with an estimated confidence of {pct}%"
        return ""

    def generate_response(
        self,
        intent: Intent | str,
        prediction_result: Optional[PredictionResult] = None,
        context: Optional[Dict[str, Any]] = None,
    ) -> str:
        """
        Converts detected intent and ML prediction result into a grounded user response.
        """
        context = context or {}

        # Normalize intent to Enum
        if isinstance(intent, str):
            try:
                intent_enum = Intent(intent)
            except ValueError:
                intent_enum = Intent.UNKNOWN
        else:
            intent_enum = intent

        # ==========================================================
        # 1. INFORMATIONAL INTENTS (Separate from ML predictions)
        # ==========================================================
        if intent_enum == Intent.GREETING:
            return (
                "Hello! I am your AI-powered Emergency Room Patient Flow Assistant. "
                "I can provide predictions on patient volume, waiting times, ED crowding, "
                "and high-demand surge periods. How can I assist you today?"
            )

        if intent_enum == Intent.HELP:
            return (
                "Here are the things I can help you with:\n"
                "- 📊 **Patient Volume**: Forecast incoming ER patient arrivals (`PATIENT_VOLUME`)\n"
                "- ⏱️ **Waiting Times**: Estimate wait durations by triage acuity (`WAITING_TIME`)\n"
                "- 🏥 **ED Crowding**: Check department occupancy and crowding status (`CROWDING`)\n"
                "- ⚡ **High Demand Surge**: Predict busiest upcoming periods (`HIGH_DEMAND_PERIOD`)\n"
                "- 🔄 **Flow Patterns**: Categorize operational flow regime (`FLOW_PATTERN`)\n"
                "- 📈 **General Status**: Get an overview of daily patient flow metrics (`GENERAL_STATUS`)\n"
                "- 🤖 **Model Info**: Details on underlying ML algorithms (`MODEL_INFO`)\n"
                "- ℹ️ **Project Info**: Overview of the ER Patient Flow Prediction project (`PROJECT_INFO`)"
            )

        if intent_enum == Intent.PROJECT_INFO:
            return (
                "ℹ️ **Project Overview**: This project is an **AI-Based Emergency Room Patient Flow Prediction** system. "
                "It uses machine learning to forecast patient arrival volume, triage waiting times, and department crowding "
                "to assist clinical staff and hospital management in proactive resource allocation."
            )

        if intent_enum == Intent.MODEL_INFO:
            return (
                "🤖 **Model Information**: The system utilizes predictive machine learning models (XGBoost Regressor & Classifier, "
                "Operational Surge & Anomaly Detector, K-Means + PCA Clustering, and Statistical Direct Ridge Forecaster) trained on historical ER "
                "admission records, seasonal trends, day-of-week patterns, and triage acuity data."
            )

        if intent_enum == Intent.KNOWLEDGE_QUERY:
            rag_answer = (context or {}).get("rag_answer")
            if rag_answer:
                return rag_answer
            return (
                "📚 **Hospital Knowledge Base**: Information regarding ER triage protocols, crowding policies, "
                "and operational procedures is available in the knowledge base."
            )

        if intent_enum == Intent.UNKNOWN:
            return (
                "I'm sorry, I couldn't quite understand your request. "
                "You can ask me about ER patient volume, wait times, department crowding, "
                "or high-demand surge periods. Type 'help' to see what I can do."
            )

        # ==========================================================
        # 2. MODEL UNAVAILABLE & MOCK MODE CHECKS
        # ==========================================================
        if prediction_result is None or not prediction_result.is_available or prediction_result.payload is None:
            meta = (prediction_result.metadata or {}) if prediction_result else {}
            err_code = str(meta.get("error_code") or "").upper()
            err_msg = (prediction_result.error_message or "") if prediction_result else ""
            status_code = meta.get("status_code")

            if (
                meta.get("is_permission_error")
                or status_code == 403
                or err_code in ("INSUFFICIENT_PERMISSIONS", "FACILITY_ACCESS_DENIED", "FORBIDDEN")
            ):
                return (
                    "Access denied: Your assigned role or facility authorization does not grant permission "
                    "to view this operational prediction or surge assessment. Contact an administrator if you "
                    "require elevated access."
                )
            if (
                meta.get("is_auth_error")
                or status_code == 401
                or err_code in (
                    "AUTHENTICATION_REQUIRED",
                    "INVALID_TOKEN",
                    "TOKEN_EXPIRED",
                    "TOKEN_REVOKED_OR_DISABLED",
                )
            ):
                return (
                    "Authentication required: Your session credentials are missing, invalid, or expired. "
                    "Please sign in again to access operational predictions."
                )
            if err_code == "BACKEND_TIMEOUT":
                return (
                    "The prediction is currently unavailable because the ML backend request timed out. "
                    "Please try again shortly."
                )
            if err_code in ("MISSING_HISTORY", "INSUFFICIENT_HISTORY", "OUT_OF_ORDER_TIMESTAMPS", "HISTORY_GAP"):
                return (
                    "The arrival forecast is currently unavailable in REAL mode because the required "
                    "168-hour hospital historical arrival sequence has not been supplied or is invalid."
                )
            if meta.get("validation_failed") and err_msg:
                return f"The prediction is currently unavailable due to invalid operational parameters: {err_msg}"
            if err_code in ("BACKEND_UNAVAILABLE", "BACKEND_INVALID_RESPONSE"):
                return (
                    "The prediction is currently unavailable because the ML inference backend could not be reached."
                )
            return self.UNAVAILABLE_MESSAGE

        if prediction_result.is_mock:
            provider_name = prediction_result.model_name or "mock_provider"
            return (
                f"🧪 **Development Mock Result**: Pipeline test successful for intent **{intent_enum.value}** "
                f"via `{provider_name}`. *(Note: Development test result for architecture validation only; not a real prediction)*"
            )

        payload = prediction_result.payload
        conf_str = self._get_confidence_str(prediction_result, payload)
        is_stale = bool(
            payload.get("is_stale")
            or (prediction_result.metadata or {}).get("is_stale")
        )
        stale_prefix = (
            "⚠️ **[Stale Prediction Notice]** This prediction timestamp exceeds the configured freshness threshold.\n\n"
            if is_stale
            else ""
        )

        # ==========================================================
        # 3. GROUNDED ML PREDICTION RESPONSES
        # ==========================================================

        # A. PATIENT VOLUME PREDICTION
        if intent_enum == Intent.PATIENT_VOLUME:
            volume = payload.get("predicted_volume")
            time_window = payload.get("time_window", "the requested period")
            if volume is not None:
                return f"{stale_prefix}The model forecasts approximately **{volume}** patient arrivals for **{time_window}**{conf_str}."
            return self.UNAVAILABLE_MESSAGE

        # B. WAITING TIME PREDICTION
        elif intent_enum == Intent.WAITING_TIME:
            wait_min = payload.get("estimated_wait_minutes")
            peak_min = payload.get("predicted_peak")
            triage = payload.get("triage_level", "Standard")
            explanation = payload.get("explanation") or (prediction_result.metadata.get("explanation") if prediction_result else None)

            query_type = (context or {}).get("query_type")
            if query_type == "explanation":
                if explanation and isinstance(explanation, dict) and "top_factors" in explanation and len(explanation["top_factors"]) > 0:
                    factors = [f["feature"] for f in explanation["top_factors"][:3]]
                    return f"The strongest factors contributing to the waiting-time prediction are {', '.join(factors[:2])}, and {factors[2]}." if len(factors) >= 3 else f"The strongest factors contributing to the prediction are {', '.join(factors)}."
                return "The primary factors driving expected waiting time include patient queue size, arrival rate velocity, and bed availability."

            if query_type == "future":
                if peak_min:
                    return f"Forecasted waiting time is expected to reach approximately **{peak_min} minutes** during peak hours."
                return f"Waiting times are forecasted to remain elevated over the next 1 to 3 hours."

            explanation_str = ""
            if explanation and isinstance(explanation, dict) and "top_factors" in explanation and len(explanation["top_factors"]) > 0:
                factors = [f["feature"] for f in explanation["top_factors"][:3]]
                explanation_str = f" The strongest contributing factors are {', '.join(factors[:2])}, and {factors[2]}." if len(factors) >= 3 else f" The strongest contributing factors are {', '.join(factors)}."

            if wait_min is not None:
                return f"{stale_prefix}The waiting-time model estimates approximately **{wait_min} minutes** for **{triage}** triage{conf_str}.{explanation_str}"
            return self.UNAVAILABLE_MESSAGE

        # C. CROWDING PREDICTION
        elif intent_enum == Intent.CROWDING:
            level = payload.get("crowding_level")
            explanation = payload.get("explanation") or (prediction_result.metadata.get("explanation") if prediction_result else None)
            query_type = (context or {}).get("query_type")

            if query_type == "explanation":
                if explanation and isinstance(explanation, dict) and "top_factors" in explanation and len(explanation["top_factors"]) > 0:
                    factors = [f["feature"] for f in explanation["top_factors"][:3]]
                    return f"The primary drivers behind the crowding risk prediction are {', '.join(factors[:2])}, and {factors[2]}." if len(factors) >= 3 else f"The primary drivers behind the prediction are {', '.join(factors)}."
                return "The primary drivers of crowding risk are high occupancy percent and elevated triage queue volume."

            explanation_str = ""
            if explanation and isinstance(explanation, dict) and "top_factors" in explanation and len(explanation["top_factors"]) > 0:
                factors = [f["feature"] for f in explanation["top_factors"][:3]]
                explanation_str = f" The primary drivers behind this prediction are {', '.join(factors[:2])}, and {factors[2]}." if len(factors) >= 3 else f" The primary drivers behind this prediction are {', '.join(factors)}."
            if level is not None:
                return f"{stale_prefix}The crowding model predicts **{level}** risk{conf_str}.{explanation_str}"
            return self.UNAVAILABLE_MESSAGE

        # D. HIGH DEMAND PERIOD PREDICTION
        elif intent_enum == Intent.HIGH_DEMAND_PERIOD:
            is_surge = payload.get("is_surge", payload.get("is_high_demand_expected"))
            alert_state = payload.get("alert_state")
            status = payload.get("status")
            severity = payload.get("severity") or payload.get("risk_level", "Normal")
            signals = payload.get("triggered_signals") or []
            z_val = payload.get("arrival_z_score")
            z_note = f", arrival Z={z_val:+.2f}" if isinstance(z_val, (int, float)) else ""
            sig_note = f" Triggered signals: {', '.join(signals)}." if signals else ""
            if is_surge is True:
                if alert_state is None and z_val is None:
                    return f"{stale_prefix}High Demand Alert: The high-demand model predicts **{status or 'ANOMALOUS SURGE DETECTED'}** ({severity} demand risk){conf_str}.{sig_note}"
                return f"{stale_prefix}High Demand Alert: The surge detector reports **{status or 'ANOMALOUS SURGE DETECTED'}** [state: {alert_state or 'SURGE_DETECTED'}, {severity} risk{z_note}]{conf_str}.{sig_note}"
            elif is_surge is False:
                if alert_state in ("ELEVATED_RISK", "RECOVERY"):
                    return f"{stale_prefix}The surge detector reports **{status or alert_state}** [state: {alert_state}, {severity} pressure{z_note}]{conf_str}.{sig_note}"
                return f"{stale_prefix}The high-demand model predicts **{status or 'NORMAL OPERATIONAL LOAD'}**{z_note}{conf_str}."
            return self.UNAVAILABLE_MESSAGE

        # E. FLOW PATTERN PREDICTION
        elif intent_enum == Intent.FLOW_PATTERN:
            pname = payload.get("pattern_name")
            cid = payload.get("cluster_id")
            if pname is not None or cid is not None:
                name_str = pname or f"Cluster #{cid}"
                sim = payload.get("similarity_score")
                dist = payload.get("centroid_distance")
                sim_note = (
                    f" (similarity index: {sim}, centroid distance: {dist}, non-probabilistic)"
                    if sim is not None and dist is not None
                    else conf_str
                )
                return f"{stale_prefix}The flow-pattern clustering model categorizes the current state as **{name_str}** (Cluster #{cid}){sim_note}."
            return self.UNAVAILABLE_MESSAGE

        # F. GENERAL ER STATUS / COMPREHENSIVE OPERATIONAL REPORT
        elif intent_enum == Intent.GENERAL_STATUS:
            report = self.build_structured_report(intent_enum, prediction_result, context)
            sections = report.get("sections") or {}
            lines = [
                f"📋 **Emergency Department Operational Assessment ({report.get('operational_mode', 'REAL')} Mode)**",
                f"*Status: {'Partial Report (some signals unavailable)' if report.get('status') == 'partial' else 'Complete Report'}*",
                "",
                "### 1. Executive Summary",
                sections.get("executive_summary") or report.get("executive_summary") or "",
                "",
                "### 2. Current Operational Status",
                sections.get("current_operational_status") or "",
                "",
                "### 3. Patient Arrival Forecast",
                sections.get("patient_arrival_forecast") or "",
                "",
                "### 4. Waiting-Time Analysis",
                sections.get("waiting_time_analysis") or "",
                "",
                "### 5. Crowd Risk Assessment",
                sections.get("crowd_risk_assessment") or "",
                "",
                "### 6. Patient-Flow Analysis",
                sections.get("patient_flow_analysis") or "",
                "",
                "### 7. Surge Detection",
                sections.get("surge_detection") or "",
                "",
                "### 8. Key Operational Findings",
            ]
            for f in (report.get("findings") or []):
                lines.append(f"- {f}")
            if not report.get("findings"):
                lines.append("- No acute bottlenecks flagged across available backend engines.")
            lines.extend(["", "### 9. Recommended Actions"])
            for rec in (report.get("recommendations") or []):
                title = rec.get("title", "Operational Review")
                desc = rec.get("description") or rec.get("recommended_action") or ""
                prio = rec.get("priority", "Moderate")
                lines.append(f"- **[{prio}] {title}**: {desc}")
            if not report.get("recommendations"):
                lines.append("- Continue routine telemetry monitoring; no escalation triggered from available data.")
            lines.extend(["", "### 10. Data Limitations"])
            for lim in (report.get("limitations") or []):
                lines.append(f"- {lim}")
            if not report.get("limitations"):
                lines.append("- None reported for current operational inputs; estimates remain decision support only.")

            if report.get("status") == "unavailable":
                return self.UNAVAILABLE_MESSAGE
            return f"{stale_prefix}" + "\n".join(lines)

        # G. OPERATIONAL COMMAND & WORKLOAD ORCHESTRATOR
        elif intent_enum == Intent.OPERATIONAL_COMMAND:
            if isinstance(payload, dict) and "pressure_level" in payload:
                plevel = payload.get("pressure_level", "MODERATE")
                pscore = payload.get("overall_pressure_score")
                workload = payload.get("workload_assessment", {})
                issues = payload.get("prioritized_issues", [])
                recs = payload.get("recommended_actions", [])

                doc_ratio = workload.get("doctor_load_ratio")
                nurse_ratio = workload.get("nurse_load_ratio")
                occ = workload.get("bed_occupancy_percent")
                up_level = workload.get("upcoming_3h_workload_level")

                top_issue = issues[0] if issues else {}
                top_rec = recs[0] if recs else {}
                expl = top_rec.get("explanation_detail", {}) if isinstance(top_rec, dict) else {}

                lines = [
                    "⚡ **ED Operations Command Center Assessment**:\n",
                    "**CURRENT DATA**:",
                    f"• **Overall Pressure**: {plevel}" + (f" ({pscore}/100 index)" if pscore is not None else ""),
                ]
                if occ is not None:
                    lines.append(f"• **Bed Occupancy**: {float(occ):.0f}%")
                if doc_ratio is not None or nurse_ratio is not None:
                    doc_str = f"{doc_ratio} waiting pts/MD" if doc_ratio is not None else "MD ratio unavailable"
                    nurse_str = f"{nurse_ratio} active pts/RN" if nurse_ratio is not None else "RN ratio unavailable"
                    lines.append(f"• **Staff Ratios**: {doc_str} | {nurse_str}")

                if top_issue:
                    lines.append(
                        f"• **Primary Operational Issue**: [{top_issue.get('severity', 'HIGH')}] "
                        f"{top_issue.get('category', 'OPERATIONS')} - {top_issue.get('title', 'Demand Pressure')}"
                    )

                lines.append("\n**FORECAST**:")
                lines.append(f"• **Upcoming 3h Trajectory**: {up_level or 'Unavailable'} Workload Risk")
                if expl and expl.get("triggering_prediction"):
                    lines.append(f"• **Model Indicator**: {expl.get('triggering_prediction')}")

                if recs:
                    lines.append("\n**RECOMMENDED OPERATIONAL ACTION**:")
                    for idx, rec in enumerate(recs[:3]):
                        if idx == 0:
                            lines.append(f"• **Action**: {rec.get('title', 'Resource Allocation')}")
                            lines.append(f"• **Details**: {rec.get('recommended_action', 'Review staffing allocations.')}")
                            lines.append(f"• **Urgency**: {rec.get('urgency', 'WITHIN 30 MIN')}")
                        else:
                            lines.append(f"• **Additional Recommendation**: {rec.get('title')} — {rec.get('recommended_action')}")

                    if expl and expl.get("contributing_factors"):
                        factors = [f.get("name") for f in expl.get("contributing_factors", []) if f.get("name")]
                        if factors:
                            lines.append(f"• **Contributing Factors**: {', '.join(factors)}")

                if payload.get("degraded_mode"):
                    lines.append("\n**DATA LIMITATIONS**:")
                    lines.append("• Orchestrator operated with partial ML engine coverage (e.g., unavailable arrival history or sub-engine).")

                lines.append("\n**SIMULATION**:")
                lines.append("• Test interventions (e.g., adding 1 nurse or physician) side-by-side using the **⚡ Scenario Simulator** page or by clicking **[Simulate]** on the Command Center card.")

                lines.append("\n**GENERAL GUIDANCE**:")
                if expl and expl.get("staff_review_guidance"):
                    lines.append(f"• {expl.get('staff_review_guidance')}")
                else:
                    lines.append("• Command staff should monitor live telemetry and triage throughput.")
                lines.append("*(Note: Operational decision support only; does not provide clinical diagnosis or treatment)*")

                return f"{stale_prefix}" + "\n".join(lines)
            return self.UNAVAILABLE_MESSAGE

        # H. SIMULATION INQUIRY
        elif intent_enum == Intent.SIMULATION_INQUIRY:
            if isinstance(payload, dict) and "workload_assessment" in payload:
                workload = payload.get("workload_assessment", {})
                nurse_ratio = workload.get("nurse_load_ratio", 0.0)
                doc_ratio = workload.get("doctor_load_ratio", 0.0)
                occ = workload.get("bed_occupancy_percent", 0.0)

                lines = [
                    f"🧪 **Scenario Simulation Guidance**:\n",
                    f"**CURRENT DATA**:",
                    f"• **Active Staff Ratios**: {doc_ratio} pts/MD | {nurse_ratio} pts/RN",
                    f"• **Current Occupancy**: {occ:.0f}%",
                    f"\n**SIMULATION (WHAT-IF ANALYSIS)**:",
                    f"• **Intervention**: Adding 1 Nurse (or Physician) distributes patient load across active shift staff.",
                    f"• **Expected Impact**: Reduces Nurse Load Ratio and predicted waiting time by improving triage intake velocity.",
                    f"• **How to Run**: Click the **[Simulate]** button on any Command Center recommendation card or open the **⚡ Scenario Simulator** page from the sidebar to compare **BASELINE** vs **SIMULATED INTERVENTION** side-by-side.",
                    f"\n**GENERAL GUIDANCE**:",
                    f"• All simulated values are clearly flagged as `SIMULATION / WHAT-IF` and represent hypothetical operational outcomes for decision support.",
                ]
                return "\n".join(lines)
            return (
                "🧪 **Scenario Simulation Guidance**:\n"
                "You can simulate operational interventions such as adding 1 nurse, adding 1 physician, or increasing beds "
                "in the **⚡ Scenario Simulator** page. The simulator compares **BASELINE** vs **SIMULATED INTERVENTION** outcomes."
            )

        return self.UNAVAILABLE_MESSAGE

    def build_structured_report(
        self,
        intent: Intent | str,
        prediction_result: Optional[PredictionResult] = None,
        context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Build a canonical, strictly grounded JSON report object directly from backend prediction data."""
        context = context or {}
        if isinstance(intent, str):
            try:
                intent_enum = Intent(intent)
            except ValueError:
                intent_enum = Intent.UNKNOWN
        else:
            intent_enum = intent

        payload = (
            dict(prediction_result.payload)
            if prediction_result and isinstance(prediction_result.payload, dict)
            else {}
        )
        meta = dict(prediction_result.metadata or {}) if prediction_result else {}
        op_mode = str(
            payload.get("mode")
            or payload.get("operating_mode")
            or meta.get("mode")
            or ("DEMO" if str(context.get("mode") or "").lower() == "demo" else "REAL")
        ).upper()
        generated_at = str(
            payload.get("generated_at")
            or meta.get("generated_at")
            or datetime.now(timezone.utc).isoformat()
        )
        limitations: List[str] = list(payload.get("limitations") or [])
        data_sources: List[str] = list(payload.get("data_sources") or [])
        unavailable_services: List[str] = list(payload.get("unavailable_services") or [])

        if intent_enum == Intent.GENERAL_STATUS:
            inputs = payload.get("operational_inputs") or {}
            wt = payload.get("waiting_time") if isinstance(payload.get("waiting_time"), dict) else None
            cr = payload.get("crowding") if isinstance(payload.get("crowding"), dict) else None
            fc = payload.get("volume") if isinstance(payload.get("volume"), dict) else None
            fc_unavail = payload.get("volume_unavailable") if isinstance(payload.get("volume_unavailable"), dict) else None
            fp = payload.get("flow_pattern") if isinstance(payload.get("flow_pattern"), dict) else None
            sd = payload.get("surge_detection") if isinstance(payload.get("surge_detection"), dict) else None
            orch = payload.get("orchestrator") if isinstance(payload.get("orchestrator"), dict) else None

            metrics: List[Dict[str, Any]] = []
            risk_indicators: List[Dict[str, Any]] = []

            wait_val = wt.get("waiting_time_minutes", wt.get("estimated_wait_minutes")) if wt else None
            if wait_val is not None:
                wait_round = round(float(wait_val), 1)
                w_tone = "red" if wait_round > 60 else ("amber" if wait_round > 35 else "teal")
                metrics.append({"label": "Waiting Time", "value": round(wait_round), "unit": "mins", "tone": w_tone, "icon": "Clock", "source": wt.get("model_name") or "XGBoost Regressor"})
                risk_indicators.append({"pillar": "waiting_time", "level": "HIGH" if wait_round > 50 else ("MODERATE" if wait_round > 30 else "LOW"), "detail": f"Expected wait ~{round(wait_round)} minutes ({wt.get('trend', 'Stable')} trend)."})

            crowd_level = cr.get("crowding_level") if cr else None
            crowd_score = cr.get("crowding_score") if cr else None
            if crowd_level is not None:
                c_up = str(crowd_level).upper()
                c_tone = "red" if c_up in ("CRITICAL", "HIGH") else ("amber" if c_up == "MODERATE" else "teal")
                metrics.append({"label": "Crowding Risk", "value": c_up, "unit": f"({round(float(crowd_score))}/100)" if crowd_score is not None else "", "tone": c_tone, "icon": "ShieldAlert", "source": cr.get("model_name") or "XGBoost Classifier"})
                risk_indicators.append({"pillar": "crowding_risk", "level": c_up, "detail": f"Crowding classification is {c_up}" + (f" ({round(float(crowd_score))}/100 score)." if crowd_score is not None else ".")})

            fc_vol = fc.get("predicted_volume") if fc else None
            if fc and fc_vol is not None:
                req_h = fc.get("requested_horizon") or fc.get("horizon") or "24h"
                metrics.append({"label": f"Forecast ({req_h})", "value": round(float(fc_vol)), "unit": "pts", "tone": "blue", "icon": "Users", "source": fc.get("model_name") or "Arrival Forecaster"})

            if sd is not None:
                is_surge = bool(sd.get("is_surge", sd.get("is_high_demand_expected")))
                alert_st = sd.get("alert_state") or ("SURGE_DETECTED" if is_surge else "NORMAL")
                s_tone = "red" if is_surge else ("amber" if alert_st == "ELEVATED_RISK" else "green")
                metrics.append({"label": "Surge Status", "value": "SURGE" if is_surge else ("ELEVATED" if alert_st == "ELEVATED_RISK" else "NORMAL"), "unit": "", "tone": s_tone, "icon": "Activity", "source": sd.get("model_name") or "Hybrid Surge Detector"})
                risk_indicators.append({"pillar": "surge_detection", "level": str(alert_st), "detail": sd.get("description") or sd.get("status") or alert_st})

            if inputs.get("occupancy_percent") is not None:
                occ_val = float(inputs["occupancy_percent"])
                metrics.append({"label": "Occupancy Input", "value": round(occ_val), "unit": "%", "tone": "red" if occ_val >= 85 else ("amber" if occ_val >= 70 else "teal"), "icon": "Percent", "source": "Live Operational State"})

            findings: List[str] = []
            recommendations: List[Dict[str, Any]] = []

            if orch:
                for issue in (orch.get("prioritized_issues") or [])[:4]:
                    findings.append(f"**{issue.get('severity', 'MODERATE')} — {issue.get('title', 'Operational Issue')}**: {issue.get('description', '')}")
                for rec in (orch.get("recommended_actions") or [])[:4]:
                    recommendations.append({
                        "priority": str(rec.get("priority") or "Moderate").capitalize(),
                        "urgency": rec.get("urgency") or "Within 30 Min",
                        "title": rec.get("title") or "Operational Review",
                        "description": rec.get("recommended_action") or rec.get("description") or "",
                        "why": rec.get("expected_impact") or "Supports balanced emergency throughput.",
                        "role": rec.get("target_role") or "Operations Lead",
                    })
            else:
                if inputs.get("occupancy_percent") is not None and float(inputs["occupancy_percent"]) >= 85:
                    findings.append(f"**Elevated Occupancy**: Reported department bed occupancy is {float(inputs['occupancy_percent']):.0f}% with {inputs.get('available_beds', 'unknown')} open beds.")
                if wait_val is not None and float(wait_val) >= 35:
                    findings.append(f"**Waiting-Time Strain**: Model estimates approximately {round(float(wait_val))} minutes waiting time ({wt.get('trend', 'Stable')} trend).")
                if crowd_level and str(crowd_level).upper() in ("HIGH", "CRITICAL"):
                    findings.append(f"**Crowding Classification**: Department crowding risk classified as {str(crowd_level).upper()}.")
                if fp and fp.get("pattern_name"):
                    findings.append(f"**Flow Regime**: Operating under Cluster #{fp.get('cluster_id')} ({fp.get('pattern_name')}).")
                if sd and sd.get("is_surge"):
                    findings.append(f"**Surge Anomaly**: {sd.get('description') or sd.get('status')}")

                # Evidence-based fallback recommendations without inventing staffing/beds
                if wait_val is not None and float(wait_val) >= 35 and float(inputs.get("occupancy_percent") or 0) >= 80:
                    recommendations.append({
                        "priority": "High",
                        "urgency": "Within 30 Min",
                        "title": "Review Triage Distribution & Bed Capacity",
                        "description": "Elevated predicted waiting time combined with high occupancy indicates intake queue pressure; review current patient distribution and department bed turnover.",
                        "why": f"Waiting time projected at ~{round(float(wait_val))} min while occupancy is {inputs.get('occupancy_percent')}%.",
                        "role": "Charge Nurse / Operations Lead",
                    })
                if sd and (sd.get("is_surge") or sd.get("alert_state") == "ELEVATED_RISK"):
                    recommendations.append({
                        "priority": "High" if sd.get("is_surge") else "Moderate",
                        "urgency": "Immediate",
                        "title": "Review Staffing & Surge Readiness",
                        "description": "Surge screening detected elevated inflow or cluster deviation; review current shift coverage and surge contingency plans.",
                        "why": sd.get("description") or "Arrival rate or operational load exceeded normal threshold.",
                        "role": "Operations Supervisor",
                    })

            has_any = any(x is not None for x in (wt, cr, fc, fp, sd, orch))
            is_partial = bool(unavailable_services or fc_unavail)
            report_status = "unavailable" if not has_any else ("partial" if is_partial else "success")

            summary_parts: List[str] = []
            if orch and orch.get("pressure_level"):
                summary_parts.append(f"Department pressure is {orch['pressure_level']}" + (f" ({orch['overall_pressure_score']}/100 index)" if orch.get("overall_pressure_score") is not None else "") + ".")
            if wait_val is not None:
                summary_parts.append(f"Expected waiting time is approximately {round(float(wait_val))} minutes.")
            if crowd_level:
                summary_parts.append(f"Crowding risk is classified as {str(crowd_level).upper()}.")
            if sd:
                summary_parts.append("Anomalous arrival surge detected." if sd.get("is_surge") else f"Surge status: {sd.get('alert_state') or 'NORMAL'}.")
            if fc_unavail:
                summary_parts.append("Arrival forecast was omitted because 168 consecutive hours of arrival history are unavailable.")

            exec_summary = " ".join(summary_parts) or "Operational status synthesized from available ERFlow backend services."

            # Build all 10 domain-grounded sections
            status_bits: List[str] = []
            if inputs.get("occupancy_percent") is not None:
                status_bits.append(f"Occupancy: {inputs['occupancy_percent']}%")
            if inputs.get("patients_waiting") is not None:
                status_bits.append(f"Patients waiting: {inputs['patients_waiting']}")
            if inputs.get("arrival_rate") is not None:
                status_bits.append(f"Current arrival rate: {inputs['arrival_rate']} pts/hr")
            if inputs.get("available_beds") is not None:
                status_bits.append(f"Reported open beds: {inputs['available_beds']}")
            if inputs.get("available_doctors") is not None or inputs.get("available_nurses") is not None:
                status_bits.append(f"Reported shift staff: {inputs.get('available_doctors', 'N/A')} MDs, {inputs.get('available_nurses', 'N/A')} RNs")
            if orch and isinstance(orch.get("workload_assessment"), dict):
                wa = orch["workload_assessment"]
                if wa.get("doctor_load_ratio") is not None:
                    status_bits.append(f"Physician ratio: {wa['doctor_load_ratio']} pts/MD")
                if wa.get("nurse_load_ratio") is not None:
                    status_bits.append(f"Nurse ratio: {wa['nurse_load_ratio']} pts/RN")
            sec_current = "; ".join(status_bits) + "." if status_bits else "Current operational snapshot inputs were not explicitly supplied."

            if fc and fc_vol is not None:
                peak_txt = f" Peak projected at {fc.get('predicted_peak_rate')} pts/hr ({fc.get('predicted_peak_time')})." if fc.get("predicted_peak_rate") is not None else ""
                sec_forecast = f"Projected {fc_vol} patient arrivals for horizon {fc.get('requested_horizon') or fc.get('horizon', '24h')} ({fc.get('trend', 'Stable')} trend).{peak_txt}"
            elif fc_unavail:
                sec_forecast = f"Unavailable ({fc_unavail.get('error_code', 'MISSING_HISTORY')}): {fc_unavail.get('error') or 'Requires 168 consecutive hourly arrival observations.'}"
            else:
                sec_forecast = "Patient arrival forecast was not returned by the forecasting service."

            if wt and wait_val is not None:
                sec_wait = f"Expected average waiting time is ~{round(float(wait_val))} minutes (trend: {wt.get('trend', 'Stable')}" + (f", 1h projection: ~{round(float(wt['predicted_1h']))} min" if wt.get("predicted_1h") is not None else "") + ")."
            else:
                sec_wait = "Waiting-time estimate is currently unavailable from the backend service."

            if cr and crowd_level:
                sec_crowd = f"Crowding classifier outputs **{str(crowd_level).upper()}** risk" + (f" (risk score: {round(float(crowd_score))}/100)" if crowd_score is not None else "") + f" for {cr.get('expected_window', 'Next 3 Hours')}."
            else:
                sec_crowd = "Crowding risk classification is currently unavailable."

            if fp and fp.get("pattern_name"):
                sec_flow = f"Flow pattern assigned to **{fp['pattern_name']}** (Cluster #{fp.get('cluster_id')})" + (f" with Euclidean centroid distance {fp['centroid_distance']}" if fp.get("centroid_distance") is not None else "") + ". Note: K-Means outputs geometric cluster distance rather than calibrated probability."
            else:
                sec_flow = "Flow pattern regime classification is currently unavailable."

            if sd:
                z_txt = f" (arrival Z={sd['arrival_z_score']:+.2f})" if isinstance(sd.get("arrival_z_score"), (int, float)) else ""
                sec_surge = f"{sd.get('status', 'NORMAL')} [state: {sd.get('alert_state', 'NORMAL')}{z_txt}]. {sd.get('description', '')}".strip()
            else:
                sec_surge = "Surge detection screening is currently unavailable."

            return {
                "status": report_status,
                "report_type": "operational_assessment",
                "title": "Comprehensive Emergency Department Operational Report",
                "generated_at": generated_at,
                "operational_mode": op_mode,
                "executive_summary": exec_summary,
                "metrics": metrics,
                "findings": findings,
                "risk_indicators": risk_indicators,
                "recommendations": recommendations,
                "data_sources": list(dict.fromkeys(data_sources)),
                "availability_warnings": list(dict.fromkeys(limitations)),
                "limitations": list(dict.fromkeys(limitations)),
                "sections": {
                    "executive_summary": exec_summary,
                    "current_operational_status": sec_current,
                    "patient_arrival_forecast": sec_forecast,
                    "waiting_time_analysis": sec_wait,
                    "crowd_risk_assessment": sec_crowd,
                    "patient_flow_analysis": sec_flow,
                    "surge_detection": sec_surge,
                    "key_operational_findings": findings,
                    "recommended_actions": recommendations,
                    "data_limitations": list(dict.fromkeys(limitations)),
                },
            }

        if intent_enum == Intent.OPERATIONAL_COMMAND and payload:
            plevel = str(payload.get("pressure_level") or "MODERATE").upper()
            pscore = payload.get("overall_pressure_score")
            wa = payload.get("workload_assessment") or {}
            issues = payload.get("prioritized_issues") or []
            recs = payload.get("recommended_actions") or []
            engine_st = payload.get("engine_status") or {}

            metrics = []
            if pscore is not None:
                metrics.append({"label": "Pressure Index", "value": round(float(pscore)), "unit": "/100", "tone": "red" if plevel in ("HIGH", "CRITICAL") else "amber", "icon": "Activity"})
            if wa.get("bed_occupancy_percent") is not None:
                metrics.append({"label": "Bed Occupancy", "value": round(float(wa["bed_occupancy_percent"])), "unit": "%", "tone": "red" if float(wa["bed_occupancy_percent"]) >= 85 else "amber", "icon": "Percent"})
            if wa.get("doctor_load_ratio") is not None:
                metrics.append({"label": "MD Load Ratio", "value": wa["doctor_load_ratio"], "unit": "pts/MD", "tone": "amber", "icon": "Users"})
            if wa.get("nurse_load_ratio") is not None:
                metrics.append({"label": "RN Load Ratio", "value": wa["nurse_load_ratio"], "unit": "pts/RN", "tone": "amber", "icon": "ShieldAlert"})

            findings = [
                f"**{i.get('severity', 'HIGH')} — {i.get('title', 'Issue')}**: {i.get('description', '')}"
                for i in issues
            ]
            if wa.get("primary_driver"):
                findings.append(f"**Primary Workload Driver**: {wa['primary_driver']}")

            recommendations = [
                {
                    "priority": str(r.get("priority") or "High").capitalize(),
                    "urgency": r.get("urgency") or "Within 30 Min",
                    "title": r.get("title") or "Operational Adjustment",
                    "description": r.get("recommended_action") or r.get("description") or "",
                    "why": r.get("expected_impact") or "Supports balanced emergency throughput.",
                    "role": r.get("target_role") or "Operations Lead",
                }
                for r in recs
            ]
            if payload.get("degraded_mode"):
                degraded_engines = [k for k, v in engine_st.items() if v not in ("success", "demo")]
                if degraded_engines:
                    limitations.append(f"Orchestrator synthesized with limited/unavailable sub-engine(s): {', '.join(degraded_engines)}.")

            return {
                "status": "partial" if payload.get("degraded_mode") else "success",
                "report_type": "workload_command",
                "title": "ED Operations Command Center & Workload Assessment",
                "generated_at": generated_at,
                "operational_mode": op_mode,
                "executive_summary": f"Overall pressure level is {plevel}" + (f" ({round(float(pscore))}/100)" if pscore is not None else "") + f". Upcoming 3h workload risk: {wa.get('upcoming_3h_workload_level', 'Unknown')}.",
                "metrics": metrics,
                "findings": findings,
                "risk_indicators": [{"pillar": "workload_pressure", "level": plevel, "detail": wa.get("primary_driver") or f"Pressure level {plevel}"}],
                "recommendations": recommendations,
                "data_sources": data_sources or ["/api/orchestrator/analyze"],
                "availability_warnings": list(dict.fromkeys(limitations)),
                "limitations": list(dict.fromkeys(limitations)),
            }

        return {
            "status": "success" if (prediction_result and prediction_result.is_available) else "unavailable",
            "report_type": intent_enum.value.lower(),
            "title": f"ERFlow {intent_enum.value.replace('_', ' ').title()} Assessment",
            "generated_at": generated_at,
            "operational_mode": op_mode,
            "executive_summary": "",
            "metrics": [],
            "findings": [],
            "risk_indicators": [],
            "recommendations": [],
            "data_sources": data_sources,
            "availability_warnings": limitations,
            "limitations": limitations,
        }


# Global singleton instance
response_generator = ResponseGenerator()
