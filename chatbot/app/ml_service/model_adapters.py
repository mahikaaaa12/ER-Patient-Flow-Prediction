"""
Chatbot ML Proxy Adapters
=========================
Delegates ML inference requests from the Chatbot service to the authoritative
ERFlow Main Backend API via BackendAPIClient.

Zero local model artifact loading (no .pkl/.joblib/.keras files, no duplicate
XGBoost/LSTM/K-Means/SHAP math, no local surge thresholds, and no synthetic
historical sine-wave fabrication).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timezone
import logging
from typing import Any, Callable, Dict, Optional

from app.core.config import settings
from app.ml_service.backend_client import (
    BackendAPIClient,
    BackendCallResult,
    backend_client as default_backend_client,
    build_hospital_state_payload,
    is_timestamp_stale,
)
from app.ml_service.ml_interface import (
    CrowdingPredictor,
    HighDemandPredictor,
    PatientVolumePredictor,
    WaitingTimePredictor,
)
from app.ml_service.model_registry import model_registry
from app.ml_service.monitoring_service import monitoring_service
from app.schemas.prediction_schema import PredictionInputData, PredictionResponse

logger = logging.getLogger("chatbot.model_adapters")


class BaseModelAdapter(ABC):
    """
    Base adapter supporting either remote BackendAPIClient proxy delegation
    or an explicitly injected in-memory callable/estimator for isolated unit tests.
    """

    backend_endpoint: str = ""
    default_mode: str = "real"

    def __init__(
        self,
        model_artifact: Any = None,
        model_name: str = "unnamed_model",
        model_version: str = "1.0.0",
        preprocessor: Any = None,
        postprocessor: Optional[Callable[[Any, PredictionInputData], PredictionResponse]] = None,
        backend_client: Optional[BackendAPIClient] = None,
    ) -> None:
        self.model_artifact = model_artifact
        self.model_name = model_name
        self.model_version = model_version
        self.preprocessor = preprocessor
        self.postprocessor = postprocessor
        self.backend_client = backend_client
        self.artifact_path = (
            f"{backend_client.base_url}{self.backend_endpoint}"
            if backend_client is not None and self.backend_endpoint
            else "N/A"
        )
        self.model_type = f"Backend API Proxy ({self.backend_endpoint})" if backend_client is not None else "In-Memory Stub"
        self.load_error: Optional[str] = None

    def is_loaded(self) -> bool:
        """True if backed by a configured BackendAPIClient or an explicit test estimator."""
        return self.backend_client is not None or self.model_artifact is not None

    @staticmethod
    def _resolve_mode(input_data: PredictionInputData) -> str:
        features = dict(input_data.features or {})
        raw_mode = features.get("mode") or features.get("forecast_mode") or getattr(input_data, "mode", None)
        if raw_mode and str(raw_mode).strip().lower() == "demo":
            return "demo"
        return "real"

    def map_inputs(self, input_data: PredictionInputData) -> Any:
        return dict(input_data.features or {})

    def _call_backend(self, payload: Dict[str, Any], input_data: PredictionInputData) -> BackendCallResult:
        raise NotImplementedError("Subclasses must implement _call_backend when using backend_client.")

    def raw_predict(self, model_input: Any) -> Any:
        if self.model_artifact is not None:
            if hasattr(self.model_artifact, "predict"):
                return self.model_artifact.predict(model_input)
            if callable(self.model_artifact):
                return self.model_artifact(model_input)
            return self.model_artifact
        raise RuntimeError(f"Adapter '{self.model_name}' has neither a backend client nor an explicit model artifact.")

    @abstractmethod
    def map_outputs(self, raw_output: Any, input_data: PredictionInputData) -> PredictionResponse:
        pass

    def _build_unavailable_from_backend(self, result: BackendCallResult) -> PredictionResponse:
        is_perm = bool(result.is_permission_error or result.status_code == 403)
        is_auth = bool(result.is_auth_error or result.status_code == 401)
        source_type = "permission_denied" if is_perm else ("unauthorized" if is_auth else "service_unavailable")
        return PredictionResponse(
            is_available=False,
            prediction=None,
            confidence=None,
            model_name=self.model_name,
            model_version=self.model_version,
            error_message=result.error_message or "Backend prediction service unavailable.",
            metadata={
                "source_type": source_type,
                "error_code": result.error_code or "BACKEND_UNAVAILABLE",
                "backend_request_id": result.request_id,
                "status_code": result.status_code,
                "validation_failed": result.validation_failed,
                "is_auth_error": is_auth,
                "is_permission_error": is_perm,
                "is_timeout": result.is_timeout,
                "is_unavailable": not (is_perm or is_auth or result.validation_failed),
            },
        )

    def predict(self, input_data: PredictionInputData) -> PredictionResponse:
        loaded_flag = self.is_loaded() if callable(self.is_loaded) else bool(self.is_loaded)
        if not loaded_flag:
            return PredictionResponse(
                is_available=False,
                prediction=None,
                model_name=self.model_name,
                model_version=self.model_version,
                error_message=f"Model '{self.model_name}' is not loaded or configured.",
                metadata={"source_type": "service_unavailable", "error_code": "MODEL_NOT_CONFIGURED"},
            )

        t0 = monitoring_service.record_inference_start(self.model_name)
        try:
            mapped_in = self.map_inputs(input_data)

            # Use explicit in-memory estimator ONLY when explicitly injected (e.g. unit test doubles)
            if self.model_artifact is not None:
                raw_out = self.raw_predict(mapped_in)
            elif self.backend_client is not None:
                backend_res = self._call_backend(mapped_in, input_data)
                if not backend_res.ok:
                    monitoring_service.record_inference_error(
                        self.model_name,
                        backend_res.error_message or "Backend API error",
                    )
                    return self._build_unavailable_from_backend(backend_res)
                raw_out = {
                    **(backend_res.data or {}),
                    "_backend_request_id": backend_res.request_id,
                    "_latency_ms": backend_res.latency_ms,
                }
            else:
                raw_out = self.raw_predict(mapped_in)

            if callable(self.postprocessor):
                resp = self.postprocessor(raw_out, input_data)
            else:
                resp = self.map_outputs(raw_out, input_data)

            if resp.is_available:
                monitoring_service.record_inference_success(
                    self.model_name,
                    t0,
                    resp.prediction,
                    input_data.features,
                )
            else:
                monitoring_service.record_inference_error(
                    self.model_name,
                    resp.error_message or "Model marked unavailable by backend",
                )
            return resp
        except Exception as e:
            logger.error(f"Proxy adapter execution failed for '{self.model_name}': {e}", exc_info=True)
            monitoring_service.record_inference_error(self.model_name, str(e))
            return PredictionResponse(
                is_available=False,
                prediction=None,
                model_name=self.model_name,
                model_version=self.model_version,
                error_message="Prediction service execution failed.",
                metadata={"source_type": "service_unavailable", "error_code": "PROXY_EXECUTION_ERROR"},
            )


class WaitingTimeModelAdapter(BaseModelAdapter, WaitingTimePredictor):
    """HTTP proxy adapter delegating waiting-time inference to /api/predict/waiting-time."""

    backend_endpoint = "/api/predict/waiting-time"

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("model_name", "waiting_time_model")
        super().__init__(**kwargs)

    def predict_waiting_time(self, input_data: PredictionInputData) -> PredictionResponse:
        return self.predict(input_data)

    def map_inputs(self, input_data: PredictionInputData) -> Any:
        if callable(self.preprocessor):
            return self.preprocessor(input_data)
        return build_hospital_state_payload(
            input_data.features,
            day_of_week=input_data.day_of_week,
            historical_patient_count=input_data.historical_patient_count,
            triage_level=input_data.triage_level,
            mode=self._resolve_mode(input_data),
        )

    def _call_backend(self, payload: Dict[str, Any], input_data: PredictionInputData) -> BackendCallResult:
        corr_id = (input_data.features or {}).get("_request_id")
        return self.backend_client.predict_waiting_time(payload, correlation_id=corr_id)

    def map_outputs(self, raw_output: Any, input_data: PredictionInputData) -> PredictionResponse:
        triage = input_data.triage_level or "Standard"
        if isinstance(raw_output, dict):
            req_id = raw_output.get("_backend_request_id")
            val = raw_output.get("waiting_time_minutes", raw_output.get("estimated_wait_minutes"))
            if val is None:
                return PredictionResponse(
                    is_available=False,
                    prediction=None,
                    model_name=self.model_name,
                    error_message="Backend response missing waiting_time_minutes.",
                    metadata={"source_type": "service_unavailable", "backend_request_id": req_id},
                )
            wait_min = float(val)
            pred_payload = {
                **{k: v for k, v in raw_output.items() if not str(k).startswith("_")},
                "estimated_wait_minutes": wait_min,
                "waiting_time_minutes": wait_min,
                "triage_level": triage,
            }
            gen_ts = raw_output.get("generated_at") or datetime.now(timezone.utc).isoformat()
            stale = is_timestamp_stale(raw_output.get("generated_at"))
            return PredictionResponse(
                is_available=True,
                prediction=pred_payload,
                confidence=None,
                model_name=raw_output.get("model_name") or self.model_name,
                model_version=self.model_version,
                metadata={
                    "source_type": "stale_prediction" if stale else "backend_prediction",
                    "backend_request_id": req_id,
                    "generated_at": gen_ts,
                    "is_stale": stale,
                    "mode": self._resolve_mode(input_data).upper(),
                    "explanation": raw_output.get("explanation"),
                },
            )

        wait_val = raw_output[0] if isinstance(raw_output, (list, tuple)) else raw_output
        return PredictionResponse(
            is_available=True,
            prediction={
                "estimated_wait_minutes": float(wait_val),
                "waiting_time_minutes": float(wait_val),
                "triage_level": triage,
            },
            confidence=None,
            model_name=self.model_name,
            model_version=self.model_version,
        )


class CrowdingModelAdapter(BaseModelAdapter, CrowdingPredictor):
    """HTTP proxy adapter delegating crowding risk classification to /api/predict/crowding-risk."""

    backend_endpoint = "/api/predict/crowding-risk"

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("model_name", "crowding_model")
        super().__init__(**kwargs)

    def predict_crowding(self, input_data: PredictionInputData) -> PredictionResponse:
        return self.predict(input_data)

    def map_inputs(self, input_data: PredictionInputData) -> Any:
        if callable(self.preprocessor):
            return self.preprocessor(input_data)
        return build_hospital_state_payload(
            input_data.features,
            day_of_week=input_data.day_of_week,
            historical_patient_count=input_data.historical_patient_count,
            triage_level=input_data.triage_level,
            mode=self._resolve_mode(input_data),
        )

    def _call_backend(self, payload: Dict[str, Any], input_data: PredictionInputData) -> BackendCallResult:
        corr_id = (input_data.features or {}).get("_request_id")
        return self.backend_client.predict_crowding_risk(payload, correlation_id=corr_id)

    def map_outputs(self, raw_output: Any, input_data: PredictionInputData) -> PredictionResponse:
        if isinstance(raw_output, dict):
            req_id = raw_output.get("_backend_request_id")
            level = raw_output.get("crowding_level")
            probs = raw_output.get("probabilities") or {}
            conf = None
            is_prob = False
            if isinstance(probs, dict) and level:
                for k, v in probs.items():
                    if str(k).strip().upper() == str(level).strip().upper():
                        conf = round(float(v), 4)
                        is_prob = True
                        break
            pred_payload = {k: v for k, v in raw_output.items() if not str(k).startswith("_")}
            if conf is not None:
                pred_payload.setdefault("class_probability", conf)
            gen_ts = raw_output.get("generated_at") or datetime.now(timezone.utc).isoformat()
            stale = is_timestamp_stale(raw_output.get("generated_at"))
            return PredictionResponse(
                is_available=True,
                prediction=pred_payload,
                confidence=conf,
                model_name=raw_output.get("model_name") or self.model_name,
                model_version=self.model_version,
                metadata={
                    "source_type": "stale_prediction" if stale else "backend_prediction",
                    "backend_request_id": req_id,
                    "generated_at": gen_ts,
                    "is_stale": stale,
                    "is_probability": is_prob,
                    "mode": self._resolve_mode(input_data).upper(),
                    "explanation": raw_output.get("explanation"),
                },
            )

        return PredictionResponse(
            is_available=True,
            prediction={"crowding_level": str(raw_output)},
            confidence=None,
            model_name=self.model_name,
            model_version=self.model_version,
        )


class HighDemandModelAdapter(BaseModelAdapter, HighDemandPredictor):
    """HTTP proxy adapter delegating surge detection to the authoritative /api/surge/detect endpoint."""

    backend_endpoint = "/api/surge/detect"

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("model_name", "high_demand_model")
        super().__init__(**kwargs)

    def predict_high_demand_period(self, input_data: PredictionInputData) -> PredictionResponse:
        return self.predict(input_data)

    def map_inputs(self, input_data: PredictionInputData) -> Any:
        if callable(self.preprocessor):
            return self.preprocessor(input_data)
        return build_hospital_state_payload(
            input_data.features,
            day_of_week=input_data.day_of_week,
            historical_patient_count=input_data.historical_patient_count,
            triage_level=input_data.triage_level,
            mode=self._resolve_mode(input_data),
        )

    def _call_backend(self, payload: Dict[str, Any], input_data: PredictionInputData) -> BackendCallResult:
        corr_id = (input_data.features or {}).get("_request_id")
        return self.backend_client.detect_surge(payload, correlation_id=corr_id)

    def map_outputs(self, raw_output: Any, input_data: PredictionInputData) -> PredictionResponse:
        if isinstance(raw_output, dict):
            req_id = raw_output.get("_backend_request_id")
            is_surge = bool(raw_output.get("is_surge", raw_output.get("is_high_demand_expected", False)))
            clean_dict = {
                **{k: v for k, v in raw_output.items() if not str(k).startswith("_")},
                "is_surge": is_surge,
                "is_high_demand_expected": is_surge,
            }
            gen_ts = raw_output.get("generated_at") or datetime.now(timezone.utc).isoformat()
            stale = is_timestamp_stale(raw_output.get("generated_at"))
            return PredictionResponse(
                is_available=True,
                prediction=clean_dict,
                confidence=None,
                model_name=raw_output.get("model_name") or self.model_name,
                model_version=self.model_version,
                metadata={
                    "source_type": "stale_prediction" if stale else "backend_prediction",
                    "backend_request_id": req_id,
                    "generated_at": gen_ts,
                    "is_stale": stale,
                    "mode": self._resolve_mode(input_data).upper(),
                },
            )

        is_surge = bool(raw_output)
        return PredictionResponse(
            is_available=True,
            prediction={
                "is_surge": is_surge,
                "is_high_demand_expected": is_surge,
                "risk_level": "High" if is_surge else "Normal",
            },
            confidence=None,
            model_name=self.model_name,
            model_version=self.model_version,
        )


class FlowPatternModelAdapter(BaseModelAdapter):
    """HTTP proxy adapter delegating K-Means flow pattern discovery to /api/patterns/flow."""

    backend_endpoint = "/api/patterns/flow"

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("model_name", "flow_pattern_model")
        super().__init__(**kwargs)

    def predict_flow_pattern(self, input_data: PredictionInputData) -> PredictionResponse:
        return self.predict(input_data)

    def map_inputs(self, input_data: PredictionInputData) -> Any:
        if callable(self.preprocessor):
            return self.preprocessor(input_data)
        return build_hospital_state_payload(
            input_data.features,
            day_of_week=input_data.day_of_week,
            historical_patient_count=input_data.historical_patient_count,
            triage_level=input_data.triage_level,
            mode=self._resolve_mode(input_data),
        )

    def _call_backend(self, payload: Dict[str, Any], input_data: PredictionInputData) -> BackendCallResult:
        corr_id = (input_data.features or {}).get("_request_id")
        return self.backend_client.predict_flow_pattern(payload, correlation_id=corr_id)

    def map_outputs(self, raw_output: Any, input_data: PredictionInputData) -> PredictionResponse:
        if isinstance(raw_output, dict):
            req_id = raw_output.get("_backend_request_id")
            clean_dict = {
                **{k: v for k, v in raw_output.items() if not str(k).startswith("_")},
                "is_calibrated_probability": False,
                "confidence": None,
            }
            gen_ts = raw_output.get("generated_at") or datetime.now(timezone.utc).isoformat()
            stale = is_timestamp_stale(raw_output.get("generated_at"))
            return PredictionResponse(
                is_available=True,
                prediction=clean_dict,
                confidence=None,
                model_name=raw_output.get("model_name") or self.model_name,
                model_version=self.model_version,
                metadata={
                    "source_type": "stale_prediction" if stale else "backend_prediction",
                    "backend_request_id": req_id,
                    "generated_at": gen_ts,
                    "is_stale": stale,
                    "is_calibrated_probability": False,
                    "mode": self._resolve_mode(input_data).upper(),
                },
            )

        return PredictionResponse(
            is_available=True,
            prediction={"pattern_name": str(raw_output), "confidence": None, "is_calibrated_probability": False},
            confidence=None,
            model_name=self.model_name,
            model_version=self.model_version,
        )


class PatientVolumeModelAdapter(BaseModelAdapter, PatientVolumePredictor):
    """HTTP proxy adapter delegating arrival forecasting to /api/forecast/arrivals."""

    backend_endpoint = "/api/forecast/arrivals"

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("model_name", "patient_volume_model")
        kwargs.setdefault("model_version", "2.0.0")
        super().__init__(**kwargs)

    def predict_patient_volume(self, input_data: PredictionInputData) -> PredictionResponse:
        return self.predict(input_data)

    def map_inputs(self, input_data: PredictionInputData) -> Any:
        if callable(self.preprocessor):
            return self.preprocessor(input_data)
        return build_hospital_state_payload(
            input_data.features,
            day_of_week=input_data.day_of_week,
            historical_patient_count=input_data.historical_patient_count,
            triage_level=input_data.triage_level,
            mode=self._resolve_mode(input_data),
        )

    @staticmethod
    def _resolve_horizon(input_data: PredictionInputData) -> str:
        tw = str(input_data.time_window or "").strip().lower()
        if tw in ("7d", "week", "next_7_days", "next 7 days"):
            return "7d"
        if tw in ("30d", "month", "next_30_days", "next 30 days"):
            return "30d"
        return "24h"

    @staticmethod
    def _resolve_sub_horizon_key(input_data: PredictionInputData) -> str:
        tw = str(input_data.time_window or "").strip().lower().replace(" ", "_")
        if "1h" in tw or "1_hour" in tw or "one_hour" in tw:
            return "1h"
        if "6h" in tw or "6_hour" in tw or "six_hour" in tw:
            return "6h"
        if "24h" in tw or "24_hour" in tw or "today" in tw or "tomorrow" in tw or "day" in tw:
            return "24h"
        return "3h"

    def _call_backend(self, payload: Dict[str, Any], input_data: PredictionInputData) -> BackendCallResult:
        corr_id = (input_data.features or {}).get("_request_id")
        return self.backend_client.forecast_arrivals(
            payload,
            horizon=self._resolve_horizon(input_data),
            mode=self._resolve_mode(input_data),
            correlation_id=corr_id,
        )

    def map_outputs(self, raw_output: Any, input_data: PredictionInputData) -> PredictionResponse:
        tw = input_data.time_window or "next 3 hours"
        if isinstance(raw_output, dict):
            req_id = raw_output.get("_backend_request_id")
            if raw_output.get("is_available") is False:
                return PredictionResponse(
                    is_available=False,
                    prediction=None,
                    confidence=None,
                    model_name=raw_output.get("model_name") or self.model_name,
                    model_version=raw_output.get("model_version") or self.model_version,
                    error_message=raw_output.get("error") or "Arrival forecast unavailable due to insufficient history.",
                    metadata={
                        "source_type": "service_unavailable",
                        "error_code": raw_output.get("error_code") or "MISSING_HISTORY",
                        "backend_request_id": req_id,
                        "forecast_source": raw_output.get("forecast_source") or "UNAVAILABLE",
                        "mode": self._resolve_mode(input_data).upper(),
                    },
                )

            horizons = raw_output.get("horizons") or {}
            sub_key = self._resolve_sub_horizon_key(input_data)
            pred_vol = raw_output.get("predicted_volume")
            if pred_vol is None:
                pred_vol = horizons.get(sub_key, horizons.get("3h", horizons.get("1h", horizons.get("24h"))))
            clean_dict = {
                **{k: v for k, v in raw_output.items() if not str(k).startswith("_")},
                "predicted_volume": pred_vol,
                "requested_horizon": sub_key,
                "time_window": tw,
            }
            gen_ts = raw_output.get("generated_at") or datetime.now(timezone.utc).isoformat()
            stale = is_timestamp_stale(raw_output.get("generated_at"))
            return PredictionResponse(
                is_available=True,
                prediction=clean_dict,
                confidence=None,
                model_name=raw_output.get("model_name") or self.model_name,
                model_version=raw_output.get("model_version") or self.model_version,
                metadata={
                    "source_type": "stale_prediction" if stale else "backend_prediction",
                    "backend_request_id": req_id,
                    "generated_at": gen_ts,
                    "is_stale": stale,
                    "forecast_source": raw_output.get("forecast_source"),
                    "mode": self._resolve_mode(input_data).upper(),
                },
            )

        val = raw_output[0] if isinstance(raw_output, (list, tuple)) else raw_output
        return PredictionResponse(
            is_available=True,
            prediction={"predicted_volume": float(val), "time_window": tw},
            confidence=None,
            model_name=self.model_name,
            model_version=self.model_version,
        )


UnsupervisedFlowPatternAdapter = FlowPatternModelAdapter


def load_real_models(client: Optional[BackendAPIClient] = None) -> None:
    """
    Register authoritative backend HTTP proxy adapters in the Chatbot ModelRegistry.
    Zero duplicate ML artifacts are loaded into the Chatbot service process.
    """
    api_client = client or default_backend_client
    logger.info("Registering Chatbot HTTP proxy adapters targeting backend: %s", api_client.base_url)

    model_registry.register_model("waiting_time_model", WaitingTimeModelAdapter(backend_client=api_client))
    model_registry.register_model("crowding_model", CrowdingModelAdapter(backend_client=api_client))
    model_registry.register_model("high_demand_model", HighDemandModelAdapter(backend_client=api_client))
    model_registry.register_model("flow_pattern_model", FlowPatternModelAdapter(backend_client=api_client))
    model_registry.register_model("patient_volume_model", PatientVolumeModelAdapter(backend_client=api_client))

    logger.info("ModelRegistry proxy adapters active: %s", model_registry.list_models())
