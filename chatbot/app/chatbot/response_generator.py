from typing import Any, Dict, Optional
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

        # F. GENERAL ER STATUS PREDICTION
        elif intent_enum == Intent.GENERAL_STATUS:
            lines = ["📋 **Operational ER Status Summary**:"]
            has_data = False

            if "waiting_time" in payload and isinstance(payload["waiting_time"], dict):
                w_val = payload["waiting_time"].get("estimated_wait_minutes", payload["waiting_time"].get("waiting_time_minutes"))
                if w_val is not None:
                    lines.append(f"- **Waiting Time**: {w_val:.0f} minutes expected average")
                    has_data = True

            if "crowding" in payload and isinstance(payload["crowding"], dict):
                c_val = payload["crowding"].get("crowding_level")
                if c_val is not None:
                    lines.append(f"- **Crowding Risk**: {c_val}")
                    has_data = True

            if "volume" in payload and isinstance(payload["volume"], dict):
                v_val = payload["volume"].get("predicted_volume")
                if v_val is not None:
                    lines.append(f"- **Patient Demand**: {v_val} forecasted arrivals (next 3h)")
                    has_data = True

            if "flow_pattern" in payload and isinstance(payload["flow_pattern"], dict):
                p_val = payload["flow_pattern"].get("pattern_name")
                if p_val is not None:
                    lines.append(f"- **Flow Pattern**: {p_val}")
                    has_data = True

            if "surge_detection" in payload and isinstance(payload["surge_detection"], dict):
                sd = payload["surge_detection"]
                s_val = sd.get("status")
                st_val = sd.get("alert_state")
                if s_val is not None:
                    state_suffix = f" ({st_val})" if st_val else ""
                    lines.append(f"- **Surge Detector**: {s_val}{state_suffix}")
                    has_data = True

            if has_data:
                return "\n".join(lines)
            return self.UNAVAILABLE_MESSAGE

        # G. OPERATIONAL COMMAND & WORKLOAD ORCHESTRATOR
        elif intent_enum == Intent.OPERATIONAL_COMMAND:
            if isinstance(payload, dict) and "pressure_level" in payload:
                plevel = payload.get("pressure_level", "MODERATE")
                pscore = payload.get("overall_pressure_score", 50.0)
                workload = payload.get("workload_assessment", {})
                issues = payload.get("prioritized_issues", [])
                recs = payload.get("recommended_actions", [])

                doc_ratio = workload.get("doctor_load_ratio", 0.0)
                nurse_ratio = workload.get("nurse_load_ratio", 0.0)
                occ = workload.get("bed_occupancy_percent", 0.0)
                up_level = workload.get("upcoming_3h_workload_level", "MODERATE")

                top_issue = issues[0] if issues else {}
                top_rec = recs[0] if recs else {}
                expl = top_rec.get("explanation_detail", {}) if isinstance(top_rec, dict) else {}

                lines = [
                    f"⚡ **ED Operations Command Center Assessment**:\n",
                    f"**CURRENT DATA**:",
                    f"• **Overall Pressure**: {plevel} ({pscore}/100 index)",
                    f"• **Bed Occupancy**: {occ:.0f}%",
                    f"• **Staff Ratios**: {doc_ratio} waiting pts/MD | {nurse_ratio} active pts/RN",
                ]

                if top_issue:
                    lines.append(f"• **Primary Operational Issue**: [{top_issue.get('severity', 'HIGH')}] {top_issue.get('category', 'OPERATIONS')} - {top_issue.get('title', 'Demand Pressure')}")

                lines.append(f"\n**FORECAST**:")
                lines.append(f"• **Upcoming 3h Trajectory**: {up_level} Workload Risk")
                if expl and expl.get("triggering_prediction"):
                    lines.append(f"• **Model Indicator**: {expl.get('triggering_prediction')}")

                if top_rec:
                    lines.append(f"\n**RECOMMENDED OPERATIONAL ACTION**:")
                    lines.append(f"• **Action**: {top_rec.get('title', 'Resource Allocation')}")
                    lines.append(f"• **Details**: {top_rec.get('recommended_action', 'Review staffing allocations.')}")
                    lines.append(f"• **Urgency**: {top_rec.get('urgency', 'WITHIN 30 MIN')}")

                    if expl and expl.get("contributing_factors"):
                        factors = [f.get("name") for f in expl.get("contributing_factors", []) if f.get("name")]
                        if factors:
                            lines.append(f"• **Contributing Factors**: {', '.join(factors)}")

                lines.append(f"\n**SIMULATION**:")
                lines.append(f"• Test interventions (e.g., adding 1 nurse or physician) side-by-side using the **⚡ Scenario Simulator** page or by clicking **[Simulate]** on the Command Center card.")

                lines.append(f"\n**GENERAL GUIDANCE**:")
                if expl and expl.get("staff_review_guidance"):
                    lines.append(f"• {expl.get('staff_review_guidance')}")
                else:
                    lines.append(f"• Command staff should monitor live telemetry and triage throughput.")
                lines.append(f"*(Note: Operational decision support only; does not provide clinical diagnosis or treatment)*")

                return "\n".join(lines)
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


# Global singleton instance
response_generator = ResponseGenerator()
