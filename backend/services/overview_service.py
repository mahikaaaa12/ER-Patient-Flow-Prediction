import time
import uuid
import logging
from datetime import datetime, timezone
from typing import Dict, Any, List

from .inference_executor import (
    InferenceCancelledError,
    inference_executor,
    is_current_inference_cancelled,
)
from .monitoring_service import monitoring_service
from .supervised_service import supervised_service
from .unsupervised_service import unsupervised_service
from .deep_learning_service import deep_learning_service
from ..config import get_prediction_freshness_config
from ..schemas.data_quality import DataQualityReport
from ..schemas.hospital_state import HospitalState
from ..schemas.overview import (
    DashboardOverviewResponse,
    AssistantQueryRequest,
    AssistantQueryResponse,
    AssistantInsightItem,
)

logger = logging.getLogger("erflow.overview_service")


class OverviewService:
    """Combines outputs from all three ML pillars for the Overview dashboard and AI Assistant using concurrent non-redundant execution."""

    def get_overview(self, state: HospitalState) -> DashboardOverviewResponse:
        req_id = f"req-{uuid.uuid4().hex[:8]}"
        t_start = time.perf_counter()

        engine_status: Dict[str, str] = {
            "forecast": "success",
            "waiting_time": "success",
            "crowding_risk": "success",
            "flow_pattern": "success",
            "surge_detection": "success",
        }
        engine_timings: Dict[str, float] = {}

        # 1. Primary Waiting Time Prediction (serves as input for downstream flow/surge features)
        if is_current_inference_cancelled():
            raise InferenceCancelledError(f"[{req_id}] Overview cancelled before waiting time prediction.")

        t0 = time.perf_counter()
        try:
            waiting = supervised_service.predict_waiting_time(state)
            engine_timings["waiting_time"] = (time.perf_counter() - t0) * 1000.0
        except InferenceCancelledError:
            raise
        except Exception as e:
            logger.error(f"[{req_id}] Waiting time engine failed: {e}", exc_info=True)
            engine_status["waiting_time"] = "failed"
            engine_timings["waiting_time"] = (time.perf_counter() - t0) * 1000.0
            from ..schemas.supervised import WaitingTimeResponse
            waiting = WaitingTimeResponse(
                waiting_time_minutes=42.0,
                predicted_1h=45.0,
                predicted_peak=55.0,
                trend="Stable",
                model_name="XGBoost Regressor (Fallback)",
                data_quality=DataQualityReport(
                    status="unavailable",
                    unavailable_signals=["waiting_time_prediction"],
                    warnings=["Waiting-time prediction engine failed; displaying fallback placeholder values."],
                    impact_explanation="Downstream unsupervised and overview metrics may rely on incomplete wait-time estimates.",
                ),
            )

        if is_current_inference_cancelled():
            raise InferenceCancelledError(f"[{req_id}] Overview cancelled before sub-engine fan-out.")

        # Build state with precomputed waiting_time_minutes to eliminate redundant model calls in flow & surge
        state_with_wt = state.model_copy(update={"waiting_time_minutes": waiting.waiting_time_minutes})

        # 2. Concurrently execute remaining independent prediction engines via bounded overview_engine_pool
        engine_results = inference_executor.run_overview_engines(
            {
                "forecast": lambda: deep_learning_service.forecast_arrivals(state),
                "crowding_risk": lambda: supervised_service.predict_crowding_risk(state),
                "flow_pattern": lambda: unsupervised_service.predict_flow_pattern(state_with_wt),
                "surge_detection": lambda: unsupervised_service.detect_surge(state_with_wt),
            }
        )

        if is_current_inference_cancelled() and all(
            res[4] == "cancelled" for res in engine_results.values()
        ):
            raise InferenceCancelledError(f"[{req_id}] Overview engines cancelled.")

        ok_fc, forecast, t_fc, err_fc, st_fc = engine_results["forecast"]
        ok_cr, crowding, t_cr, err_cr, st_cr = engine_results["crowding_risk"]
        ok_fl, flow, t_fl, err_fl, st_fl = engine_results["flow_pattern"]
        ok_sg, surge, t_sg, err_sg, st_sg = engine_results["surge_detection"]

        engine_timings["forecast"] = t_fc
        engine_timings["crowding_risk"] = t_cr
        engine_timings["flow_pattern"] = t_fl
        engine_timings["surge_detection"] = t_sg

        # Process results / handle engine-level unavailability, timeouts, and failures honestly
        if not ok_fc or forecast is None:
            if st_fc == "timeout":
                monitoring_service.record_inference_timeout("patient_volume_model", t_fc, str(err_fc))
            logger.error(f"[{req_id}] Forecast engine {st_fc}: {err_fc}")
            engine_status["forecast"] = "timeout" if st_fc == "timeout" else "failed"
            from ..schemas.deep_learning import ArrivalForecastResponse
            forecast = ArrivalForecastResponse(
                is_available=False,
                status="unavailable",
                error=f"Forecast engine {st_fc}: {err_fc}" if err_fc else "Forecast engine unavailable.",
                error_code="ENGINE_TIMEOUT" if st_fc == "timeout" else "ENGINE_FAILURE",
                horizon="24h",
                horizons={},
                forecast_cards=[],
                predicted_peak_time=None,
                predicted_peak_rate=None,
                trend="Unavailable",
                series=[],
                model_name="Statistical Direct Ridge Forecaster",
                forecast_source="UNAVAILABLE",
                fallback_used=False,
            )
        elif not getattr(forecast, "is_available", True):
            engine_status["forecast"] = "unavailable"
        elif getattr(forecast, "status", None) == "demo":
            engine_status["forecast"] = "demo"

        if not ok_cr or crowding is None:
            if st_cr == "timeout":
                monitoring_service.record_inference_timeout("crowding_model", t_cr, str(err_cr))
            logger.error(f"[{req_id}] Crowding engine {st_cr}: {err_cr}")
            engine_status["crowding_risk"] = "timeout" if st_cr == "timeout" else "failed"
            from ..schemas.supervised import CrowdingRiskResponse
            crowding = CrowdingRiskResponse(
                crowding_level="MODERATE",
                crowding_score=50,
                probabilities={"Moderate": 0.6, "Low": 0.4},
                model_name="XGBoost Classifier (Fallback)",
                data_quality=DataQualityReport(
                    status="unavailable",
                    unavailable_signals=["crowding_risk_prediction"],
                    warnings=["Crowding risk classification engine unavailable; risk score is fallback-derived."],
                    impact_explanation="Crowding severity probabilities could not be computed from live model weights.",
                ),
            )

        if not ok_fl or flow is None:
            if st_fl == "timeout":
                monitoring_service.record_inference_timeout("flow_pattern_model", t_fl, str(err_fl))
            logger.error(f"[{req_id}] Flow pattern engine {st_fl}: {err_fl}")
            engine_status["flow_pattern"] = "timeout" if st_fl == "timeout" else "failed"
            from ..schemas.unsupervised import FlowPatternResponse
            flow = FlowPatternResponse(
                pattern_name="Medium Demand",
                cluster_id=1,
                description="Standard operational baseline.",
                current_point={"x": 50.0, "y": 50.0},
                model_name="K-Means Clustering (Fallback)",
                centroid_distance=None,
                similarity_score=None,
                distance_margin=None,
                is_calibrated_probability=False,
                confidence=None,
                data_quality=DataQualityReport(
                    status="unavailable",
                    unavailable_signals=["flow_pattern_clustering"],
                    warnings=["Flow pattern clustering engine unavailable; centroid metrics are omitted."],
                    impact_explanation="Cluster assignment could not be computed in standardized PCA feature space.",
                ),
            )

        if not ok_sg or surge is None:
            if st_sg == "timeout":
                monitoring_service.record_inference_timeout("high_demand_model", t_sg, str(err_sg))
            logger.error(f"[{req_id}] Surge engine {st_sg}: {err_sg}")
            engine_status["surge_detection"] = "timeout" if st_sg == "timeout" else "failed"
            from ..schemas.unsupervised import SurgeDetectionResponse
            surge = SurgeDetectionResponse(
                is_surge=False,
                status="NORMAL OPERATIONAL LOAD",
                severity="Low",
                current_arrival_rate=float(state.arrival_rate),
                normal_arrival_rate="14–22",
                deviation_percent="0%",
                detected_at="6:00 PM",
                description="Arrival volume within expected operating limits.",
                model_name="Surge Anomaly Detector (Fallback)",
                data_quality=DataQualityReport(
                    status="unavailable",
                    unavailable_signals=["cluster_anomaly", "statistical_anomaly", "operational_threshold"],
                    warnings=["One or more required detection signals are unavailable."],
                    impact_explanation="Surge monitoring fell back safely because the surge detection engine did not complete.",
                ),
            )

        t_tot = (time.perf_counter() - t_start) * 1000.0
        status_str = "SUCCESS" if all(v == "success" for v in engine_status.values()) else "DEGRADED"

        logger.info(
            f"[Inference {req_id}] Forecast: {t_fc:.1f}ms | WaitingTime: {engine_timings['waiting_time']:.1f}ms | "
            f"Crowding: {t_cr:.1f}ms | FlowPattern: {t_fl:.1f}ms | Surge: {t_sg:.1f}ms | Total: {t_tot:.1f}ms | Status: {status_str}"
        )

        forecast_available = bool(getattr(forecast, "is_available", True)) and "3h" in (forecast.horizons or {})
        forecast_clause = (
            f"Patient demand is forecasted at {forecast.horizons['3h']} arrivals over the next 3 hours."
            if forecast_available
            else "Patient arrival forecast is currently unavailable (168 hourly hospital arrival observations required)."
        )
        flow_sim = getattr(flow, "similarity_score", None)
        flow_dist = getattr(flow, "centroid_distance", None)
        flow_detail = (
            f"Cluster #{flow.cluster_id}, centroid distance {flow_dist:.2f}, similarity {flow_sim:.2f}"
            if flow_dist is not None and flow_sim is not None
            else f"Cluster #{flow.cluster_id}"
        )
        summary_text = (
            f"{forecast_clause} "
            f"Expected waiting time is currently {waiting.waiting_time_minutes:.0f} minutes with a {crowding.crowding_level} "
            f"crowding risk (score: {crowding.crowding_score}/100). Current flow pattern reflects {flow.pattern_name} "
            f"({flow_detail}) with {surge.status.lower()}."
        )

        return DashboardOverviewResponse(
            forecast=forecast,
            waiting_time=waiting,
            crowding_risk=crowding,
            flow_pattern=flow,
            surge_detection=surge,
            ai_summary_text=summary_text,
            request_id=req_id,
            execution_time_ms=round(t_tot, 2),
            engine_status=engine_status,
            mode="DEMO" if str(state.forecast_mode or "").strip().lower() == "demo" else "REAL",
            generated_at=datetime.now(timezone.utc).isoformat(),
            observation_timestamp=getattr(forecast, "observation_timestamp", None) or state.observation_timestamp,
            forecast_target_timestamp=getattr(forecast, "forecast_target_timestamp", None),
            freshness_thresholds=get_prediction_freshness_config().to_dict(),
            model_versions={
                "forecast": str(getattr(forecast, "model_version", "1.0.0")),
                "waiting_time": str(getattr(waiting, "model_version", "1.0.0")),
                "crowding_risk": str(getattr(crowding, "model_version", "1.0.0")),
                "flow_pattern": str(getattr(flow, "model_version", "1.0.0")),
                "surge_detection": str(getattr(surge, "model_version", "1.0.0")),
            },
            validation_statuses={
                "forecast": getattr(forecast, "validation_status", None),
                "waiting_time": getattr(waiting, "validation_status", None),
                "crowding_risk": getattr(crowding, "validation_status", None),
                "flow_pattern": getattr(flow, "validation_status", None),
                "surge_detection": getattr(surge, "validation_status", None),
            },
            data_quality=self._consolidate_overview_data_quality(
                engine_status=engine_status,
                sub_responses=(forecast, waiting, crowding, flow, surge),
            ),
        )

    @staticmethod
    def _consolidate_overview_data_quality(
        engine_status: Dict[str, str],
        sub_responses: tuple,
    ) -> DataQualityReport:
        missing_fields: List[str] = []
        unavailable_signals: List[str] = []
        estimated_fields: List[str] = []
        warnings: List[str] = []
        impacts: List[str] = []
        history_status = None

        seen_warnings = set()
        seen_unavail = set()
        seen_missing = set()
        seen_est = set()
        seen_impacts = set()

        for resp in sub_responses:
            dq = getattr(resp, "data_quality", None)
            if dq is None:
                continue
            if getattr(dq, "history_status", None) is not None and history_status is None:
                history_status = dq.history_status
            for f in getattr(dq, "missing_fields", []) or []:
                if f not in seen_missing:
                    seen_missing.add(f)
                    missing_fields.append(f)
            for s in getattr(dq, "unavailable_signals", []) or []:
                if s not in seen_unavail:
                    seen_unavail.add(s)
                    unavailable_signals.append(s)
            for e in getattr(dq, "estimated_fields", []) or []:
                if e not in seen_est:
                    seen_est.add(e)
                    estimated_fields.append(e)
            for w in getattr(dq, "warnings", []) or []:
                if w and w not in seen_warnings:
                    seen_warnings.add(w)
                    warnings.append(w)
            imp = getattr(dq, "impact_explanation", None)
            if imp and imp not in seen_impacts:
                seen_impacts.add(imp)
                impacts.append(imp)

        statuses = list(engine_status.values())
        failed_or_unavail = [s for s in statuses if s in ("failed", "timeout", "unavailable")]
        all_down = len(statuses) > 0 and len(failed_or_unavail) == len(statuses)

        sub_statuses = [
            getattr(getattr(r, "data_quality", None), "status", "complete")
            for r in sub_responses
        ]
        if all_down:
            agg_status = "unavailable"
        elif failed_or_unavail or any(s != "complete" for s in sub_statuses):
            agg_status = "partial"
        else:
            agg_status = "complete"

        return DataQualityReport(
            status=agg_status,
            missing_fields=missing_fields,
            estimated_fields=estimated_fields,
            unavailable_signals=unavailable_signals,
            warnings=warnings,
            impact_explanation=" ".join(impacts) if impacts else None,
            history_status=history_status,
        )

    def answer_assistant_query(self, query_req: AssistantQueryRequest) -> AssistantQueryResponse:
        state_dict = query_req.hospital_state or {}
        state = HospitalState(**state_dict) if state_dict else HospitalState()

        overview = self.get_overview(state)
        q = query_req.question.lower()

        # Lazy import of orchestrator service to prevent circular dependency
        from .orchestrator_service import orchestrator_service
        try:
            orch = orchestrator_service.analyze_operations(state, overview=overview)
        except Exception:
            orch = None

        plevel = orch.pressure_level if orch else "MODERATE"
        pscore = orch.overall_pressure_score if orch else 50.0
        w_assess = orch.workload_assessment if orch else None
        doc_ratio = w_assess.doctor_load_ratio if w_assess else round(state.patients_waiting / max(1.0, state.available_doctors), 1)
        nurse_ratio = w_assess.nurse_load_ratio if w_assess else round((state.patients_waiting + state.occupancy_percent * 0.35) / max(1.0, state.available_nurses), 1)
        top_issue = orch.prioritized_issues[0] if orch and orch.prioritized_issues else None
        top_rec = orch.recommended_actions[0] if orch and orch.recommended_actions else None

        fc_available = bool(getattr(overview.forecast, "is_available", True)) and "3h" in (overview.forecast.horizons or {})
        fc_3h_display = str(overview.forecast.horizons["3h"]) if fc_available else "Unavailable"
        fc_peak_rate_display = (
            f"{overview.forecast.predicted_peak_rate} pts/hr"
            if fc_available and overview.forecast.predicted_peak_rate is not None
            else "Unavailable"
        )
        fc_peak_time_display = (
            overview.forecast.predicted_peak_time
            if fc_available and overview.forecast.predicted_peak_time
            else "Unavailable (insufficient 168h history)"
        )

        # 1. Biggest Issue / What Needs Attention
        if any(k in q for k in ["biggest issue", "needs attention", "attention right now", "biggest concern", "primary issue"]):
            if top_issue and top_rec:
                expl = top_rec.explanation_detail
                text = (
                    f"⚡ **ED Operations Command Center Assessment**:\n\n"
                    f"**CURRENT DATA**:\n"
                    f"• **Overall Pressure**: {plevel} ({pscore:.1f}/100 index)\n"
                    f"• **Top Priority Issue**: [{top_issue.severity}] {top_issue.category} - {top_issue.title}\n"
                    f"• **Current Telemetry**: Occupancy {state.occupancy_percent:.0f}%, {state.patients_waiting:.0f} waiting, {state.available_beds:.0f} beds available\n\n"
                    f"**FORECAST**:\n"
                    f"• **3h Arrival Projection**: {fc_3h_display} patients (Peak: {fc_peak_rate_display} at {fc_peak_time_display})\n"
                    f"• **Wait Time Projection**: {overview.waiting_time.waiting_time_minutes:.0f} minutes average\n\n"
                    f"**RECOMMENDED OPERATIONAL ACTION**:\n"
                    f"• **Action**: {top_rec.title}\n"
                    f"• **Recommended**: {top_rec.recommended_action}\n"
                    f"• **Urgency**: {top_rec.urgency}\n\n"
                    f"**SIMULATION**:\n"
                    f"• Test this intervention (e.g., adding 1 nurse or physician) in the **⚡ Scenario Simulator** page.\n\n"
                    f"**GENERAL GUIDANCE**:\n"
                    f"• {expl.staff_review_guidance if expl else 'Review staff shift allocations.'}"
                )
            else:
                text = f"Operational pressure is currently {plevel} ({pscore:.1f}/100 index). All operational metrics remain within standard baseline."

            insights = [
                AssistantInsightItem(label="Top Concern", value=top_issue.category if top_issue else "OPERATIONS", icon="AlertTriangle", tone="red" if plevel in ["HIGH", "CRITICAL"] else "amber"),
                AssistantInsightItem(label="Pressure Level", value=plevel, icon="Activity", tone="red" if plevel in ["HIGH", "CRITICAL"] else "teal"),
                AssistantInsightItem(label="Queue Waiting", value=f"{state.patients_waiting:.0f} pts", icon="Users", tone="blue"),
                AssistantInsightItem(label="Action Urgency", value=top_rec.urgency if top_rec else "ROUTINE", icon="Clock", tone="amber"),
            ]

        # 2. Why is Workload High / Under Pressure
        elif any(k in q for k in ["why is workload", "under pressure", "why is workload high", "workload high", "why pressure"]):
            text = (
                f"⚡ **Workload & Pressure Rationale**:\n\n"
                f"**CURRENT DATA**:\n"
                f"• **Pressure Level**: {plevel} ({pscore:.1f}/100 index)\n"
                f"• **Doctor Load Ratio**: {doc_ratio} waiting patients/MD\n"
                f"• **Nurse Load Ratio**: {nurse_ratio} active patients/RN\n"
                f"• **Bed Occupancy**: {state.occupancy_percent:.0f}% with {state.patients_waiting:.0f} patients waiting\n\n"
                f"**FORECAST**:\n"
                f"• **Arrival Velocity**: {state.arrival_rate:.0f} pts/hr (Projected 3h arrivals: {fc_3h_display})\n"
                f"• **Expected Wait Time**: {overview.waiting_time.waiting_time_minutes:.0f} minutes (trend: {overview.waiting_time.trend})\n\n"
                f"**SIMULATION**:\n"
                f"• Simulate adding staff or expanding bed capacity in the **⚡ Scenario Simulator** to evaluate workload reduction.\n\n"
                f"**GENERAL GUIDANCE**:\n"
                f"• Monitor provider shift overlaps and expedite inpatient transfer velocity to reduce bed occupancy."
            )
            insights = [
                AssistantInsightItem(label="Pressure Index", value=f"{pscore:.0f}/100", icon="Activity", tone="red" if pscore > 60 else "amber"),
                AssistantInsightItem(label="Doctor Ratio", value=f"{doc_ratio} pts/MD", icon="User", tone="blue"),
                AssistantInsightItem(label="Nurse Ratio", value=f"{nurse_ratio} pts/RN", icon="Users", tone="teal"),
                AssistantInsightItem(label="Occupancy", value=f"{state.occupancy_percent:.0f}%", icon="Percent", tone="amber"),
            ]

        # 3. What Should Staff Monitor Next / Upcoming 2 Hours
        elif any(k in q for k in ["monitor next", "next two hours", "monitor over", "should staff monitor"]):
            upcoming_level = w_assess.upcoming_3h_workload_level if w_assess else "MODERATE"
            text = (
                f"⚡ **Upcoming Workload & Monitoring Trajectory**:\n\n"
                f"**CURRENT DATA**:\n"
                f"• **Current Status**: {plevel} Pressure | Arrival Rate: {state.arrival_rate:.0f} pts/hr\n"
                f"• **Active Triage Queue**: {state.patients_waiting:.0f} patients\n\n"
                f"**FORECAST**:\n"
                f"• **Upcoming Workload Trajectory**: {upcoming_level} Risk\n"
                f"• **Projected Peak**: {fc_peak_rate_display} expected around {fc_peak_time_display}\n"
                f"• **3h Cumulative Demand**: {fc_3h_display} expected arrivals\n"
                f"• **Wait Time Trajectory**: {overview.waiting_time.waiting_time_minutes:.0f} min (projected 1h: {overview.waiting_time.predicted_1h:.0f} min)\n\n"
                f"**SIMULATION**:\n"
                f"• Test pre-staging shift overlaps in the **⚡ Scenario Simulator** ahead of the peak arrival window.\n\n"
                f"**GENERAL GUIDANCE**:\n"
                f"• Staff should pre-stock triage supply carts, clear fast-track treatment bays, and monitor incoming EMS ambulance notifications."
            )
            insights = [
                AssistantInsightItem(label="Upcoming Risk", value=upcoming_level, icon="TrendingUp", tone="red" if upcoming_level in ["HIGH", "CRITICAL"] else "amber"),
                AssistantInsightItem(label="Peak Rate", value=f"{overview.forecast.predicted_peak_rate}/hr" if fc_available and overview.forecast.predicted_peak_rate is not None else "Unavailable", icon="Clock", tone="blue"),
                AssistantInsightItem(label="Peak Window", value=fc_peak_time_display, icon="Clock", tone="teal"),
                AssistantInsightItem(label="3h Forecast", value=fc_3h_display, icon="Users", tone="amber"),
            ]

        # 4. Why Triage Capacity Flagged
        elif any(k in q for k in ["triage capacity", "triage flagged", "why is triage"]):
            triage_rec = next((r for r in (orch.recommended_actions if orch else []) if r.category == "TRIAGE CAPACITY"), top_rec)
            expl = triage_rec.explanation_detail if triage_rec else None
            text = (
                f"⚡ **Triage Capacity Rationale & Explanation**:\n\n"
                f"**CURRENT DATA**:\n"
                f"• **Triage Queue**: {state.patients_waiting:.0f} patients waiting\n"
                f"• **Current Arrival Velocity**: {state.arrival_rate:.0f} pts/hr\n\n"
                f"**FORECAST**:\n"
                f"• **Predicted Average Wait**: {overview.waiting_time.waiting_time_minutes:.0f} minutes (XGBoost Regressor)\n"
                f"• **Wait Time Trend**: {overview.waiting_time.trend}\n\n"
                f"**XAI EXPLANATION**:\n"
                f"• **Why Flagged**: {expl.detection_rationale if expl else 'Queue size exceeds single-triage intake throughput.'}\n"
                f"• **Strongest Influencer**: {expl.strongest_influencer if expl else 'Patients waiting count.'}\n\n"
                f"**RECOMMENDED OPERATIONAL ACTION**:\n"
                f"• **Action**: {triage_rec.title if triage_rec else 'Deploy Auxiliary Triage Screening'}\n"
                f"• **Details**: {triage_rec.recommended_action if triage_rec else 'Assign a second triage nurse to open fast-track intake.'}\n\n"
                f"**SIMULATION**:\n"
                f"• Simulate adding 1 triage nurse in the **⚡ Scenario Simulator** to evaluate queue reduction.\n\n"
                f"**GENERAL GUIDANCE**:\n"
                f"• {expl.staff_review_guidance if expl else 'Review triage nurse screening speed and fast-track availability.'}"
            )
            insights = [
                AssistantInsightItem(label="Triage Queue", value=f"{state.patients_waiting:.0f} pts", icon="Users", tone="red"),
                AssistantInsightItem(label="Predicted Wait", value=f"{overview.waiting_time.waiting_time_minutes:.0f} min", icon="Timer", tone="amber"),
                AssistantInsightItem(label="Wait Trend", value=overview.waiting_time.trend, icon="TrendingUp", tone="blue"),
                AssistantInsightItem(label="Rec Action", value="Auxiliary Triage", icon="Activity", tone="teal"),
            ]

        # 5. Simulate Adding a Nurse
        elif any(k in q for k in ["simulate adding", "add one nurse", "add a nurse", "simulate nurse"]):
            text = (
                f"🧪 **Scenario Simulation Guidance - Staffing Intervention**:\n\n"
                f"**CURRENT DATA**:\n"
                f"• **Active Nurses**: {state.available_nurses:.0f} RNs\n"
                f"• **Current Nurse Load Ratio**: {nurse_ratio} active patients/RN\n"
                f"• **Current Average Wait Time**: {overview.waiting_time.waiting_time_minutes:.0f} minutes\n\n"
                f"**SIMULATION (WHAT-IF ANALYSIS)**:\n"
                f"• **Intervention**: Adding +1 Nurse reduces the Nurse Load Ratio to ~{round((state.patients_waiting + state.occupancy_percent * 0.35) / max(1.0, state.available_nurses + 1), 1)} pts/RN.\n"
                f"• **Operational Impact**: Improves intake processing speed and reduces expected wait time by ~15-25%.\n"
                f"• **How to Execute**: Open the **⚡ Scenario Simulator** page or click **[Simulate]** on the Command Center triage recommendation card to compare **BASELINE** vs **SIMULATED INTERVENTION** side-by-side.\n\n"
                f"**GENERAL GUIDANCE**:\n"
                f"• All simulated metrics are clearly labeled as `SIMULATION / WHAT-IF` for decision support and do not alter live telemetry."
            )
            insights = [
                AssistantInsightItem(label="Current RNs", value=f"{state.available_nurses:.0f} active", icon="Users", tone="blue"),
                AssistantInsightItem(label="Nurse Load", value=f"{nurse_ratio} pts/RN", icon="Activity", tone="amber"),
                AssistantInsightItem(label="Simulated RNs", value=f"{state.available_nurses + 1:.0f} RNs", icon="Sparkles", tone="teal"),
                AssistantInsightItem(label="Sim Tool", value="Scenario Simulator", icon="Cpu", tone="teal"),
            ]

        # 6. Highest Pressure Resource / Area
        elif any(k in q for k in ["highest pressure", "most pressure", "which resource", "highest resource"]):
            highest_area = top_issue.category if top_issue else ("BED CAPACITY" if state.occupancy_percent > 80 else "TRIAGE QUEUE")
            text = (
                f"⚡ **Resource Pressure Breakdown**:\n\n"
                f"**CURRENT DATA**:\n"
                f"• **Highest Pressure Area**: **{highest_area}**\n"
                f"• **Bed Occupancy**: {state.occupancy_percent:.0f}% ({state.available_beds:.0f} beds available)\n"
                f"• **Waiting Queue**: {state.patients_waiting:.0f} patients waiting\n"
                f"• **Doctor Load**: {doc_ratio} pts/MD | **Nurse Load**: {nurse_ratio} pts/RN\n\n"
                f"**FORECAST**:\n"
                f"• **3h Demand**: {fc_3h_display} expected arrivals\n"
                f"• **Crowding Score**: {overview.crowding_risk.crowding_score}/100 ({overview.crowding_risk.crowding_level})\n\n"
                f"**RECOMMENDED ACTION**:\n"
                f"• **Mitigation**: {top_rec.title if top_rec else 'Reallocate staff to bottleneck area.'}\n\n"
                f"**SIMULATION**:\n"
                f"• Simulate reallocating resources in the **⚡ Scenario Simulator** page.\n\n"
                f"**GENERAL GUIDANCE**:\n"
                f"• Prioritize supervisor intervention on {highest_area} to relieve department throughput bottlenecks."
            )
            insights = [
                AssistantInsightItem(label="Highest Pressure", value=highest_area, icon="ShieldAlert", tone="red"),
                AssistantInsightItem(label="Bed Occupancy", value=f"{state.occupancy_percent:.0f}%", icon="Percent", tone="amber"),
                AssistantInsightItem(label="Waiting Queue", value=f"{state.patients_waiting:.0f} pts", icon="Users", tone="blue"),
                AssistantInsightItem(label="Crowding Risk", value=overview.crowding_risk.crowding_level, icon="AlertTriangle", tone="red" if overview.crowding_risk.crowding_level in ["HIGH", "CRITICAL"] else "amber"),
            ]

        # 7. Crowding Risk Factors / Causes
        elif any(k in q for k in ["crowding risk", "causes of crowding", "contributing to crowding", "why crowding"]):
            crowd_rec = next((r for r in (orch.recommended_actions if orch else []) if r.category == "BED CAPACITY"), top_rec)
            expl = crowd_rec.explanation_detail if crowd_rec else None
            text = (
                f"⚡ **Crowding Risk & Contributing Factors (XAI Analysis)**:\n\n"
                f"**CURRENT DATA**:\n"
                f"• **Crowding Level**: {overview.crowding_risk.crowding_level} (Score: {overview.crowding_risk.crowding_score}/100)\n"
                f"• **Bed Occupancy**: {state.occupancy_percent:.0f}%\n"
                f"• **Patients Waiting**: {state.patients_waiting:.0f} patients\n\n"
                f"**FORECAST**:\n"
                f"• **Upcoming 3h Influx**: {fc_3h_display} expected arrivals\n\n"
                f"**XAI TREE SHAP CONTRIBUTING FACTORS**:\n"
                f"• **Primary Rationale**: {expl.detection_rationale if expl else 'High bed occupancy correlated with rising arrival velocity.'}\n"
                f"• **Strongest Influencer**: {expl.strongest_influencer if expl else 'Bed Occupancy Percent.'}\n\n"
                f"**SIMULATION**:\n"
                f"• Test expanding bed availability or adding discharge lounge bays in the **⚡ Scenario Simulator**.\n\n"
                f"**GENERAL GUIDANCE**:\n"
                f"• {expl.staff_review_guidance if expl else 'Expedite inpatient bed turnover and discharge processing.'}"
            )
            insights = [
                AssistantInsightItem(label="Crowding Score", value=f"{overview.crowding_risk.crowding_score}/100", icon="AlertTriangle", tone="red"),
                AssistantInsightItem(label="Bed Occupancy", value=f"{state.occupancy_percent:.0f}%", icon="Activity", tone="amber"),
                AssistantInsightItem(label="Waiting Queue", value=str(int(state.patients_waiting)), icon="Users", tone="blue"),
                AssistantInsightItem(label="Available Beds", value=str(int(state.available_beds)), icon="Activity", tone="teal"),
            ]

        # 8. Standard Fallback Queries (busiest, wait times, surge, flow, general)
        elif "busiest" in q or "peak" in q or "when" in q:
            text = (
                f"Patient arrivals are expected to peak around {fc_peak_time_display} "
                f"with an arrival velocity of {fc_peak_rate_display}. "
                f"The next 3-hour projection indicates {fc_3h_display} cumulative arrivals, "
                f"bringing crowding risk to {overview.crowding_risk.crowding_level}."
            )
            insights = [
                AssistantInsightItem(label="Expected Arrivals", value=fc_3h_display, icon="Users", tone="blue"),
                AssistantInsightItem(label="Peak Time", value=fc_peak_time_display, icon="Clock", tone="teal"),
                AssistantInsightItem(label="Crowding Risk", value=overview.crowding_risk.crowding_level, icon="AlertTriangle", tone="red" if overview.crowding_risk.crowding_level in ["HIGH", "CRITICAL"] else "amber"),
                AssistantInsightItem(label="Expected Wait", value=f"{overview.waiting_time.waiting_time_minutes:.0f} min", icon="Timer", tone="amber"),
            ]
        elif "wait" in q or "time" in q:
            text = (
                f"Average waiting time is estimated at {overview.waiting_time.waiting_time_minutes:.0f} minutes by the XGBoost Regressor. "
                f"Wait time is {overview.waiting_time.trend.lower()} and projected to reach {overview.waiting_time.predicted_1h:.0f} minutes "
                f"over the next hour with bed occupancy at {state.occupancy_percent:.0f}%."
            )
            insights = [
                AssistantInsightItem(label="Expected Wait", value=f"{overview.waiting_time.waiting_time_minutes:.0f} min", icon="Timer", tone="amber"),
                AssistantInsightItem(label="Wait Trend", value=overview.waiting_time.trend, icon="TrendingUp", tone="red" if overview.waiting_time.trend == "Increasing" else "teal"),
                AssistantInsightItem(label="Projected 1h", value=f"{overview.waiting_time.predicted_1h:.0f} min", icon="Clock", tone="blue"),
                AssistantInsightItem(label="Beds Occupied", value=f"{state.occupancy_percent:.0f}%", icon="Activity", tone="teal"),
            ]
        elif "surge" in q or "spike" in q:
            text = (
                f"{'Abnormal patient surge detected!' if overview.surge_detection.is_surge else 'No anomalous surge detected.'} "
                f"Current arrival rate is {overview.surge_detection.current_arrival_rate:.0f} patients/hour versus the expected baseline "
                f"of {overview.surge_detection.normal_arrival_rate} ({overview.surge_detection.deviation_percent})."
            )
            insights = [
                AssistantInsightItem(label="Surge Status", value=overview.surge_detection.severity, icon="AlertTriangle", tone="red" if overview.surge_detection.is_surge else "green"),
                AssistantInsightItem(label="Arrival Rate", value=f"{overview.surge_detection.current_arrival_rate:.0f}/hr", icon="TrendingUp", tone="amber"),
                AssistantInsightItem(label="Deviation", value=overview.surge_detection.deviation_percent, icon="Activity", tone="blue"),
                AssistantInsightItem(label="Baseline", value=f"{overview.surge_detection.normal_arrival_rate}/hr", icon="Clock", tone="teal"),
            ]
        elif "flow" in q or "pattern" in q:
            cdist = getattr(overview.flow_pattern, "centroid_distance", None)
            sim = getattr(overview.flow_pattern, "similarity_score", None)
            dist_txt = f"{cdist:.2f} SD" if cdist is not None else "Unavailable"
            sim_txt = f"{sim:.2f} (non-probabilistic)" if sim is not None else "Unavailable"
            text = (
                f"The ER is assigned to K-Means Cluster #{overview.flow_pattern.cluster_id} "
                f"('{overview.flow_pattern.pattern_name}'; centroid distance: {dist_txt}, "
                f"similarity index: {sim_txt}). {overview.flow_pattern.description}"
            )
            insights = [
                AssistantInsightItem(label="Flow Pattern", value=overview.flow_pattern.pattern_name, icon="Activity", tone="blue"),
                AssistantInsightItem(label="Centroid Dist.", value=dist_txt, icon="Cpu", tone="teal"),
                AssistantInsightItem(label="Similarity Index", value=f"{sim:.2f}" if sim is not None else "--", icon="Activity", tone="blue"),
                AssistantInsightItem(label="Crowding Risk", value=overview.crowding_risk.crowding_level, icon="AlertTriangle", tone="red" if overview.crowding_risk.crowding_level in ["HIGH", "CRITICAL"] else "amber"),
            ]
        else:
            text = (
                f"⚡ **Operational ER Command Status**:\n\n"
                f"**CURRENT DATA**:\n"
                f"• Pressure Level: {plevel} ({pscore:.0f}/100 index)\n"
                f"• Bed Occupancy: {state.occupancy_percent:.0f}%\n"
                f"• Patients Waiting: {state.patients_waiting:.0f} patients\n\n"
                f"**FORECAST**:\n"
                f"• Predicted 3h Arrivals: {fc_3h_display}\n"
                f"• Average Wait Time: {overview.waiting_time.waiting_time_minutes:.0f} min\n"
                f"• Crowding Risk: {overview.crowding_risk.crowding_level}\n\n"
                f"**SIMULATION**:\n"
                f"• Run scenario simulations on the **⚡ Scenario Simulator** page.\n\n"
                f"**GENERAL GUIDANCE**:\n"
                f"• Monitor triage throughput and provider shift availability."
            )
            insights = [
                AssistantInsightItem(label="Wait Time", value=f"{overview.waiting_time.waiting_time_minutes:.0f} min", icon="Timer", tone="amber"),
                AssistantInsightItem(label="Crowding", value=overview.crowding_risk.crowding_level, icon="AlertTriangle", tone="red" if overview.crowding_risk.crowding_level in ["HIGH", "CRITICAL"] else "teal"),
                AssistantInsightItem(label="3h Forecast", value=fc_3h_display, icon="Users", tone="blue"),
                AssistantInsightItem(label="Pattern", value=overview.flow_pattern.pattern_name, icon="Activity", tone="teal"),
            ]

        return AssistantQueryResponse(text=text, insights=insights)


overview_service = OverviewService()
