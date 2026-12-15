import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from .artifact_loader import artifact_loader
from .history_provider import HistoryProvider, HistoryResolutionResult, REQUIRED_LSTM_TIMESTEPS, history_provider
from .monitoring_service import monitoring_service
from ..config import get_prediction_freshness_config
from ..schemas.data_quality import DataQualityReport
from ..schemas.deep_learning import (
    ArrivalForecastResponse,
    ForecastHorizon,
    HorizonPredictionWithInterval,
    PredictionInterval,
    TimeSeriesPoint,
)
from ..schemas.hospital_state import HospitalState
from ..utils.feature_engineering import LSTM_FEATURE_COLUMNS, build_lstm_feature_matrix
from ..utils.forecast_uncertainty import (
    DEFAULT_COVERAGE_LEVEL,
    UNCERTAINTY_METHOD,
    compute_calibrated_prediction_interval,
)
from ..utils.forecasting_models import (
    REQUIRED_HISTORY_HOURS,
    RIDGE_MODEL_VERSION,
    build_168h_ridge_features,
    predict_from_ridge_bundle,
    rollout_recursive_ridge_hourly,
)
from ..utils.validation import (
    ModelOutputValidationError,
    validate_coverage_level_param,
    validate_forecast_mode_param,
    validate_horizon_param,
    validate_lstm_horizon_outputs,
)

logger = logging.getLogger("erflow.deep_learning_service")

DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MODEL_VERSION = RIDGE_MODEL_VERSION


class DeepLearningService:
    """Handles multi-horizon arrival forecasting using Statistical Direct Ridge Regression."""

    def __init__(self, provider: Optional[HistoryProvider] = None) -> None:
        self.history_provider: HistoryProvider = provider or history_provider

    def _ensure_loaded(self) -> None:
        if not artifact_loader.is_loaded:
            artifact_loader.load_all()

    def _get_expected_sequence_length(self) -> int:
        bundle = getattr(artifact_loader, "ridge_forecaster", None)
        if isinstance(bundle, dict) and bundle.get("required_history_hours"):
            return int(bundle["required_history_hours"])
        cfg_len = artifact_loader.lstm_config.get("sequence_length") if artifact_loader.lstm_config else None
        return int(cfg_len) if cfg_len else REQUIRED_HISTORY_HOURS

    def _get_expected_feature_columns(self) -> List[str]:
        scaler = artifact_loader.lstm_feature_scaler
        if scaler is not None and hasattr(scaler, "feature_names_in_"):
            return [str(c) for c in scaler.feature_names_in_]
        cfg_cols = artifact_loader.lstm_config.get("feature_columns") if artifact_loader.lstm_config else None
        if cfg_cols:
            return [str(c) for c in cfg_cols]
        return list(LSTM_FEATURE_COLUMNS)

    def _prepare_scaled_sequence(
        self,
        rates: List[float],
        hours: List[int],
        days: List[int],
        months: List[int],
        seq_len: int,
    ) -> np.ndarray:
        """Build (1, seq_len, 17) scaled LSTM input tensor matching training feature order."""
        feature_df = build_lstm_feature_matrix(
            rates=rates,
            hours=hours,
            days=days,
            months=months,
            sequence_length=seq_len,
        )
        expected_cols = self._get_expected_feature_columns()
        if list(feature_df.columns) != expected_cols:
            feature_df = feature_df[expected_cols]

        feature_scaler = artifact_loader.lstm_feature_scaler
        scaled_arr = feature_scaler.transform(feature_df).astype(np.float32)
        if scaled_arr.shape != (seq_len, len(expected_cols)):
            raise ValueError(
                f"Unexpected scaled LSTM input shape {scaled_arr.shape}; expected ({seq_len}, {len(expected_cols)})."
            )
        if not np.all(np.isfinite(scaled_arr)):
            raise ValueError("Non-finite values detected after LSTM feature scaling.")
        return np.expand_dims(scaled_arr, axis=0)

    def _build_unavailable_response(
        self,
        horizon: str,
        history: HistoryResolutionResult,
        generated_at: str,
        coverage_level: float = DEFAULT_COVERAGE_LEVEL,
        observation_timestamp: Optional[str] = None,
    ) -> ArrivalForecastResponse:
        m_name, m_ver, val_status = artifact_loader.get_runtime_model_info("patient_volume_model")
        mode_str = "DEMO" if history.mode == "demo" else "REAL"
        return ArrivalForecastResponse(
            is_available=False,
            status="unavailable",
            error=history.error_message,
            error_code=history.error_code,
            horizon=horizon,
            prediction_interval=PredictionInterval(
                is_available=False,
                nominal_coverage=coverage_level,
                quality_status="unavailable",
                unavailable_reason=history.error_message or "Forecast unavailable due to missing history.",
            ),
            horizons={},
            forecast_cards=[],
            predicted_peak_time=None,
            predicted_peak_rate=None,
            trend="Unavailable",
            series=[],
            model_name=m_name or "Statistical Direct Ridge Forecaster",
            model_version=m_ver or MODEL_VERSION,
            mode=mode_str,
            forecast_source="UNAVAILABLE",
            history_window=history.to_window_metadata(),
            generated_at=generated_at,
            observation_timestamp=observation_timestamp,
            forecast_target_timestamp=None,
            freshness_thresholds=get_prediction_freshness_config().to_dict(),
            fallback_used=False,
            data_source="UNAVAILABLE (No valid 168-hour hospital arrival history supplied)",
            validation_status=val_status,
            validation_metrics=None,
            data_quality=DataQualityReport(
                status="insufficient_history"
                if history.record_count > 0
                or history.error_code
                in (
                    "MISSING_HISTORY",
                    "INSUFFICIENT_REAL_HISTORY",
                    "INSUFFICIENT_HISTORY",
                    "MISSING_TIMESTAMPS",
                )
                else "unavailable",
                missing_fields=["arrival_history"] if history.record_count == 0 else [],
                unavailable_signals=(
                    ["history_database"]
                    if history.error_code == "HISTORY_DATABASE_UNAVAILABLE"
                    else ["arrival_history"]
                ),
                warnings=[
                    history.error_message
                    or "Insufficient historical observations are available for this forecast horizon."
                ],
                impact_explanation=(
                    "Historical arrival database connection failed; persisted hospital observations could not be loaded."
                    if history.error_code == "HISTORY_DATABASE_UNAVAILABLE"
                    else "Direct Ridge arrival forecasting requires a contiguous 168-hour arrival history window "
                    "to compute lagged temporal features; predictions cannot be generated without it in REAL mode."
                ),
                history_status=history.to_window_metadata(),
            ),
        )

    @staticmethod
    def _compute_forecast_target_timestamp(obs_ts: Optional[str], horizon_hours: int) -> Optional[str]:
        if not obs_ts or not isinstance(obs_ts, str):
            return None
        try:
            normalized = obs_ts.strip().replace("Z", "+00:00")
            parsed = datetime.fromisoformat(normalized)
            target_dt = parsed + timedelta(hours=int(horizon_hours))
            out = target_dt.isoformat()
            if obs_ts.strip().endswith("Z") and out.endswith("+00:00"):
                out = f"{out[:-6]}Z"
            return out
        except Exception:
            return None

    @staticmethod
    def _inverse_transform_finite(scaled_preds: Any, target_scaler: Any) -> np.ndarray:
        """Ensure raw LSTM tensor is finite before calling sklearn MinMaxScaler.inverse_transform."""
        arr = np.asarray(scaled_preds, dtype=np.float64)
        if arr.size == 0 or not np.all(np.isfinite(arr)):
            monitoring_service.record_validation_failure("patient_volume_model")
            raise ModelOutputValidationError(
                "patient_volume_model",
                "INVALID_LSTM_OUTPUT",
                "horizons",
                "LSTM model produced missing dimensions or non-finite raw predictions.",
            )
        return target_scaler.inverse_transform(arr)[0]

    def _run_recursive_forecasting(
        self,
        rates_hist: List[float],
        hours_hist: List[int],
        days_hist: List[int],
        months_hist: List[int],
        steps: int,
        seq_len: int,
    ) -> List[float]:
        self._ensure_loaded()
        model = artifact_loader.lstm_model
        target_scaler = artifact_loader.lstm_target_scaler

        curr_h = hours_hist[-1]
        curr_d = days_hist[-1]
        curr_m = months_hist[-1]

        rates_buf = list(rates_hist)
        hours_buf = list(hours_hist)
        days_buf = list(days_hist)
        months_buf = list(months_hist)
        max_buf = seq_len * 2

        pred_hourly: List[float] = []
        for step in range(1, steps + 1):
            seq_input = self._prepare_scaled_sequence(
                rates=rates_buf,
                hours=hours_buf,
                days=days_buf,
                months=months_buf,
                seq_len=seq_len,
            )
            raw_pred = model.predict(seq_input)
            unscaled = self._inverse_transform_finite(raw_pred, target_scaler)
            if not np.all(np.isfinite(unscaled)) or float(unscaled[0]) < -1.0:
                monitoring_service.record_validation_failure("patient_volume_model")
                raise ModelOutputValidationError(
                    "patient_volume_model",
                    "INVALID_LSTM_OUTPUT",
                    "series",
                    "Non-finite or negative arrival rate produced by LSTM model during recursive forecast.",
                )

            next_rate = float(max(0.0, float(unscaled[0])))
            pred_hourly.append(next_rate)

            next_h = (curr_h + step) % 24
            next_d = (curr_d + (curr_h + step) // 24) % 7
            next_m = curr_m

            rates_buf.append(next_rate)
            hours_buf.append(next_h)
            days_buf.append(next_d)
            months_buf.append(next_m)

            if len(rates_buf) > max_buf:
                rates_buf = rates_buf[-max_buf:]
                hours_buf = hours_buf[-max_buf:]
                days_buf = days_buf[-max_buf:]
                months_buf = months_buf[-max_buf:]

        return pred_hourly

    def _format_data_source(self, history: HistoryResolutionResult, horizon_label: str) -> str:
        if history.mode == "demo":
            return f"DEMO MODE ({history.source} - {horizon_label})"
        return f"HOSPITAL OBSERVATION HISTORY ({history.source} - {horizon_label})"

    def forecast_arrivals(
        self,
        state: HospitalState,
        horizon: str = "24h",
        mode: Optional[str] = None,
        coverage_level: Optional[float] = None,
    ) -> ArrivalForecastResponse:
        """Run Statistical Direct Ridge arrival forecasting with calibrated uncertainty bounds."""
        t0 = monitoring_service.record_inference_start("patient_volume_model")
        self._ensure_loaded()
        generated_at = datetime.now(timezone.utc).isoformat()
        valid_horizon = validate_horizon_param(horizon if horizon is not None else "24h")
        effective_mode = validate_forecast_mode_param(mode or state.forecast_mode or "real")
        valid_cov = validate_coverage_level_param(coverage_level)
        seq_len = self._get_expected_sequence_length()

        try:
            history = self.history_provider.resolve_history(
                state=state,
                mode=effective_mode,
                required_length=seq_len,
            )

            if not history.is_valid:
                monitoring_service.record_validation_failure("patient_volume_model")
                logger.warning(
                    "Arrival forecast unavailable (%s): %s",
                    history.error_code,
                    history.error_message,
                )
                return self._build_unavailable_response(
                    horizon=valid_horizon,
                    history=history,
                    generated_at=generated_at,
                    coverage_level=valid_cov,
                    observation_timestamp=state.observation_timestamp,
                )

            bundle = artifact_loader.ridge_forecaster
            if not isinstance(bundle, dict) or not bundle.get("cumulative_models"):
                raise RuntimeError("Statistical Direct Ridge forecaster bundle is not loaded.")

            rates_h = history.rates
            hours_h = history.hours
            days_h = history.days
            months_h = history.months
            window_meta = history.to_window_metadata()
            obs_ts = (window_meta or {}).get("end") or state.observation_timestamp
            freshness_cfg = get_prediction_freshness_config().to_dict()
            mode_str = "DEMO" if history.mode == "demo" else "REAL"
            status_str = "demo" if history.mode == "demo" else "available"
            fc_name, fc_ver, fc_val_status = artifact_loader.get_runtime_model_info("patient_volume_model")
            active_model_name = fc_name or "Statistical Direct Ridge Forecaster"
            active_model_ver = fc_ver or MODEL_VERSION
            uncertainty_disclaimer = (
                "Prediction intervals represent calibrated out-of-sample split-conformal coverage bounds "
                "(normalized by sqrt(predicted arrivals)), NOT model confidence or posterior probabilities."
            )

            if valid_horizon == "24h":
                raw_cum, pred_hourly = predict_from_ridge_bundle(
                    bundle, rates_h, hours_h, days_h, months_h
                )
                if not np.all(np.isfinite(raw_cum)) or not np.all(np.isfinite(pred_hourly)):
                    monitoring_service.record_validation_failure("patient_volume_model")
                    raise ModelOutputValidationError(
                        "patient_volume_model",
                        "INVALID_FORECAST_OUTPUT",
                        "horizons",
                        "Statistical Direct Ridge model produced non-finite arrival predictions.",
                    )
                pred_1h, pred_3h, pred_6h, pred_24h = validate_lstm_horizon_outputs(raw_cum)

                horizons = {
                    "1h": pred_1h,
                    "3h": pred_3h,
                    "6h": pred_6h,
                    "24h": pred_24h,
                }
                cal_spec = bundle.get("uncertainty_calibration") if history.mode == "real" else None
                demo_unavail_reason = (
                    "Calibrated prediction intervals are only emitted for REAL historical forecasts, not synthetic DEMO patterns."
                )

                h_map = [("1h", 1, "Next 1 Hour", pred_1h), ("3h", 3, "Next 3 Hours", pred_3h), ("6h", 6, "Next 6 Hours", pred_6h), ("24h", 24, "Next 24 Hours", pred_24h)]
                horizon_intervals: Dict[str, PredictionInterval] = {}
                horizon_predictions: List[HorizonPredictionWithInterval] = []
                cards: List[ForecastHorizon] = []

                for h_key, h_num, h_label, h_val in h_map:
                    if history.mode == "demo":
                        iv_dict = {
                            "is_available": False,
                            "nominal_coverage": valid_cov,
                            "quality_status": "unavailable",
                            "unavailable_reason": demo_unavail_reason,
                        }
                    else:
                        iv_dict = compute_calibrated_prediction_interval(
                            predicted_value=float(h_val),
                            horizon_label=h_key,
                            calibration_spec=cal_spec,
                            coverage_level=valid_cov,
                        )
                    iv_obj = PredictionInterval(**iv_dict)
                    horizon_intervals[h_key] = iv_obj
                    horizon_predictions.append(
                        HorizonPredictionWithInterval(
                            predicted_arrivals=h_val,
                            prediction_interval=iv_obj,
                            forecast_horizon_hours=h_num,
                            model_version=active_model_ver,
                        )
                    )
                    cards.append(
                        ForecastHorizon(
                            id=h_key,
                            label=h_label,
                            value=h_val,
                            unit="patients",
                            prediction_interval=iv_obj,
                        )
                    )

                # Observed points come strictly from the validated history window (never ER_dataset.csv)
                timeline: List[TimeSeriesPoint] = []
                obs_count = min(18, len(rates_h))
                for r_val, h_val in zip(rates_h[-obs_count:], hours_h[-obs_count:]):
                    t_label = f"{h_val % 12 or 12} {'AM' if h_val < 12 else 'PM'}"
                    timeline.append(TimeSeriesPoint(t=t_label, value=float(round(r_val, 1)), kind="observed"))

                current_h = hours_h[-1]
                peak_rate = 0.0
                peak_time = f"{current_h % 12 or 12}:00 {'PM' if current_h >= 12 else 'AM'}"
                for i, hourly_val in enumerate(pred_hourly, start=1):
                    h = (current_h + i) % 24
                    val = float(round(hourly_val, 1))
                    if val > peak_rate:
                        peak_rate = val
                        peak_time = f"{h % 12 or 12}:00 {'PM' if h >= 12 else 'AM'}"
                    t_label = f"{h % 12 or 12} {'AM' if h < 12 else 'PM'}"
                    pt_lower, pt_upper = None, None
                    if history.mode == "real" and isinstance(cal_spec, dict):
                        step_iv = compute_calibrated_prediction_interval(
                            predicted_value=val,
                            horizon_label="hourly",
                            calibration_spec=cal_spec,
                            coverage_level=valid_cov,
                            step_offset=i,
                        )
                        if step_iv.get("is_available"):
                            pt_lower = step_iv.get("lower")
                            pt_upper = step_iv.get("upper")
                    timeline.append(
                        TimeSeriesPoint(t=t_label, value=val, kind="forecast", lower=pt_lower, upper=pt_upper)
                    )

                trend = "Increasing" if pred_3h > (pred_1h * 2.5) else "Stable"
                val_metrics = (
                    dict(bundle.get("holdout_validation_metrics") or {})
                    if history.mode == "real"
                    else None
                )

                resp = ArrivalForecastResponse(
                    is_available=True,
                    status=status_str,
                    horizon="24h",
                    forecast_horizon_hours=24,
                    predicted_arrivals=pred_24h,
                    prediction_interval=horizon_intervals["24h"],
                    horizon_intervals=horizon_intervals,
                    horizon_predictions=horizon_predictions,
                    uncertainty_method=UNCERTAINTY_METHOD,
                    uncertainty_disclaimer=uncertainty_disclaimer,
                    horizons=horizons,
                    forecast_cards=cards,
                    predicted_peak_time=peak_time,
                    predicted_peak_rate=float(round(peak_rate, 1)),
                    trend=trend,
                    series=timeline,
                    model_name=active_model_name,
                    model_version=active_model_ver,
                    mode=mode_str,
                    forecast_source=history.source,
                    history_window=window_meta,
                    generated_at=generated_at,
                    observation_timestamp=obs_ts,
                    forecast_target_timestamp=self._compute_forecast_target_timestamp(obs_ts, 24),
                    freshness_thresholds=freshness_cfg,
                    fallback_used=history.fallback_used,
                    data_source=self._format_data_source(history, "24h Direct Forecast"),
                    validation_status=fc_val_status,
                    validation_metrics=val_metrics,
                    data_quality=DataQualityReport(
                        status="complete" if horizon_intervals["24h"].is_available else "partial",
                        unavailable_signals=[] if horizon_intervals["24h"].is_available else ["prediction_interval"],
                        warnings=(
                            []
                            if horizon_intervals["24h"].is_available
                            else [
                                horizon_intervals["24h"].unavailable_reason
                                or "Calibrated prediction intervals are unavailable for this horizon."
                            ]
                        ),
                        impact_explanation=(
                            None
                            if horizon_intervals["24h"].is_available
                            else "Point arrival forecasts are available, but calibrated upper/lower uncertainty bounds could not be attached."
                        ),
                        history_status=window_meta,
                    ),
                )

            elif valid_horizon == "7d":
                pred_hourly = rollout_recursive_ridge_hourly(
                    bundle, rates_h, hours_h, days_h, months_h, steps=168
                )
                if not np.all(np.isfinite(pred_hourly)):
                    monitoring_service.record_validation_failure("patient_volume_model")
                    raise ModelOutputValidationError(
                        "patient_volume_model",
                        "INVALID_FORECAST_OUTPUT",
                        "series",
                        "Non-finite values generated during 7-day Ridge rollout.",
                    )
                daily_forecasts = [float(round(sum(pred_hourly[i * 24 : (i + 1) * 24]), 1)) for i in range(7)]

                timeline = []
                full_days_avail = len(rates_h) // 24
                obs_days = min(7, full_days_avail)
                obs_start = len(rates_h) - (obs_days * 24)
                for i in range(obs_days):
                    chunk_r = rates_h[obs_start + i * 24 : obs_start + (i + 1) * 24]
                    chunk_d = days_h[obs_start + i * 24]
                    timeline.append(
                        TimeSeriesPoint(t=DAY_NAMES[chunk_d % 7], value=float(round(sum(chunk_r), 1)), kind="observed")
                    )

                curr_d = days_h[-1]
                peak_day_val = max(daily_forecasts)
                peak_day_idx = daily_forecasts.index(peak_day_val)
                peak_day_name = DAY_NAMES[(curr_d + 1 + peak_day_idx) % 7]

                for i, d_val in enumerate(daily_forecasts):
                    d_code = (curr_d + 1 + i) % 7
                    timeline.append(TimeSeriesPoint(t=f"{DAY_NAMES[d_code]} (proj.)", value=d_val, kind="forecast"))

                total_7d = float(round(sum(daily_forecasts), 1))
                daily_avg = float(round(total_7d / 7.0, 1))

                cards = [
                    ForecastHorizon(id="peak_day", label="Peak Day Volume", value=peak_day_val, unit="patients"),
                    ForecastHorizon(id="total_7d", label="7-Day Total Arrivals", value=total_7d, unit="patients"),
                    ForecastHorizon(id="daily_avg", label="Daily Avg Demand", value=daily_avg, unit="pts/day"),
                    ForecastHorizon(id="peak_day_name", label="Peak Arrival Day", value=peak_day_val, unit=peak_day_name),
                ]
                horizons = {
                    "peak_day_volume": peak_day_val,
                    "total_7d": total_7d,
                    "daily_avg": daily_avg,
                    "peak_day": peak_day_name,
                }
                trend = "Increasing" if daily_forecasts[-1] > daily_forecasts[0] else "Stable"

                uncal_7d = PredictionInterval(
                    is_available=False,
                    nominal_coverage=valid_cov,
                    quality_status="unavailable",
                    unavailable_reason=(
                        "Out-of-sample residual calibration covers 1h–24h direct horizons only; "
                        "7-day recursive rollouts lack empirical calibration bounds."
                    ),
                )
                resp = ArrivalForecastResponse(
                    is_available=True,
                    status=status_str,
                    horizon="7d",
                    forecast_horizon_hours=168,
                    predicted_arrivals=total_7d,
                    prediction_interval=uncal_7d,
                    uncertainty_method=UNCERTAINTY_METHOD,
                    uncertainty_disclaimer=uncertainty_disclaimer,
                    horizons=horizons,
                    forecast_cards=cards,
                    predicted_peak_time=peak_day_name,
                    predicted_peak_rate=peak_day_val,
                    trend=trend,
                    series=timeline,
                    model_name=active_model_name,
                    model_version=active_model_ver,
                    mode=mode_str,
                    forecast_source=history.source,
                    history_window=window_meta,
                    generated_at=generated_at,
                    observation_timestamp=obs_ts,
                    forecast_target_timestamp=self._compute_forecast_target_timestamp(obs_ts, 168),
                    freshness_thresholds=freshness_cfg,
                    fallback_used=history.fallback_used,
                    data_source=self._format_data_source(history, "7-Day Extrapolated Forecast (Unvalidated Multi-Day)"),
                    validation_status=fc_val_status,
                    validation_metrics=None,
                    data_quality=DataQualityReport(
                        status="partial",
                        unavailable_signals=["prediction_interval"],
                        warnings=[
                            "Out-of-sample residual calibration covers 1h–24h direct horizons only; 7-day recursive rollouts lack empirical prediction intervals."
                        ],
                        impact_explanation=(
                            "7-day totals reflect recursive rolling predictions without empirical upper/lower uncertainty bounds."
                        ),
                        history_status=window_meta,
                    ),
                )

            else:
                pred_hourly = rollout_recursive_ridge_hourly(
                    bundle, rates_h, hours_h, days_h, months_h, steps=720
                )
                if not np.all(np.isfinite(pred_hourly)):
                    monitoring_service.record_validation_failure("patient_volume_model")
                    raise ModelOutputValidationError(
                        "patient_volume_model",
                        "INVALID_FORECAST_OUTPUT",
                        "series",
                        "Non-finite values generated during 30-day Ridge rollout.",
                    )
                daily_forecasts = [float(round(sum(pred_hourly[i * 24 : (i + 1) * 24]), 1)) for i in range(30)]

                timeline = []
                full_days_avail = len(rates_h) // 24
                obs_days = min(30, full_days_avail)
                obs_start = len(rates_h) - (obs_days * 24)
                for i in range(obs_days):
                    chunk_r = rates_h[obs_start + i * 24 : obs_start + (i + 1) * 24]
                    timeline.append(
                        TimeSeriesPoint(t=f"Day -{obs_days - i}", value=float(round(sum(chunk_r), 1)), kind="observed")
                    )

                for i, d_val in enumerate(daily_forecasts):
                    timeline.append(TimeSeriesPoint(t=f"Day +{i + 1} (proj.)", value=d_val, kind="forecast"))

                peak_day_val = max(daily_forecasts)
                peak_day_idx = daily_forecasts.index(peak_day_val) + 1
                total_30d = float(round(sum(daily_forecasts), 1))
                daily_avg = float(round(total_30d / 30.0, 1))
                weekly_sums = [sum(daily_forecasts[w * 7 : (w + 1) * 7]) for w in range(4)]
                busiest_week = f"Week {weekly_sums.index(max(weekly_sums)) + 1}"

                cards = [
                    ForecastHorizon(id="peak_day_30d", label="Peak Day Volume", value=peak_day_val, unit="patients"),
                    ForecastHorizon(id="total_30d", label="30-Day Total Volume", value=total_30d, unit="patients"),
                    ForecastHorizon(id="daily_avg_30d", label="30-Day Daily Average", value=daily_avg, unit="pts/day"),
                    ForecastHorizon(id="busiest_week", label="Busiest Week Projected", value=peak_day_val, unit=busiest_week),
                ]
                horizons = {
                    "peak_day_volume": peak_day_val,
                    "total_30d": total_30d,
                    "daily_avg": daily_avg,
                    "busiest_week": busiest_week,
                }
                trend = "Increasing" if total_30d > 14000 else "Stable"

                uncal_30d = PredictionInterval(
                    is_available=False,
                    nominal_coverage=valid_cov,
                    quality_status="unavailable",
                    unavailable_reason=(
                        "Out-of-sample residual calibration covers 1h–24h direct horizons only; "
                        "30-day recursive rollouts lack empirical calibration bounds."
                    ),
                )
                resp = ArrivalForecastResponse(
                    is_available=True,
                    status=status_str,
                    horizon="30d",
                    forecast_horizon_hours=720,
                    predicted_arrivals=total_30d,
                    prediction_interval=uncal_30d,
                    uncertainty_method=UNCERTAINTY_METHOD,
                    uncertainty_disclaimer=uncertainty_disclaimer,
                    horizons=horizons,
                    forecast_cards=cards,
                    predicted_peak_time=f"Day +{peak_day_idx}",
                    predicted_peak_rate=peak_day_val,
                    trend=trend,
                    series=timeline,
                    model_name=active_model_name,
                    model_version=active_model_ver,
                    mode=mode_str,
                    forecast_source=history.source,
                    history_window=window_meta,
                    generated_at=generated_at,
                    observation_timestamp=obs_ts,
                    forecast_target_timestamp=self._compute_forecast_target_timestamp(obs_ts, 720),
                    freshness_thresholds=freshness_cfg,
                    fallback_used=history.fallback_used,
                    data_source=self._format_data_source(history, "30-Day Extrapolated Forecast (Unvalidated Multi-Day)"),
                    validation_status=fc_val_status,
                    validation_metrics=None,
                    data_quality=DataQualityReport(
                        status="partial",
                        unavailable_signals=["prediction_interval"],
                        warnings=[
                            "Out-of-sample residual calibration covers 1h–24h direct horizons only; 30-day recursive rollouts lack empirical prediction intervals."
                        ],
                        impact_explanation=(
                            "30-day totals reflect recursive rolling predictions without empirical upper/lower uncertainty bounds."
                        ),
                        history_status=window_meta,
                    ),
                )

            monitoring_service.record_inference_success(
                "patient_volume_model",
                t0,
                {"horizon": valid_horizon, "forecast_source": history.source},
                state.model_dump(exclude={"arrival_observations", "recent_arrival_history"}),
            )
            return resp

        except Exception as e:
            logger.error(f"Error in deep learning forecast for horizon={horizon}: {e}", exc_info=True)
            monitoring_service.record_inference_error("patient_volume_model", str(e))
            raise


deep_learning_service = DeepLearningService()
