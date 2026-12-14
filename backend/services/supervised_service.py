import logging
from datetime import datetime, timezone
from typing import Dict, Any, Optional
import numpy as np
import pandas as pd

from .artifact_loader import artifact_loader
from .inference_executor import InferenceCancelledError, is_current_inference_cancelled
from .monitoring_service import monitoring_service
from ..utils.feature_engineering import engineer_supervised_features
from ..schemas.data_quality import DataQualityReport
from ..schemas.hospital_state import HospitalState
from ..schemas.supervised import WaitingTimeResponse, CrowdingRiskResponse, SupervisedPredictionResponse

from .xai_explainer import explain_prediction, get_feature_names_from_preprocessor
from ..utils.validation import (
    ModelOutputValidationError,
    validate_crowding_outputs,
    validate_waiting_time_outputs,
)

logger = logging.getLogger("erflow.supervised_service")


class SupervisedService:
    """Handles inference for XGBoost Regressor (Waiting Time) and Classifier (Crowding Risk)."""

    def predict_waiting_time(self, state: HospitalState) -> WaitingTimeResponse:
        """Predict expected waiting time in minutes."""
        t0 = monitoring_service.record_inference_start("waiting_time_model")
        try:
            state_dict = state.model_dump()
            df_features = engineer_supervised_features(state_dict)

            preprocessor = artifact_loader.supervised_preprocessor
            regressor = artifact_loader.xgb_regressor
            if preprocessor is None or regressor is None:
                raise RuntimeError("Supervised waiting-time model artifacts are not loaded.")
            TARGET_MEAN_OFFSET = 43.35

            X_trans = preprocessor.transform(df_features)
            if not np.all(np.isfinite(X_trans)):
                raise ValueError("Non-finite features produced during waiting-time preprocessing.")
            pred_raw = float(regressor.predict(X_trans)[0])

            # Project 1h ahead (slight arrival & queue progression)
            state_1h = state_dict.copy()
            state_1h["hour_of_day"] = (state_1h["hour_of_day"] + 1) % 24
            state_1h["patients_waiting"] = max(1.0, state_1h["patients_waiting"] * 1.1)
            df_1h = engineer_supervised_features(state_1h)
            pred_1h_raw = float(regressor.predict(preprocessor.transform(df_1h))[0])

            # Projected peak (evening hour simulation)
            state_peak = state_dict.copy()
            state_peak["hour_of_day"] = 19
            state_peak["patients_waiting"] = max(state_peak["patients_waiting"], 35.0)
            state_peak["occupancy_percent"] = max(state_peak["occupancy_percent"], 85.0)
            df_peak = engineer_supervised_features(state_peak)
            pred_peak_raw = float(regressor.predict(preprocessor.transform(df_peak))[0])

            pred_wait, pred_1h, pred_peak = validate_waiting_time_outputs(
                pred_raw=pred_raw,
                pred_1h_raw=pred_1h_raw,
                pred_peak_raw=pred_peak_raw,
                offset=TARGET_MEAN_OFFSET,
            )

            # TreeSHAP feature explanation
            feature_names = get_feature_names_from_preprocessor(preprocessor)
            explanation = explain_prediction(regressor, X_trans, feature_names, top_k=4)

            trend = "Increasing" if pred_1h > pred_wait else ("Decreasing" if pred_1h < pred_wait else "Stable")
            m_name, m_ver, val_status = artifact_loader.get_runtime_model_info("waiting_time_model")
            mode_str = "DEMO" if str(state.forecast_mode or "").strip().lower() == "demo" else "REAL"

            resp = WaitingTimeResponse(
                waiting_time_minutes=pred_wait,
                predicted_1h=pred_1h,
                predicted_peak=pred_peak,
                trend=trend,
                model_name=m_name,
                model_version=m_ver,
                mode=mode_str,
                generated_at=datetime.now(timezone.utc).isoformat(),
                observation_timestamp=state.observation_timestamp,
                validation_status=val_status,
                data_quality=DataQualityReport(status="complete"),
                explanation=explanation,
            )
            monitoring_service.record_inference_success("waiting_time_model", t0, {"waiting_time_minutes": pred_wait}, state_dict)
            return resp
        except Exception as e:
            monitoring_service.record_inference_error("waiting_time_model", str(e))
            raise

    def predict_crowding_risk(self, state: HospitalState) -> CrowdingRiskResponse:
        """Predict multi-class crowding level and probability distribution."""
        t0 = monitoring_service.record_inference_start("crowding_model")
        try:
            state_dict = state.model_dump()
            df_features = engineer_supervised_features(state_dict)

            preprocessor = artifact_loader.supervised_preprocessor
            classifier = artifact_loader.xgb_classifier
            label_encoder = artifact_loader.label_encoder
            if preprocessor is None or classifier is None or label_encoder is None:
                raise RuntimeError("Supervised crowding model artifacts are not loaded.")

            X_trans = preprocessor.transform(df_features)
            if not np.all(np.isfinite(X_trans)):
                raise ValueError("Non-finite features produced during crowding preprocessing.")
            pred_enc = int(classifier.predict(X_trans)[0])
            pred_label = str(label_encoder.inverse_transform([pred_enc])[0])

            probs_arr = classifier.predict_proba(X_trans)[0]
            classes = [str(c) for c in label_encoder.classes_]

            display_level, prob_dict, score = validate_crowding_outputs(
                pred_label=pred_label,
                classes=classes,
                probs_arr=probs_arr,
            )

            # TreeSHAP feature explanation for assigned class index
            if is_current_inference_cancelled():
                raise InferenceCancelledError("Crowding prediction cancelled before TreeSHAP explanation.")
            feature_names = get_feature_names_from_preprocessor(preprocessor)
            explanation = explain_prediction(classifier, X_trans, feature_names, top_k=4, class_idx=pred_enc)
            m_name, m_ver, val_status = artifact_loader.get_runtime_model_info("crowding_model")
            mode_str = "DEMO" if str(state.forecast_mode or "").strip().lower() == "demo" else "REAL"

            resp = CrowdingRiskResponse(
                crowding_level=display_level,
                crowding_score=score,
                probabilities=prob_dict,
                model_name=m_name,
                model_version=m_ver,
                mode=mode_str,
                generated_at=datetime.now(timezone.utc).isoformat(),
                observation_timestamp=state.observation_timestamp,
                validation_status=val_status,
                expected_window="6:00 PM – 9:00 PM" if state.hour_of_day >= 15 else "Next 3 Hours",
                data_quality=DataQualityReport(status="complete"),
                explanation=explanation,
            )
            monitoring_service.record_inference_success("crowding_model", t0, {"crowding_level": display_level, "crowding_score": score}, state_dict)
            return resp
        except InferenceCancelledError:
            raise
        except Exception as e:
            monitoring_service.record_inference_error("crowding_model", str(e))
            raise

    def predict_all(self, state: HospitalState) -> SupervisedPredictionResponse:
        """Run both supervised models sequentially with cooperative cancellation check."""
        wt = self.predict_waiting_time(state)
        if is_current_inference_cancelled():
            raise InferenceCancelledError("Supervised prediction cancelled before crowding risk model.")
        cr = self.predict_crowding_risk(state)
        return SupervisedPredictionResponse(
            waiting_time=wt,
            crowding_risk=cr
        )


supervised_service = SupervisedService()
