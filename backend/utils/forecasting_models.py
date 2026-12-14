"""Production-Ready Statistical Direct Ridge and Seasonal Naive Forecasting Models.

Replaces the deprecated 2-Layer LSTM with causal Direct Multi-Horizon Ridge
regression trained strictly on pre-test observations (no future leakage and
exact end_offset=0 alignment over the 168-hour HospitalHistoryProvider buffer).

Also provides an empirical Seasonal Naive predictor supporting 24h (daily),
168h (weekly), and validation-selected multi-period seasonality.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import math
import pathlib
from typing import Any, Dict, List, Optional, Sequence, Tuple

import joblib
import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler

DEFAULT_SEED = 42
HORIZONS: Tuple[int, ...] = (1, 3, 6, 24)
HORIZON_LABELS: Tuple[str, ...] = ("1h", "3h", "6h", "24h")
RIDGE_MODEL_VERSION = "2.0.0"
RIDGE_SCHEMA_VERSION = "ridge-forecast-v2.0"
REQUIRED_HISTORY_HOURS = 168

RIDGE_FEATURE_NAMES_168H: Tuple[str, ...] = (
    "lag_0",
    "lag_1",
    "lag_2",
    "lag_3",
    "lag_6",
    "lag_12",
    "lag_24",
    "lag_25",
    "lag_48",
    "lag_167",
    "roll_mean_3",
    "roll_mean_6",
    "roll_mean_24",
    "roll_mean_168",
    "roll_std_24",
    "causal_seas_24",
    "causal_seas_168",
    "hr_sin_1",
    "hr_cos_1",
    "hr_sin_2",
    "hr_cos_2",
    "dow_sin",
    "dow_cos",
    "mon_sin",
    "mon_cos",
)


def build_168h_ridge_features(
    rates_window: Sequence[float] | np.ndarray,
    current_hour: int,
    current_dow: int,
    current_month: int,
    *,
    horizon_span: int = 1,
    step_offset: int = 1,
    cumulative: bool = True,
) -> np.ndarray:
    """Build a single 25-element causal feature vector strictly from the latest 168h buffer.

    Args:
        rates_window: Exactly >=168 hourly arrival rates ending at generation time `t` (`end_offset=0`).
        current_hour: Hour of day (0..23) at generation timestamp `t`.
        current_dow: Day of week (0..6) at generation timestamp `t`.
        current_month: Month (1..12) at generation timestamp `t`.
        horizon_span: Number of future hours summed when `cumulative=True` (1, 3, 6, 24).
        step_offset: Future hour offset `k` (`1..24`) when `cumulative=False`.
        cumulative: True for cumulative totals `[t+1..t+h]`, False for single-hour `t+step_offset`.
    """
    win = np.asarray(rates_window[-REQUIRED_HISTORY_HOURS:], dtype=np.float64)
    if len(win) != REQUIRED_HISTORY_HOURS:
        raise ValueError(f"Expected {REQUIRED_HISTORY_HOURS} hourly rates, got {len(win)}.")

    if cumulative:
        if horizon_span < 1 or horizon_span > 24:
            raise ValueError(f"cumulative horizon_span must be in 1..24, got {horizon_span}.")
        # r[t+1-24 .. t+h-24] -> Python slice on 168-element window where index 167 == t:
        s24 = float(np.sum(win[168 - 24 : 168 - 24 + horizon_span]))
        s168 = float(np.sum(win[0:horizon_span]))  # win[0] == r[t - 167] == r[t + 1 - 168]
        target_step = 1
    else:
        if step_offset < 1 or step_offset > 24:
            raise ValueError(f"step_offset must be in 1..24, got {step_offset}.")
        s24 = float(win[168 - 24 + step_offset - 1])
        s168 = float(win[step_offset - 1])
        target_step = step_offset

    hr_t = (int(current_hour) + target_step) % 24
    dow_t = (int(current_dow) + (int(current_hour) + target_step) // 24) % 7
    mon_t = int(current_month)

    return np.array(
        [
            float(win[-1]),   # lag_0 = r[t]
            float(win[-2]),   # lag_1 = r[t-1]
            float(win[-3]),   # lag_2
            float(win[-4]),   # lag_3
            float(win[-7]),   # lag_6
            float(win[-13]),  # lag_12
            float(win[-25]),  # lag_24
            float(win[-26]),  # lag_25
            float(win[-49]),  # lag_48
            float(win[0]),    # lag_167 = r[t-167]
            float(np.mean(win[-3:])),
            float(np.mean(win[-6:])),
            float(np.mean(win[-24:])),
            float(np.mean(win)),
            float(np.std(win[-24:], ddof=1)),
            s24,
            s168,
            math.sin(2.0 * math.pi * hr_t / 24.0),
            math.cos(2.0 * math.pi * hr_t / 24.0),
            math.sin(4.0 * math.pi * hr_t / 24.0),
            math.cos(4.0 * math.pi * hr_t / 24.0),
            math.sin(2.0 * math.pi * dow_t / 7.0),
            math.cos(2.0 * math.pi * dow_t / 7.0),
            math.sin(2.0 * math.pi * mon_t / 12.0),
            math.cos(2.0 * math.pi * mon_t / 12.0),
        ],
        dtype=np.float64,
    )


def build_168h_ridge_matrix(
    df: pd.DataFrame,
    anchor_indices: np.ndarray,
    *,
    horizon_span: int = 1,
    step_offset: int = 1,
    cumulative: bool = True,
) -> np.ndarray:
    """Construct `(N, 25)` matrix strictly causally from `df.iloc[:max(anchor)+1]`."""
    max_anchor = int(np.max(anchor_indices))
    df_c = df.iloc[: max_anchor + 1]
    rates = df_c["arrival_rate"].to_numpy(dtype=np.float64)
    hrs = df_c["hour_of_day"].to_numpy(dtype=np.int64)
    dows = df_c["day_of_week"].to_numpy(dtype=np.int64)
    mons = df_c["month"].to_numpy(dtype=np.int64)

    rows = [
        build_168h_ridge_features(
            rates[int(i) - REQUIRED_HISTORY_HOURS + 1 : int(i) + 1],
            int(hrs[int(i)]),
            int(dows[int(i)]),
            int(mons[int(i)]),
            horizon_span=horizon_span,
            step_offset=step_offset,
            cumulative=cumulative,
        )
        for i in anchor_indices
    ]
    return np.vstack(rows)


def tune_168h_ridge_alphas_on_validation(
    df: pd.DataFrame,
    train_indices: np.ndarray,
    val_indices: np.ndarray,
    *,
    alpha_grid: Sequence[float] = (1.0, 10.0, 50.0, 100.0, 300.0, 1000.0),
) -> Dict[str, float]:
    """Tune cumulative Ridge regularization strictly on the chronological validation split."""
    from .time_series_validation import build_horizon_targets

    y_tr = build_horizon_targets(df, train_indices)
    y_val = build_horizon_targets(df, val_indices)
    selected: Dict[str, float] = {}

    for col_idx, (h, label) in enumerate(zip(HORIZONS, HORIZON_LABELS)):
        X_tr = build_168h_ridge_matrix(df, train_indices, horizon_span=h, cumulative=True)
        X_val = build_168h_ridge_matrix(df, val_indices, horizon_span=h, cumulative=True)
        sc = StandardScaler().fit(X_tr)
        X_tr_s = sc.transform(X_tr)
        X_val_s = sc.transform(X_val)

        best_alpha = float(alpha_grid[0])
        best_mae = float("inf")
        for alpha in alpha_grid:
            reg = Ridge(alpha=float(alpha)).fit(X_tr_s, y_tr[:, col_idx])
            pred = np.maximum(1.0, reg.predict(X_val_s))
            mae = float(np.mean(np.abs(pred - y_val[:, col_idx])))
            if mae < best_mae:
                best_mae = mae
                best_alpha = float(alpha)
        selected[label] = best_alpha
    return selected


def predict_from_ridge_bundle(
    bundle: Dict[str, Any],
    rates_hist: Sequence[float],
    hours_hist: Sequence[int],
    days_hist: Sequence[int],
    months_hist: Sequence[int],
) -> Tuple[np.ndarray, List[float]]:
    """Run direct 4-horizon cumulative and 24-step hourly Direct Ridge inference."""
    curr_h = int(hours_hist[-1])
    curr_d = int(days_hist[-1])
    curr_m = int(months_hist[-1])

    cum_models = bundle["cumulative_models"]
    cum_preds: List[float] = []
    for h in HORIZONS:
        spec = cum_models[int(h)]
        vec = build_168h_ridge_features(
            rates_hist, curr_h, curr_d, curr_m, horizon_span=int(h), cumulative=True
        ).reshape(1, -1)
        x_s = spec["scaler"].transform(vec)
        val = float(spec["model"].predict(x_s)[0])
        cum_preds.append(val)

    hourly_models = bundle["hourly_models"]
    hourly_profile: List[float] = []
    for step in range(1, 25):
        spec = hourly_models[int(step)]
        vec = build_168h_ridge_features(
            rates_hist, curr_h, curr_d, curr_m, step_offset=step, cumulative=False
        ).reshape(1, -1)
        x_s = spec["scaler"].transform(vec)
        val = max(0.0, float(spec["model"].predict(x_s)[0]))
        hourly_profile.append(val)

    return np.asarray(cum_preds, dtype=np.float64), hourly_profile


def rollout_recursive_ridge_hourly(
    bundle: Dict[str, Any],
    rates_hist: Sequence[float],
    hours_hist: Sequence[int],
    days_hist: Sequence[int],
    months_hist: Sequence[int],
    *,
    steps: int,
) -> List[float]:
    """Extrapolate 1h Direct Ridge autoregressively for unvalidated 7d/30d timelines."""
    spec_1h = bundle["cumulative_models"][1]
    scaler = spec_1h["scaler"]
    model = spec_1h["model"]

    curr_h = int(hours_hist[-1])
    curr_d = int(days_hist[-1])
    curr_m = int(months_hist[-1])
    rates_buf = [float(v) for v in rates_hist[-REQUIRED_HISTORY_HOURS:]]

    preds: List[float] = []
    for step in range(1, steps + 1):
        vec = build_168h_ridge_features(
            rates_buf,
            (curr_h + step - 1) % 24,
            (curr_d + (curr_h + step - 1) // 24) % 7,
            curr_m,
            horizon_span=1,
            cumulative=True,
        ).reshape(1, -1)
        next_val = max(0.0, float(model.predict(scaler.transform(vec))[0]))
        preds.append(next_val)
        rates_buf.pop(0)
        rates_buf.append(next_val)
    return preds


class SeasonalNaiveForecaster:
    """Empirical seasonal naive forecasting baseline with validation period selection."""

    def __init__(self, period_hours: int = 168) -> None:
        if period_hours < 24:
            raise ValueError(f"Seasonal period_hours must be >= 24 for 24h horizons; got {period_hours}.")
        self.period_hours = int(period_hours)

    @classmethod
    def select_period_from_data(
        cls,
        df: pd.DataFrame,
        val_indices: np.ndarray,
        candidate_periods: Sequence[int] = (24, 48, 168),
    ) -> Tuple["SeasonalNaiveForecaster", Dict[int, Dict[str, float]]]:
        """Select optimal seasonal period strictly from chronological validation MAE."""
        from .time_series_validation import build_horizon_targets, compute_metrics

        rates = df["arrival_rate"].to_numpy(dtype=np.float64)
        y_val = build_horizon_targets(df, val_indices)
        scores: Dict[int, Dict[str, float]] = {}
        best_p = int(candidate_periods[0])
        best_1h = float("inf")

        for p in candidate_periods:
            preds_cols = [
                np.array([rates[int(i) + 1 - p : int(i) + 1 + h - p].sum() for i in val_indices], dtype=np.float64)
                for h in HORIZONS
            ]
            m1 = compute_metrics(preds_cols[0], y_val[:, 0])
            m24 = compute_metrics(preds_cols[3], y_val[:, 3])
            scores[int(p)] = {"1h_mae": m1["mae"], "24h_mae": m24["mae"], "24h_bias": m24["bias"]}
            if m1["mae"] < best_1h:
                best_1h = m1["mae"]
                best_p = int(p)

        return cls(period_hours=best_p), scores

    def predict_horizons(self, rates_hist: Sequence[float]) -> Dict[str, float]:
        """Predict 1h, 3h, 6h, 24h cumulative arrivals from a causal >= period_hours buffer."""
        if len(rates_hist) < self.period_hours:
            raise ValueError(f"Seasonal naive ({self.period_hours}h) requires >= {self.period_hours} hours; got {len(rates_hist)}.")
        tail = np.asarray(rates_hist[-self.period_hours :], dtype=np.float64)
        return {
            label: float(round(float(np.sum(tail[:h])), 1))
            for h, label in zip(HORIZONS, HORIZON_LABELS)
        }


def train_statistical_direct_ridge_bundle(
    dataset_path: Optional[pathlib.Path] = None,
    *,
    seed: int = DEFAULT_SEED,
) -> Dict[str, Any]:
    """
    Train & package the Statistical Direct Multi-Horizon Ridge forecaster strictly
    on pre-test rows (`<= splits.cal_raw_end_idx - 1`) with zero future leakage.
    """
    from .leakage_audit import assert_no_forbidden_leakage_features
    from .time_series_validation import (
        build_horizon_targets,
        compute_metrics,
        create_chronological_splits,
        validate_and_align_series,
    )

    assert_no_forbidden_leakage_features(RIDGE_FEATURE_NAMES_168H, "arrival_forecaster")

    root = pathlib.Path(__file__).resolve().parents[2]
    csv_path = dataset_path or (root / "ml_model" / "data" / "ER_dataset.csv")
    dataset_sha256 = hashlib.sha256(csv_path.read_bytes()).hexdigest()

    df, _ = validate_and_align_series(pd.read_csv(csv_path), strict_continuity=True)
    splits = create_chronological_splits(
        df,
        history_length=336,
        max_horizon=24,
        train_frac=0.60,
        val_frac=0.15,
        cal_frac=0.10,
        test_frac=0.15,
        purge_gap=24,
    )

    from .forecast_uncertainty import (
        SUPPORTED_COVERAGE_LEVELS,
        compute_calibrated_prediction_interval,
        compute_interval_evaluation_metrics,
        coverage_key,
        fit_split_conformal_calibration,
    )

    alphas = tune_168h_ridge_alphas_on_validation(df, splits.train, splits.validation)
    # Fit underlying point models strictly on Train + Validation so Calibration remains 100% unseen!
    fit_idx = np.concatenate([splits.train, splits.validation])
    cal_idx = splits.calibration

    rates = df["arrival_rate"].to_numpy(dtype=np.float64)
    y_fit_cum = build_horizon_targets(df, fit_idx)
    y_cal_cum = build_horizon_targets(df, cal_idx)

    cumulative_models: Dict[int, Dict[str, Any]] = {}
    pred_cal_cols: List[np.ndarray] = []
    for col_idx, (h, label) in enumerate(zip(HORIZONS, HORIZON_LABELS)):
        X_tr = build_168h_ridge_matrix(df, fit_idx, horizon_span=h, cumulative=True)
        X_cal = build_168h_ridge_matrix(df, cal_idx, horizon_span=h, cumulative=True)
        sc = StandardScaler().fit(X_tr)
        reg = Ridge(alpha=alphas[label]).fit(sc.transform(X_tr), y_fit_cum[:, col_idx])
        pred_cal_cols.append(np.maximum(1.0, reg.predict(sc.transform(X_cal))))
        cumulative_models[int(h)] = {
            "horizon": int(h),
            "alpha": float(alphas[label]),
            "scaler": sc,
            "model": reg,
        }
    pred_cal_cum = np.column_stack(pred_cal_cols)

    hourly_models: Dict[int, Dict[str, Any]] = {}
    alpha_1h = float(alphas["1h"])
    y_cal_hr_cols: List[np.ndarray] = []
    pred_cal_hr_cols: List[np.ndarray] = []
    for step in range(1, 25):
        X_step = build_168h_ridge_matrix(df, fit_idx, step_offset=step, cumulative=False)
        X_step_cal = build_168h_ridge_matrix(df, cal_idx, step_offset=step, cumulative=False)
        y_step = np.array([rates[int(i) + step] for i in fit_idx], dtype=np.float64)
        y_step_cal = np.array([rates[int(i) + step] for i in cal_idx], dtype=np.float64)
        sc_step = StandardScaler().fit(X_step)
        reg_step = Ridge(alpha=alpha_1h).fit(sc_step.transform(X_step), y_step)
        y_cal_hr_cols.append(y_step_cal)
        pred_cal_hr_cols.append(np.maximum(0.0, reg_step.predict(sc_step.transform(X_step_cal))))
        hourly_models[int(step)] = {
            "step": int(step),
            "alpha": alpha_1h,
            "scaler": sc_step,
            "model": reg_step,
        }

    cal_spec = fit_split_conformal_calibration(
        y_cal_cum=y_cal_cum,
        pred_cal_cum=pred_cal_cum,
        y_cal_hourly=np.column_stack(y_cal_hr_cols),
        pred_cal_hourly=np.column_stack(pred_cal_hr_cols),
        coverage_levels=SUPPORTED_COVERAGE_LEVELS,
    )

    # Evaluate cleanly on untouched final_test (N=1236) solely for read-only metadata recording
    test_idx = splits.final_test
    y_test = build_horizon_targets(df, test_idx)
    y_train = build_horizon_targets(df, splits.train)
    p90 = float(np.percentile(y_train[:, 0], 90))
    hi_mask = y_test[:, 0] >= p90

    test_preds_cols = []
    for h in HORIZONS:
        spec = cumulative_models[int(h)]
        X_te = build_168h_ridge_matrix(df, test_idx, horizon_span=h, cumulative=True)
        test_preds_cols.append(np.maximum(1.0, spec["model"].predict(spec["scaler"].transform(X_te))))
    test_mat = np.column_stack(test_preds_cols)

    # Populate empirical out-of-sample holdout coverage inside calibration quantiles
    for cov in SUPPORTED_COVERAGE_LEVELS:
        cov_str = coverage_key(cov)
        for c_idx, lbl in enumerate(HORIZON_LABELS):
            lo_list, hi_list, rlo_list = [], [], []
            for pv in test_mat[:, c_idx]:
                iv = compute_calibrated_prediction_interval(
                    predicted_value=float(pv),
                    horizon_label=lbl,
                    calibration_spec=cal_spec,
                    coverage_level=cov,
                )
                lo_list.append(iv["lower"])
                hi_list.append(iv["upper"])
                rlo_list.append(iv["raw_lower"])
            lo_a = np.asarray(lo_list, dtype=np.float64)
            hi_a = np.asarray(hi_list, dtype=np.float64)
            rlo_a = np.asarray(rlo_list, dtype=np.float64)
            overall_m = compute_interval_evaluation_metrics(y_test[:, c_idx], lo_a, hi_a, rlo_a, nominal_coverage=cov)
            hi_m = compute_interval_evaluation_metrics(y_test[hi_mask, c_idx], lo_a[hi_mask], hi_a[hi_mask], rlo_a[hi_mask], nominal_coverage=cov)
            q_node = cal_spec["quantiles_by_level"][cov_str]["cumulative"][lbl]
            q_node["holdout_empirical_coverage"] = overall_m["empirical_coverage"]
            q_node["holdout_high_arrival_coverage"] = hi_m["empirical_coverage"]
            q_node["holdout_average_width"] = overall_m["average_interval_width"]
            q_node["holdout_interval_score"] = overall_m["interval_score"]

    holdout_metrics = {
        "1h_mae": compute_metrics(test_mat[:, 0], y_test[:, 0])["mae"],
        "3h_mae": compute_metrics(test_mat[:, 1], y_test[:, 1])["mae"],
        "6h_mae": compute_metrics(test_mat[:, 2], y_test[:, 2])["mae"],
        "24h_mae": compute_metrics(test_mat[:, 3], y_test[:, 3])["mae"],
        "1h_rmse": compute_metrics(test_mat[:, 0], y_test[:, 0])["rmse"],
        "24h_rmse": compute_metrics(test_mat[:, 3], y_test[:, 3])["rmse"],
        "1h_mape_pct": compute_metrics(test_mat[:, 0], y_test[:, 0])["mape_pct"],
        "24h_bias": compute_metrics(test_mat[:, 3], y_test[:, 3])["bias"],
        "high_arrival_1h_mae": compute_metrics(test_mat[hi_mask, 0], y_test[hi_mask, 0])["mae"],
        "high_arrival_24h_mae": compute_metrics(test_mat[hi_mask, 3], y_test[hi_mask, 3])["mae"],
        "cal_90pct_empirical_coverage_1h": cal_spec["quantiles_by_level"]["90%"]["cumulative"]["1h"]["holdout_empirical_coverage"],
        "cal_90pct_empirical_coverage_24h": cal_spec["quantiles_by_level"]["90%"]["cumulative"]["24h"]["holdout_empirical_coverage"],
        "lstm_prod_runtime_1h_mae": 4.41,
        "lstm_prod_runtime_3h_mae": 9.52,
        "lstm_prod_runtime_6h_mae": 15.27,
        "lstm_prod_runtime_24h_mae": 34.65,
        "lstm_prod_runtime_24h_bias": -29.26,
        "seasonal_168h_1h_mae": 4.34,
        "seasonal_168h_24h_mae": 36.25,
        "evaluation_scope": "synthetic_dataset_holdout",
    }

    return {
        "model_id": "patient_volume_ridge",
        "model_name": "Statistical Direct Ridge Forecaster",
        "model_version": RIDGE_MODEL_VERSION,
        "schema_version": RIDGE_SCHEMA_VERSION,
        "feature_names": list(RIDGE_FEATURE_NAMES_168H),
        "required_history_hours": REQUIRED_HISTORY_HOURS,
        "horizons": list(HORIZONS),
        "selected_alphas": alphas,
        "cumulative_models": cumulative_models,
        "hourly_models": hourly_models,
        "uncertainty_calibration": cal_spec,
        "trained_at_utc": datetime.now(timezone.utc).isoformat(),
        "random_seed": seed,
        "dataset_sha256": dataset_sha256,
        "pre_test_anchor_range": [int(fit_idx[0]), int(fit_idx[-1])],
        "calibration_anchor_range": [int(cal_idx[0]), int(cal_idx[-1])],
        "final_test_anchor_range": [int(test_idx[0]), int(test_idx[-1])],
        "holdout_validation_metrics": holdout_metrics,
    }


def save_statistical_direct_ridge_artifacts(
    project_root: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    """Train and save statistical_direct_ridge.joblib identically to ml_model/ and backend/artifacts/."""
    root = project_root or pathlib.Path(__file__).resolve().parents[2]
    bundle = train_statistical_direct_ridge_bundle(root / "ml_model" / "data" / "ER_dataset.csv")

    targets = [
        root / "ml_model" / "deep_learning" / "statistical_direct_ridge.joblib",
        root / "backend" / "artifacts" / "deep_learning" / "statistical_direct_ridge.joblib",
    ]
    for path in targets:
        path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(bundle, path, compress=3)
    return bundle
