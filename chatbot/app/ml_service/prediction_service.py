import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from app.core.config import settings
from app.core.error_handling import get_request_id
from app.ml_service.backend_client import (
    BackendAPIClient,
    backend_client as default_backend_client,
    build_hospital_state_payload,
    is_timestamp_stale,
)
from app.ml_service.mock_models import dev_mock_provider
from app.ml_service.model_adapters import BaseModelAdapter
from app.ml_service.model_registry import ModelRegistry, model_registry
from app.schemas.prediction_schema import (
    Intent,
    PredictionInputData,
    PredictionRequest,
    PredictionResponse,
    PredictionResult,
)

logger = logging.getLogger(__name__)


class PredictionService:
    """
    Service layer coordinating prediction queries between the Chatbot and the authoritative
    ML Backend (via BackendAPIClient HTTP calls), preserving REAL/DEMO isolation and
    error/staleness/unavailable semantics.
    """

    MODEL_UNAVAILABLE_MSG = "The prediction model is currently unavailable."

    def __init__(
        self,
        registry: Optional[ModelRegistry] = None,
        use_mock_mode: Optional[bool] = None,
        backend_client: Optional[BackendAPIClient] = None,
    ) -> None:
        self.registry = registry or model_registry
        self._use_mock_mode = use_mock_mode
        self.backend_client = backend_client or default_backend_client

    @property
    def is_mock_mode(self) -> bool:
        """Determines if development mock mode is active."""
        if self._use_mock_mode is not None:
            return self._use_mock_mode
        return settings.USE_MOCK_MODE or settings.USE_MOCK_MODELS

    def _create_unavailable_response(
        self,
        model_name: str,
        reason: Optional[str] = None,
        *,
        error_code: str = "SERVICE_UNAVAILABLE",
        request_id: Optional[str] = None,
    ) -> PredictionResponse:
        """Constructs a standardized unavailable PredictionResponse."""
        msg = reason or self.MODEL_UNAVAILABLE_MSG
        return PredictionResponse(
            is_available=False,
            prediction=None,
            model_name=model_name,
            error_message=msg,
            metadata={
                "source_type": "service_unavailable",
                "error_code": error_code,
                "backend_request_id": request_id,
            },
        )

    @staticmethod
    def _ensure_correlation_id(input_data: PredictionInputData, request_id: Optional[str] = None) -> str:
        req_id = (
            request_id
            or (input_data.features or {}).get("_request_id")
            or get_request_id()
            or f"cb-{uuid.uuid4().hex[:10]}"
        )
        if isinstance(input_data.features, dict):
            input_data.features["_request_id"] = req_id
        return req_id

    @staticmethod
    def _resolve_mode(input_data: PredictionInputData, parameters: Optional[Dict[str, Any]] = None) -> str:
        params = dict(parameters or {})
        feats = dict(input_data.features or {})
        raw = params.get("mode") or feats.get("mode") or feats.get("forecast_mode") or "real"
        return "DEMO" if str(raw).strip().lower() == "demo" else "REAL"

    def predict_patient_volume(self, input_data: PredictionInputData) -> PredictionResponse:
        if self.is_mock_mode:
            logger.info("Executing patient volume in DEVELOPMENT MOCK mode.")
            return dev_mock_provider.predict_patient_volume(input_data)

        unified = self.registry.get_unified_interface()
        model = self.registry.get_model("patient_volume_model") or self.registry.get_model("volume_model")

        if unified is not None:
            try:
                return unified.predict_patient_volume(input_data)
            except Exception as e:
                logger.error(f"Error executing unified predict_patient_volume: {e}", exc_info=True)
                return self._create_unavailable_response("unified_model", str(e))

        if model is not None and hasattr(model, "predict_patient_volume"):
            try:
                return model.predict_patient_volume(input_data)
            except Exception as e:
                logger.error(f"Error executing predict_patient_volume: {e}", exc_info=True)
                return self._create_unavailable_response("patient_volume_model", str(e))

        return self._create_unavailable_response("patient_volume_model")

    def predict_waiting_time(self, input_data: PredictionInputData) -> PredictionResponse:
        if self.is_mock_mode:
            logger.info("Executing waiting time in DEVELOPMENT MOCK mode.")
            return dev_mock_provider.predict_waiting_time(input_data)

        unified = self.registry.get_unified_interface()
        model = self.registry.get_model("waiting_time_model") or self.registry.get_model("wait_time_model")

        if unified is not None:
            try:
                return unified.predict_waiting_time(input_data)
            except Exception as e:
                logger.error(f"Error executing unified predict_waiting_time: {e}", exc_info=True)
                return self._create_unavailable_response("unified_model", str(e))

        if model is not None and hasattr(model, "predict_waiting_time"):
            try:
                return model.predict_waiting_time(input_data)
            except Exception as e:
                logger.error(f"Error executing predict_waiting_time: {e}", exc_info=True)
                return self._create_unavailable_response("waiting_time_model", str(e))

        return self._create_unavailable_response("waiting_time_model")

    def predict_crowding(self, input_data: PredictionInputData) -> PredictionResponse:
        if self.is_mock_mode:
            logger.info("Executing crowding in DEVELOPMENT MOCK mode.")
            return dev_mock_provider.predict_crowding(input_data)

        unified = self.registry.get_unified_interface()
        model = self.registry.get_model("crowding_model") or self.registry.get_model("ed_crowding_model")

        if unified is not None:
            try:
                return unified.predict_crowding(input_data)
            except Exception as e:
                logger.error(f"Error executing unified predict_crowding: {e}", exc_info=True)
                return self._create_unavailable_response("unified_model", str(e))

        if model is not None and hasattr(model, "predict_crowding"):
            try:
                return model.predict_crowding(input_data)
            except Exception as e:
                logger.error(f"Error executing predict_crowding: {e}", exc_info=True)
                return self._create_unavailable_response("crowding_model", str(e))

        return self._create_unavailable_response("crowding_model")

    def predict_high_demand_period(self, input_data: PredictionInputData) -> PredictionResponse:
        if self.is_mock_mode:
            logger.info("Executing high-demand in DEVELOPMENT MOCK mode.")
            return dev_mock_provider.predict_high_demand_period(input_data)

        unified = self.registry.get_unified_interface()
        model = self.registry.get_model("high_demand_model") or self.registry.get_model("surge_model")

        if unified is not None and hasattr(unified, "predict_high_demand_period"):
            try:
                return unified.predict_high_demand_period(input_data)
            except Exception as e:
                logger.error(f"Error executing unified predict_high_demand_period: {e}", exc_info=True)
                return self._create_unavailable_response("unified_model", str(e))

        if model is not None and hasattr(model, "predict_high_demand_period"):
            try:
                return model.predict_high_demand_period(input_data)
            except Exception as e:
                logger.error(f"Error executing predict_high_demand_period: {e}", exc_info=True)
                return self._create_unavailable_response("high_demand_model", str(e))

        return self._create_unavailable_response("high_demand_model")

    def predict_flow_pattern(self, input_data: PredictionInputData) -> PredictionResponse:
        if self.is_mock_mode:
            logger.info("Executing flow pattern in DEVELOPMENT MOCK mode.")
            return PredictionResponse(
                prediction={"cluster_id": 1, "pattern_name": "Medium Demand", "current_point": {"x": 50.0, "y": 50.0}},
                is_mock=True,
                model_name="mock_flow_pattern",
            )

        model = self.registry.get_model("flow_pattern_model")
        if model is not None and hasattr(model, "predict_flow_pattern"):
            try:
                return model.predict_flow_pattern(input_data)
            except Exception as e:
                logger.error(f"Error executing predict_flow_pattern: {e}", exc_info=True)
                return self._create_unavailable_response("flow_pattern_model", str(e))

        return self._create_unavailable_response("flow_pattern_model")

    def _predict_orchestrator_via_backend(
        self,
        input_data: PredictionInputData,
        mode: str,
        correlation_id: str,
    ) -> PredictionResponse:
        state_payload = build_hospital_state_payload(
            input_data.features,
            day_of_week=input_data.day_of_week,
            historical_patient_count=input_data.historical_patient_count,
            triage_level=input_data.triage_level,
            mode=mode.lower(),
        )
        res = self.backend_client.analyze_operations(state_payload, correlation_id=correlation_id)
        if not res.ok or not res.data:
            return self._create_unavailable_response(
                "orchestrator_service",
                res.error_message or "ED Operations Orchestrator backend is unavailable.",
                error_code=res.error_code or "BACKEND_UNAVAILABLE",
                request_id=res.request_id,
            )

        gen_ts = res.data.get("generated_at") or datetime.now(timezone.utc).isoformat()
        stale = is_timestamp_stale(res.data.get("generated_at"))
        return PredictionResponse(
            prediction=res.data,
            confidence=None,
            model_name="EDCommandOrchestratorService",
            model_version="1.0.0",
            is_available=True,
            metadata={
                "source_type": "stale_prediction" if stale else "backend_prediction",
                "backend_request_id": res.request_id,
                "generated_at": gen_ts,
                "is_stale": stale,
                "mode": mode,
            },
        )

    def _predict_general_status(
        self,
        input_data: PredictionInputData,
        mode: str,
        correlation_id: str,
    ) -> PredictionResponse:
        # Check if any custom non-proxy test double is registered (unit tests); otherwise prefer single /api/dashboard/overview HTTP call
        custom_registered = any(
            (m := self.registry.get_model(name)) is not None and not isinstance(m, BaseModelAdapter)
            for name in ("patient_volume_model", "waiting_time_model", "crowding_model", "flow_pattern_model", "high_demand_model")
        )

        if not custom_registered and self.registry.get_unified_interface() is None:
            registered_any = len(self.registry.list_models()) > 0
            if not registered_any:
                return self._create_unavailable_response("general_status_engine")

            state_payload = build_hospital_state_payload(
                input_data.features,
                day_of_week=input_data.day_of_week,
                historical_patient_count=input_data.historical_patient_count,
                triage_level=input_data.triage_level,
                mode=mode.lower(),
            )
            res = self.backend_client.get_dashboard_overview(state_payload, correlation_id=correlation_id)
            if not res.ok or not res.data:
                return self._create_unavailable_response(
                    "general_status_engine",
                    res.error_message or "Backend dashboard overview service is unavailable.",
                    error_code=res.error_code or "BACKEND_UNAVAILABLE",
                    request_id=res.request_id,
                )

            ov = res.data
            summary_payload: Dict[str, Any] = {}
            fc = ov.get("forecast")
            if isinstance(fc, dict) and fc.get("is_available") is not False:
                horizons = fc.get("horizons") or {}
                summary_payload["volume"] = {
                    **fc,
                    "predicted_volume": fc.get("predicted_volume", horizons.get("3h", horizons.get("1h"))),
                }
            elif isinstance(fc, dict):
                summary_payload["volume_unavailable"] = {
                    "error": fc.get("error"),
                    "error_code": fc.get("error_code"),
                }

            if isinstance(ov.get("waiting_time"), dict):
                wt = ov["waiting_time"]
                summary_payload["waiting_time"] = {
                    **wt,
                    "estimated_wait_minutes": wt.get("waiting_time_minutes", wt.get("estimated_wait_minutes")),
                }
            if isinstance(ov.get("crowding_risk"), dict):
                summary_payload["crowding"] = ov["crowding_risk"]
            if isinstance(ov.get("flow_pattern"), dict):
                summary_payload["flow_pattern"] = ov["flow_pattern"]
            if isinstance(ov.get("surge_detection"), dict):
                summary_payload["surge_detection"] = {
                    **ov["surge_detection"],
                    "is_high_demand_expected": ov["surge_detection"].get("is_surge"),
                }

            gen_ts = ov.get("generated_at") or datetime.now(timezone.utc).isoformat()
            stale = is_timestamp_stale(ov.get("generated_at"))
            return PredictionResponse(
                prediction=summary_payload,
                confidence=None,
                model_name="general_status_aggregator",
                model_version="1.0.0",
                is_available=True,
                metadata={
                    "source_type": "stale_prediction" if stale else "backend_prediction",
                    "backend_request_id": res.request_id,
                    "generated_at": gen_ts,
                    "is_stale": stale,
                    "mode": mode,
                },
            )

        vol_res = self.predict_patient_volume(input_data)
        wait_res = self.predict_waiting_time(input_data)
        crowd_res = self.predict_crowding(input_data)
        flow_res = self.predict_flow_pattern(input_data)
        surge_res = self.predict_high_demand_period(input_data)

        if any([vol_res.is_available, wait_res.is_available, crowd_res.is_available, flow_res.is_available, surge_res.is_available]):
            summary_payload = {}
            if vol_res.is_available and vol_res.prediction:
                summary_payload["volume"] = vol_res.prediction
            if wait_res.is_available and wait_res.prediction:
                summary_payload["waiting_time"] = wait_res.prediction
            if crowd_res.is_available and crowd_res.prediction:
                summary_payload["crowding"] = crowd_res.prediction
            if flow_res.is_available and flow_res.prediction:
                summary_payload["flow_pattern"] = flow_res.prediction
            if surge_res.is_available and surge_res.prediction:
                summary_payload["surge_detection"] = surge_res.prediction

            return PredictionResponse(
                prediction=summary_payload,
                confidence=None,
                model_name="general_status_aggregator",
                model_version="1.0.0",
                is_available=True,
                metadata={
                    "source_type": "backend_prediction",
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                    "is_stale": False,
                    "mode": mode,
                },
            )
        return self._create_unavailable_response("general_status_engine")

    def get_prediction(self, request: PredictionRequest) -> PredictionResult:
        """
        Dispatches incoming Chatbot prediction requests based on detected Intent.
        Delegates model inference cleanly to the authoritative backend.
        """
        intent = request.intent
        input_data = request.input_data or PredictionInputData(
            features=dict(request.parameters),
            triage_level=request.parameters.get("triage_level"),
            time_window=request.parameters.get("time_window"),
            historical_patient_count=request.parameters.get("historical_patient_count"),
        )
        req_id = self._ensure_correlation_id(input_data, (request.parameters or {}).get("_request_id"))
        mode = self._resolve_mode(input_data, request.parameters)

        response: PredictionResponse

        if intent == Intent.PATIENT_VOLUME:
            response = self.predict_patient_volume(input_data)
        elif intent == Intent.WAITING_TIME:
            response = self.predict_waiting_time(input_data)
        elif intent == Intent.CROWDING:
            response = self.predict_crowding(input_data)
        elif intent == Intent.HIGH_DEMAND_PERIOD:
            response = self.predict_high_demand_period(input_data)
        elif intent == Intent.FLOW_PATTERN:
            response = self.predict_flow_pattern(input_data)
        elif intent in (Intent.OPERATIONAL_COMMAND, Intent.SIMULATION_INQUIRY):
            if self.is_mock_mode:
                response = PredictionResponse(
                    prediction={"pressure_level": "MODERATE", "overall_pressure_score": 50.0},
                    is_mock=True,
                    model_name="mock_orchestrator",
                    metadata={"is_mock": True, "mode": "DEMO"},
                )
            else:
                response = self._predict_orchestrator_via_backend(input_data, mode, req_id)
        elif intent == Intent.GENERAL_STATUS:
            if self.is_mock_mode:
                response = PredictionResponse(
                    prediction=None,
                    is_mock=True,
                    model_name="mock_general_status_engine",
                    model_version="0.0.0-mock",
                    metadata={"is_mock": True, "notice": "DEVELOPMENT TEST RESULT ONLY"},
                )
            else:
                response = self._predict_general_status(input_data, mode, req_id)
        else:
            return PredictionResult(
                intent=intent,
                is_available=False,
                payload=None,
                error_message="No ML prediction required for this intent.",
                metadata={"source_type": "conversational"},
            )

        # Handle Mock Mode results
        if response.is_mock:
            mock_payload = {
                "is_mock": True,
                "model_name": response.model_name,
                "prediction": response.prediction,
                "notice": "DEVELOPMENT TEST RESULT ONLY - NOT A REAL PREDICTION",
                "source_type": "mock_prediction",
                "mode": "DEMO",
            }
            if response.metadata:
                mock_payload.update(response.metadata)

            return PredictionResult(
                intent=intent,
                is_available=True,
                is_mock=True,
                payload=mock_payload,
                model_name=response.model_name,
                raw_response=response,
                metadata=mock_payload,
            )

        resp_meta = dict(response.metadata or {})
        resp_meta.setdefault("backend_request_id", req_id)
        resp_meta.setdefault("mode", mode)

        if not response.is_available or response.prediction is None:
            resp_meta["source_type"] = "service_unavailable"
            resp_meta["service_unavailable"] = True
            return PredictionResult(
                intent=intent,
                is_available=False,
                is_mock=False,
                payload=None,
                model_name=response.model_name,
                error_message=response.error_message or self.MODEL_UNAVAILABLE_MSG,
                raw_response=response,
                metadata=resp_meta,
            )

        is_stale = bool(
            resp_meta.get("is_stale")
            or is_timestamp_stale(resp_meta.get("generated_at"))
        )
        source_type = "stale_prediction" if is_stale else "backend_prediction"
        resp_meta["is_stale"] = is_stale
        resp_meta["source_type"] = source_type

        payload = (
            dict(response.prediction)
            if isinstance(response.prediction, dict)
            else {"predicted_value": response.prediction}
        )
        payload["source_type"] = source_type
        payload["is_stale"] = is_stale
        payload["mode"] = mode
        payload["backend_request_id"] = resp_meta.get("backend_request_id")
        if resp_meta.get("generated_at"):
            payload["generated_at"] = resp_meta["generated_at"]

        return PredictionResult(
            intent=intent,
            is_available=True,
            is_mock=False,
            payload=payload,
            model_name=response.model_name,
            raw_response=response,
            metadata=resp_meta,
        )


# Global singleton instance
prediction_service = PredictionService()
