"""
Standardized, Leak-Free Chronological & Walk-Forward Time-Series Validation Pipeline for ERFlow.

Provides:
- Timestamp continuity validation and missing-timestamp / irregular-gap protection
- Strictly chronological 4-way partitioning (`train`, `validation`, `calibration`, `final_test`)
  with configurable purge gaps >= max forecast horizon
- Expanding-window and rolling-window walk-forward validation generators
- Unified causal model evaluation interface (`StatisticalDirectRidgeRunner`, `PretrainedLSTMRunner`,
  `SeasonalNaiveRunner`, `PersistenceRunner`, `HistoricalHourDoWRunner`)
- Standardized metrics (MAE, RMSE, MAPE, sMAPE, Forecast Bias), non-overlapping sensitivity checks,
  and segmented evaluations (hour of day, day of week, peak/off-peak, high-arrival >= P90, low-arrival <= P10)
- Reproducible CLI entry point generating versioned evaluation reports

Usage:
    python -m backend.utils.time_series_validation --json-out ml_model/deep_learning/time_series_validation_report.json
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import pathlib
import random
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler

from .feature_engineering import LSTM_FEATURE_COLUMNS
from .lstm_evaluation import (
    DAY_NAMES,
    HORIZON_LABELS,
    HORIZONS,
    _build_statistical_features,
    batch_predict_lstm_direct,
    batch_predict_lstm_recursive,
    compute_metrics,
    load_lstm_checkpoint,
)

PIPELINE_VERSION = "1.0.0"
DEFAULT_SEED = 42
FEATURE_SCHEMA_VERSION = "ts-validation-v1.0"
STATISTICAL_FEATURE_NAMES: Tuple[str, ...] = (
    "lag_0", "lag_1", "lag_2", "lag_3", "lag_6", "lag_12", "lag_24", "lag_25", "lag_48", "lag_168",
    "roll_mean_3", "roll_mean_6", "roll_mean_24", "roll_mean_168", "roll_std_24",
    "causal_seas_sum_24", "causal_seas_sum_168",
    "hr_sin_1", "hr_cos_1", "hr_sin_2", "hr_cos_2",
    "dow_sin", "dow_cos", "mon_sin", "mon_cos",
)


class TimeSeriesLeakageError(RuntimeError):
    """Raised when a split, window, or preprocessing check detects temporal leakage."""


class MissingTimestampError(ValueError):
    """Raised when required hourly timestamps are missing, duplicated, or non-monotonic."""


@dataclass(frozen=True)
class TimestampValidationReport:
    """Summary of causal timestamp continuity & gap inspection."""

    row_count: int
    start_timestamp: str
    end_timestamp: str
    expected_freq_seconds: int
    missing_gaps_count: int
    missing_gap_timestamps: List[str]
    is_contiguous: bool


@dataclass(frozen=True)
class ChronologicalSplits:
    """Immutable 4-way chronological split indices with explicit purge gaps."""

    train: np.ndarray
    validation: np.ndarray
    calibration: np.ndarray
    final_test: np.ndarray
    history_length: int
    max_horizon: int
    purge_gap: int
    train_raw_end_idx: int
    val_raw_end_idx: int
    cal_raw_end_idx: int


@dataclass(frozen=True)
class WalkForwardFold:
    """Single expanding-window or rolling-window walk-forward split."""

    fold_id: int
    strategy: str
    train_start_idx: int
    train_end_idx: int
    eval_start_idx: int
    eval_end_idx: int
    purge_gap: int


def validate_and_align_series(
    df: pd.DataFrame,
    *,
    timestamp_col: str = "timestamp",
    target_col: str = "arrival_rate",
    expected_freq_seconds: int = 3600,
    strict_continuity: bool = True,
) -> Tuple[pd.DataFrame, TimestampValidationReport]:
    """
    Validate chronological ordering, uniqueness, finite targets, and hourly continuity.

    Never fills gaps across missing timestamps using future observations (`bfill`).
    """
    if timestamp_col not in df.columns:
        raise MissingTimestampError(f"Missing required timestamp column '{timestamp_col}'.")
    if target_col not in df.columns:
        raise ValueError(f"Missing required target column '{target_col}'.")
    if len(df) == 0:
        raise MissingTimestampError("Time-series dataset is empty.")

    work = df.copy().reset_index(drop=True)
    parsed_ts = pd.to_datetime(work[timestamp_col], errors="coerce")
    if parsed_ts.isna().any():
        bad_count = int(parsed_ts.isna().sum())
        raise MissingTimestampError(f"Detected {bad_count} unparseable or null timestamp value(s).")

    if not parsed_ts.is_monotonic_increasing:
        raise MissingTimestampError("Timestamps are not monotonically non-decreasing (chronological order violated).")
    if parsed_ts.duplicated().any():
        dup_count = int(parsed_ts.duplicated().sum())
        raise MissingTimestampError(f"Detected {dup_count} duplicate timestamp(s).")

    rates = pd.to_numeric(work[target_col], errors="coerce").to_numpy(dtype=np.float64)
    if not np.all(np.isfinite(rates)) or np.any(rates < 0.0):
        raise ValueError(f"Target column '{target_col}' contains non-finite or negative values.")

    diffs = parsed_ts.diff().dt.total_seconds().iloc[1:]
    gap_mask = (diffs - float(expected_freq_seconds)).abs() > 1e-3
    gap_positions = list(np.where(gap_mask.to_numpy())[0] + 1)
    gap_timestamps = [str(parsed_ts.iloc[pos]) for pos in gap_positions]

    if gap_positions and strict_continuity:
        raise MissingTimestampError(
            f"Detected {len(gap_positions)} missing hourly timestamp gap(s), first at {gap_timestamps[0]}."
        )

    # Mark contiguous causal run IDs so sliding windows in tolerant mode never cross a gap
    run_ids = np.zeros(len(work), dtype=np.int64)
    for pos in gap_positions:
        run_ids[pos:] += 1
    work["_ts_parsed"] = parsed_ts
    work["_contiguous_run_id"] = run_ids

    report = TimestampValidationReport(
        row_count=int(len(work)),
        start_timestamp=str(parsed_ts.iloc[0]),
        end_timestamp=str(parsed_ts.iloc[-1]),
        expected_freq_seconds=int(expected_freq_seconds),
        missing_gaps_count=int(len(gap_positions)),
        missing_gap_timestamps=gap_timestamps[:25],
        is_contiguous=(len(gap_positions) == 0),
    )
    return work, report


def _valid_causal_anchors(
    df: pd.DataFrame,
    start_idx: int,
    end_idx_exclusive: int,
    *,
    history_length: int,
    max_horizon: int,
) -> np.ndarray:
    """
    Return sorted anchor indices `i` in [start_idx, end_idx_exclusive) where BOTH
    [i - history_length + 1 .. i] and [i + 1 .. i + max_horizon] remain strictly inside
    the dataset and share a single contiguous hourly run without missing-timestamp gaps.
    """
    n = len(df)
    lo = max(start_idx, history_length - 1)
    hi = min(end_idx_exclusive, n - max_horizon)
    if lo >= hi:
        return np.array([], dtype=np.int64)

    if "_contiguous_run_id" not in df.columns:
        return np.arange(lo, hi, dtype=np.int64)

    runs = df["_contiguous_run_id"].to_numpy()
    valid = [
        i
        for i in range(lo, hi)
        if runs[i - history_length + 1] == runs[i + max_horizon]
    ]
    return np.asarray(valid, dtype=np.int64)


def create_chronological_splits(
    df: pd.DataFrame,
    *,
    history_length: int = 168,
    max_horizon: int = 24,
    train_frac: float = 0.60,
    val_frac: float = 0.15,
    cal_frac: float = 0.10,
    test_frac: float = 0.15,
    purge_gap: Optional[int] = None,
) -> ChronologicalSplits:
    """
    Partition chronological observations into Train -> Validation -> Calibration -> Final Test
    with mandatory purge gaps >= max_horizon between partitions so future targets never leak
    across consecutive splits.
    """
    total_frac = train_frac + val_frac + cal_frac + test_frac
    if not np.isclose(total_frac, 1.0, atol=1e-6):
        raise ValueError(f"Split fractions must sum to 1.0, got {total_frac:.4f}.")
    for name, fval in (("train", train_frac), ("val", val_frac), ("cal", cal_frac), ("test", test_frac)):
        if fval < 0.0:
            raise ValueError(f"Split fraction '{name}' cannot be negative.")
    if train_frac <= 0.0 or test_frac <= 0.0:
        raise ValueError("Train and final_test fractions must be strictly positive.")

    eff_purge = int(purge_gap) if purge_gap is not None else int(max_horizon)
    if eff_purge < max_horizon:
        raise TimeSeriesLeakageError(
            f"purge_gap ({eff_purge}) must be >= max_horizon ({max_horizon}) to prevent target overlap."
        )

    n = len(df)
    usable_start = history_length - 1
    usable_end = n - max_horizon
    usable_len = usable_end - usable_start
    if usable_len < 4 * max_horizon + 3 * eff_purge:
        raise ValueError(f"Dataset too short ({n} rows) for history={history_length}, max_horizon={max_horizon}, purge={eff_purge}.")

    # Allocate raw chronological boundary cutoffs over usable index range
    tr_len = int(round(usable_len * train_frac))
    va_len = int(round(usable_len * val_frac))
    ca_len = int(round(usable_len * cal_frac))

    train_end = usable_start + tr_len
    val_start = train_end + eff_purge
    val_end = val_start + max(0, va_len - eff_purge)
    cal_start = val_end + (eff_purge if va_len > 0 else 0)
    cal_end = cal_start + max(0, ca_len - eff_purge) if ca_len > 0 else cal_start
    test_start = cal_end + (eff_purge if ca_len > 0 or va_len > 0 else 0)
    test_end = usable_end

    train_idx = _valid_causal_anchors(df, usable_start, train_end, history_length=history_length, max_horizon=max_horizon)
    val_idx = _valid_causal_anchors(df, val_start, val_end, history_length=history_length, max_horizon=max_horizon) if va_len > 0 else np.array([], dtype=np.int64)
    cal_idx = _valid_causal_anchors(df, cal_start, cal_end, history_length=history_length, max_horizon=max_horizon) if ca_len > 0 else np.array([], dtype=np.int64)
    test_idx = _valid_causal_anchors(df, test_start, test_end, history_length=history_length, max_horizon=max_horizon)

    splits = ChronologicalSplits(
        train=train_idx,
        validation=val_idx,
        calibration=cal_idx,
        final_test=test_idx,
        history_length=history_length,
        max_horizon=max_horizon,
        purge_gap=eff_purge,
        train_raw_end_idx=train_end,
        val_raw_end_idx=val_end,
        cal_raw_end_idx=cal_end,
    )
    verify_no_split_leakage(splits)
    return splits


def verify_no_split_leakage(splits: ChronologicalSplits) -> None:
    """Assert zero chronological inversion and zero target-horizon overlap across all non-empty splits."""
    ordered = [
        ("train", splits.train),
        ("validation", splits.validation),
        ("calibration", splits.calibration),
        ("final_test", splits.final_test),
    ]
    non_empty = [(name, arr) for name, arr in ordered if len(arr) > 0]
    for k in range(len(non_empty) - 1):
        prev_name, prev_arr = non_empty[k]
        next_name, next_arr = non_empty[k + 1]
        if np.any(np.diff(prev_arr) <= 0) or np.any(np.diff(next_arr) <= 0):
            raise TimeSeriesLeakageError(f"Non-monotonic anchor indices detected in '{prev_name}' or '{next_name}'.")
        max_prev_target = int(prev_arr[-1]) + splits.max_horizon
        min_next_anchor = int(next_arr[0])
        if max_prev_target >= min_next_anchor:
            raise TimeSeriesLeakageError(
                f"Target leakage between '{prev_name}' and '{next_name}': "
                f"max({prev_name}_target)={max_prev_target} >= min({next_name}_anchor)={min_next_anchor}."
            )


def generate_walk_forward_folds(
    df: pd.DataFrame,
    *,
    strategy: str = "expanding",
    history_length: int = 168,
    max_horizon: int = 24,
    initial_train_size: int = 4000,
    eval_window_size: int = 720,
    step_size: int = 720,
    rolling_train_size: Optional[int] = None,
    purge_gap: Optional[int] = None,
    max_eval_end_idx: Optional[int] = None,
) -> List[WalkForwardFold]:
    """
    Generate expanding-window or rolling-window walk-forward folds strictly respecting
    purge_gap >= max_horizon and never peering past `max_eval_end_idx`.
    """
    if strategy not in {"expanding", "rolling"}:
        raise ValueError(f"Unsupported walk-forward strategy '{strategy}'; expected 'expanding' or 'rolling'.")
    eff_purge = int(purge_gap) if purge_gap is not None else int(max_horizon)
    if eff_purge < max_horizon:
        raise TimeSeriesLeakageError(f"Walk-forward purge_gap ({eff_purge}) must be >= max_horizon ({max_horizon}).")

    n = len(df)
    upper_bound = min(int(max_eval_end_idx) if max_eval_end_idx is not None else n, n - max_horizon)
    usable_start = history_length - 1
    win_train = rolling_train_size or initial_train_size

    folds: List[WalkForwardFold] = []
    fold_id = 0
    curr_train_end = usable_start + initial_train_size

    while True:
        eval_start = curr_train_end + eff_purge
        eval_end = min(eval_start + eval_window_size, upper_bound)
        if eval_start >= upper_bound or (eval_end - eval_start) < max_horizon:
            break

        train_start = usable_start if strategy == "expanding" else max(usable_start, curr_train_end - win_train)
        if curr_train_end - train_start < max_horizon:
            break

        # Strict invariant: max target touched in training (curr_train_end - 1 + max_horizon) < eval_start
        if (curr_train_end - 1 + max_horizon) >= eval_start:
            raise TimeSeriesLeakageError("Walk-forward fold violates target causality boundary.")

        folds.append(
            WalkForwardFold(
                fold_id=fold_id,
                strategy=strategy,
                train_start_idx=int(train_start),
                train_end_idx=int(curr_train_end),
                eval_start_idx=int(eval_start),
                eval_end_idx=int(eval_end),
                purge_gap=eff_purge,
            )
        )
        fold_id += 1
        curr_train_end += step_size
        if eval_end >= upper_bound:
            break

    return folds


def build_horizon_targets(
    df: pd.DataFrame,
    anchor_indices: np.ndarray,
    horizons: Sequence[int] = HORIZONS,
) -> np.ndarray:
    """Compute ground-truth cumulative arrivals sum(r[i+1 .. i+h]) aligned to each anchor index i."""
    rates = df["arrival_rate"].astype(float).to_numpy()
    return np.column_stack([
        np.array([float(np.sum(rates[int(i) + 1 : int(i) + 1 + h])) for i in anchor_indices], dtype=np.float64)
        for h in horizons
    ])


def compute_segmented_metrics(
    df: pd.DataFrame,
    anchor_indices: np.ndarray,
    preds: np.ndarray,
    y_true: np.ndarray,
    *,
    low_threshold_1h: Optional[float] = None,
    high_threshold_1h: Optional[float] = None,
    disjoint_step: int = 24,
) -> Dict[str, Any]:
    """
    Compute standardized multi-horizon metrics plus non-overlapping 24h check and segmented slices
    (Hour of Day, Day of Week, Peak vs Off-Peak, High-Arrival >= P90, Low-Arrival <= P10).
    """
    horizons_out: Dict[str, Any] = {}
    for col_idx, label in enumerate(HORIZON_LABELS):
        m = compute_metrics(preds[:, col_idx], y_true[:, col_idx])
        m["sample_count"] = int(len(anchor_indices))
        horizons_out[label] = m

    disjoint_mask = np.arange(len(anchor_indices)) % disjoint_step == 0
    disjoint_24h = compute_metrics(preds[disjoint_mask, 3], y_true[disjoint_mask, 3]) if np.any(disjoint_mask) else {}

    target_hours = df["hour_of_day"].to_numpy()[anchor_indices + 1]
    target_dows = df["day_of_week"].to_numpy()[anchor_indices + 1]
    actual_1h = y_true[:, 0]

    p90 = float(high_threshold_1h) if high_threshold_1h is not None else float(np.percentile(actual_1h, 90))
    p10 = float(low_threshold_1h) if low_threshold_1h is not None else float(np.percentile(actual_1h, 10))
    high_mask = actual_1h >= p90
    low_mask = actual_1h <= p10
    normal_mask = (~high_mask) & (~low_mask)

    by_hour: Dict[str, Dict[str, Any]] = {}
    for hr in range(24):
        mask = target_hours == hr
        if np.any(mask):
            by_hour[f"{hr:02d}:00"] = {
                "1h_mae": compute_metrics(preds[mask, 0], y_true[mask, 0])["mae"],
                "24h_mae": compute_metrics(preds[mask, 3], y_true[mask, 3])["mae"],
                "count": int(np.sum(mask)),
            }

    by_dow: Dict[str, Dict[str, Any]] = {}
    for d_idx, d_name in enumerate(DAY_NAMES):
        mask = target_dows == d_idx
        if np.any(mask):
            by_dow[d_name] = {
                "1h_mae": compute_metrics(preds[mask, 0], y_true[mask, 0])["mae"],
                "24h_mae": compute_metrics(preds[mask, 3], y_true[mask, 3])["mae"],
                "count": int(np.sum(mask)),
            }

    peak_mask = (target_hours >= 8) & (target_hours <= 21)
    offpeak_mask = ~peak_mask

    def _safe_slice(mask: np.ndarray) -> Dict[str, Any]:
        if not np.any(mask):
            return {"count": 0, "1h": None, "24h": None}
        return {
            "count": int(np.sum(mask)),
            "1h": compute_metrics(preds[mask, 0], y_true[mask, 0]),
            "24h": compute_metrics(preds[mask, 3], y_true[mask, 3]),
        }

    return {
        "horizons": horizons_out,
        "non_overlapping_24h": {
            "windows": int(np.sum(disjoint_mask)),
            **disjoint_24h,
        },
        "slices": {
            "by_hour_of_day": by_hour,
            "by_day_of_week": by_dow,
            "peak_vs_offpeak": {
                "peak_08_21": _safe_slice(peak_mask),
                "offpeak_22_07": _safe_slice(offpeak_mask),
            },
            "arrival_regimes": {
                "threshold_source": "training_split_quantiles" if (high_threshold_1h is not None and low_threshold_1h is not None) else "eval_quantiles",
                "high_arrival_p90_threshold": round(p90, 2),
                "low_arrival_p10_threshold": round(p10, 2),
                "high_arrival_ge_p90": _safe_slice(high_mask),
                "low_arrival_le_p10": _safe_slice(low_mask),
                "normal_band": _safe_slice(normal_mask),
            },
        },
    }


def _build_lstm_causal_feature_table(
    df: pd.DataFrame,
    *,
    shift_rolling: bool = False,
) -> pd.DataFrame:
    """
    Build the 17-column LSTM feature table strictly causally without any future `.bfill()` leakage.
    Warmup NaNs at the very beginning (`0..167`) remain isolated before any valid anchor (>= 168).
    """
    s = df["arrival_rate"].astype(float)
    fdf = pd.DataFrame(index=df.index)
    fdf["arrival_rate"] = s
    for lag in (1, 3, 6, 12, 24, 168):
        fdf[f"arrival_lag_{lag}"] = s.shift(lag)

    base_s = s.shift(1) if shift_rolling else s
    fdf["arrival_rolling_mean_3h"] = base_s.rolling(3, min_periods=1).mean()
    fdf["arrival_rolling_mean_6h"] = base_s.rolling(6, min_periods=1).mean()
    fdf["arrival_rolling_mean_24h"] = base_s.rolling(24, min_periods=1).mean()
    fdf["arrival_rolling_std_24h"] = base_s.rolling(24, min_periods=2).std().fillna(0.0)

    fdf["hour_sin"] = np.sin(2.0 * np.pi * df["hour_of_day"].astype(float) / 24.0)
    fdf["hour_cos"] = np.cos(2.0 * np.pi * df["hour_of_day"].astype(float) / 24.0)
    fdf["day_sin"] = np.sin(2.0 * np.pi * df["day_of_week"].astype(float) / 7.0)
    fdf["day_cos"] = np.cos(2.0 * np.pi * df["day_of_week"].astype(float) / 7.0)
    fdf["month_sin"] = np.sin(2.0 * np.pi * df["month"].astype(float) / 12.0)
    fdf["month_cos"] = np.cos(2.0 * np.pi * df["month"].astype(float) / 12.0)
    return fdf[LSTM_FEATURE_COLUMNS]


def fit_statistical_ridge_models(
    df: pd.DataFrame,
    train_indices: np.ndarray,
    *,
    alphas_by_horizon: Dict[str, float],
    feature_select_corr_min: Optional[float] = None,
) -> Dict[str, Dict[str, Any]]:
    """
    Fit causal StandardScaler + feature mask + Ridge regressor strictly on `train_indices`
    for each horizon. Never accesses rows beyond `max(train_indices) + max_horizon`.
    """
    max_train_end = int(np.max(train_indices)) + max(HORIZONS) + 1
    df_fit = df.iloc[:max_train_end]
    s = df_fit["arrival_rate"].astype(float)
    fitted: Dict[str, Dict[str, Any]] = {}

    for h, label in zip(HORIZONS, HORIZON_LABELS):
        X_full = _build_statistical_features(df_fit, h)
        y_full = sum(s.shift(-k) for k in range(1, h + 1)).to_numpy(dtype=np.float64)

        X_tr_raw = X_full[train_indices]
        y_tr = y_full[train_indices]

        # Optional training-only feature selection guard (correlation on training rows only)
        if feature_select_corr_min is not None and feature_select_corr_min > 0.0:
            y_centered = y_tr - np.mean(y_tr)
            y_norm = np.sqrt(np.sum(y_centered ** 2)) + 1e-12
            keep_mask = []
            for c_idx in range(X_tr_raw.shape[1]):
                col = X_tr_raw[:, c_idx]
                c_centered = col - np.mean(col)
                c_norm = np.sqrt(np.sum(c_centered ** 2)) + 1e-12
                corr = abs(float(np.sum(c_centered * y_centered) / (c_norm * y_norm)))
                keep_mask.append(corr >= feature_select_corr_min)
            col_mask = np.asarray(keep_mask, dtype=bool)
            if not np.any(col_mask):
                col_mask = np.ones(X_tr_raw.shape[1], dtype=bool)
        else:
            col_mask = np.ones(X_tr_raw.shape[1], dtype=bool)

        scaler = StandardScaler()
        X_tr_scaled = scaler.fit_transform(X_tr_raw[:, col_mask])
        alpha = float(alphas_by_horizon.get(label, 100.0))
        reg = Ridge(alpha=alpha).fit(X_tr_scaled, y_tr)

        fitted[label] = {
            "horizon": h,
            "scaler": scaler,
            "model": reg,
            "alpha": alpha,
            "feature_mask": col_mask,
        }
    return fitted


def predict_statistical_ridge_models(
    df: pd.DataFrame,
    fitted: Dict[str, Dict[str, Any]],
    eval_indices: np.ndarray,
) -> np.ndarray:
    """Predict across all 4 horizons on `eval_indices` using training-fitted scalers & masks."""
    df_causal = df.iloc[: int(np.max(eval_indices)) + 1]
    cols: List[np.ndarray] = []
    for h, label in zip(HORIZONS, HORIZON_LABELS):
        bundle = fitted[label]
        X_full = _build_statistical_features(df_causal, h)
        X_ev = X_full[eval_indices][:, bundle["feature_mask"]]
        X_ev_scaled = bundle["scaler"].transform(X_ev)
        pred = np.maximum(1.0, bundle["model"].predict(X_ev_scaled))
        cols.append(pred)
    return np.column_stack(cols)


def tune_ridge_alphas_on_validation(
    df: pd.DataFrame,
    train_indices: np.ndarray,
    val_indices: np.ndarray,
    *,
    alpha_grid: Sequence[float] = (1.0, 10.0, 50.0, 100.0, 300.0, 1000.0),
) -> Dict[str, float]:
    """Select Ridge alpha per horizon strictly on chronological validation split (never final_test)."""
    y_val = build_horizon_targets(df, val_indices)
    selected: Dict[str, float] = {}
    for col_idx, label in enumerate(HORIZON_LABELS):
        best_alpha = float(alpha_grid[0])
        best_mae = float("inf")
        for alpha in alpha_grid:
            fitted = fit_statistical_ridge_models(
                df,
                train_indices,
                alphas_by_horizon={lbl: float(alpha) for lbl in HORIZON_LABELS},
            )
            preds_val = predict_statistical_ridge_models(df, fitted, val_indices)
            mae = float(np.mean(np.abs(preds_val[:, col_idx] - y_val[:, col_idx])))
            if mae < best_mae:
                best_mae = mae
                best_alpha = float(alpha)
        selected[label] = best_alpha
    return selected


def predict_baselines(
    df: pd.DataFrame,
    train_end_idx_exclusive: int,
    eval_indices: np.ndarray,
) -> Dict[str, np.ndarray]:
    """Evaluate all causal forecasting baselines on identical `eval_indices`."""
    rates = df["arrival_rate"].astype(float).to_numpy()
    hrs = df["hour_of_day"].to_numpy()
    dows = df["day_of_week"].to_numpy()

    persistence = np.column_stack([
        np.array([h * rates[int(i)] for i in eval_indices], dtype=np.float64)
        for h in HORIZONS
    ])
    seasonal_24h = np.column_stack([
        np.array([rates[int(i) + 1 - 24 : int(i) + 1 + h - 24].sum() for i in eval_indices], dtype=np.float64)
        for h in HORIZONS
    ])
    seasonal_168h = np.column_stack([
        np.array([rates[int(i) + 1 - 168 : int(i) + 1 + h - 168].sum() for i in eval_indices], dtype=np.float64)
        for h in HORIZONS
    ])

    # Historical hour x day-of-week average strictly fitted on df.iloc[:train_end_idx_exclusive]
    train_df = df.iloc[:train_end_idx_exclusive]
    global_mean = float(train_df["arrival_rate"].mean())
    hr_dow_map = train_df.groupby(["hour_of_day", "day_of_week"])["arrival_rate"].mean().to_dict()
    hist_hr_dow = np.column_stack([
        np.array([
            sum(hr_dow_map.get((int(hrs[int(i) + k]), int(dows[int(i) + k])), global_mean) for k in range(1, h + 1))
            for i in eval_indices
        ], dtype=np.float64)
        for h in HORIZONS
    ])

    return {
        "baseline_persistence": persistence,
        "baseline_seasonal_naive_24h": seasonal_24h,
        "baseline_seasonal_naive_168h": seasonal_168h,
        "baseline_historical_hour_dow_avg": hist_hr_dow,
    }


def predict_lstm_variants(
    df: pd.DataFrame,
    eval_indices: np.ndarray,
    checkpoint_dir: pathlib.Path,
    *,
    loaded_bundle: Optional[Tuple[Any, Any, Any]] = None,
    include_recursive: bool = True,
) -> Dict[str, np.ndarray]:
    """
    Evaluate the persisted LSTM checkpoint on `eval_indices` under both production runtime
    alignment (`end_offset=0`, unshifted rolling) and original training alignment (`end_offset=-1`,
    shifted rolling), using zero future-leaking `ffill()` only within causal history windows.
    """
    model, fs, ts = loaded_bundle if loaded_bundle is not None else load_lstm_checkpoint(checkpoint_dir)
    # Strictly bound input DataFrame to <= max(eval_indices) so future rows are never touched.
    df_causal = df.iloc[: int(np.max(eval_indices)) + 1]
    fdf_prod = _build_lstm_causal_feature_table(df_causal, shift_rolling=False)
    fdf_train = _build_lstm_causal_feature_table(df_causal, shift_rolling=True)

    min_anchor = int(np.min(eval_indices))
    if min_anchor < 336:
        raise TimeSeriesLeakageError(
            f"LSTM feature table requires lag_168 + 168 seq window (anchor >= 336) for NaN-free causal scaling; got {min_anchor}."
        )

    out: Dict[str, np.ndarray] = {
        "lstm_prod_runtime": batch_predict_lstm_direct(model, fs, ts, fdf_prod, eval_indices, end_offset=0),
        "lstm_train_aligned": batch_predict_lstm_direct(model, fs, ts, fdf_train, eval_indices, end_offset=-1),
    }
    if include_recursive:
        out["lstm_recursive_prod"] = batch_predict_lstm_recursive(
            model, fs, ts, df_causal, eval_indices, end_offset=0, shift_rolling=False
        )
    return out


def _precompute_lstm_lookup(
    df: pd.DataFrame,
    folds_lists: Sequence[List[WalkForwardFold]],
    checkpoint_dir: pathlib.Path,
    *,
    loaded_bundle: Tuple[Any, Any, Any],
    include_recursive: bool = False,
) -> Dict[str, Tuple[np.ndarray, np.ndarray]]:
    """
    Precompute frozen-checkpoint causal LSTM predictions once across unique walk-forward indices,
    strictly bounded by `max(unique_idx) + 1` so future splits (e.g. final_test) are never loaded.
    Returns mapping {model_name: (sorted_unique_indices, prediction_matrix)}.
    """
    idx_parts = [
        np.arange(fold.eval_start_idx, fold.eval_end_idx, dtype=np.int64)
        for folds in folds_lists
        for fold in folds
    ]
    if not idx_parts:
        return {}
    unique_idx = np.unique(np.concatenate(idx_parts))
    preds = predict_lstm_variants(
        df,
        unique_idx,
        checkpoint_dir,
        loaded_bundle=loaded_bundle,
        include_recursive=include_recursive,
    )
    return {name: (unique_idx, mat) for name, mat in preds.items()}


def evaluate_walk_forward(
    df: pd.DataFrame,
    folds: List[WalkForwardFold],
    *,
    ridge_alphas: Dict[str, float],
    checkpoint_dir: pathlib.Path,
    high_threshold_1h: Optional[float] = None,
    low_threshold_1h: Optional[float] = None,
    loaded_lstm_bundle: Optional[Tuple[Any, Any, Any]] = None,
    include_recursive: bool = False,
    precomputed_lstm_lookup: Optional[Dict[str, Tuple[np.ndarray, np.ndarray]]] = None,
) -> Dict[str, Any]:
    """
    Execute leak-free expanding/rolling walk-forward validation across Statistical Direct Ridge,
    LSTM variants, and causal baselines on identical per-fold evaluation windows.
    """
    model_names_list = [
        "statistical_direct_ridge",
        "lstm_prod_runtime",
        "lstm_train_aligned",
    ]
    if include_recursive:
        model_names_list.append("lstm_recursive_prod")
    model_names_list.extend([
        "baseline_persistence",
        "baseline_seasonal_naive_24h",
        "baseline_seasonal_naive_168h",
        "baseline_historical_hour_dow_avg",
    ])
    model_names = tuple(model_names_list)

    bundle = loaded_lstm_bundle or load_lstm_checkpoint(checkpoint_dir)
    lstm_lookup = precomputed_lstm_lookup or _precompute_lstm_lookup(
        df, [folds], checkpoint_dir, loaded_bundle=bundle, include_recursive=include_recursive
    )

    oof_preds: Dict[str, List[np.ndarray]] = {m: [] for m in model_names}
    oof_indices: List[np.ndarray] = []
    fold_summaries: List[Dict[str, Any]] = []

    for fold in folds:
        train_idx = np.arange(fold.train_start_idx, fold.train_end_idx, dtype=np.int64)
        eval_idx = np.arange(fold.eval_start_idx, fold.eval_end_idx, dtype=np.int64)
        y_fold = build_horizon_targets(df, eval_idx)

        ridge_bundle = fit_statistical_ridge_models(df, train_idx, alphas_by_horizon=ridge_alphas)
        fold_preds: Dict[str, np.ndarray] = {
            "statistical_direct_ridge": predict_statistical_ridge_models(df, ridge_bundle, eval_idx),
        }
        for lstm_name, (u_idx, u_mat) in lstm_lookup.items():
            pos = np.searchsorted(u_idx, eval_idx)
            fold_preds[lstm_name] = u_mat[pos]
        fold_preds.update(predict_baselines(df, fold.train_end_idx, eval_idx))

        oof_indices.append(eval_idx)
        per_model_fold: Dict[str, Any] = {}
        for m in model_names:
            oof_preds[m].append(fold_preds[m])
            per_model_fold[m] = {
                lbl: compute_metrics(fold_preds[m][:, c], y_fold[:, c])
                for c, lbl in enumerate(HORIZON_LABELS)
            }

        fold_summaries.append({
            "fold_id": fold.fold_id,
            "strategy": fold.strategy,
            "train_range": [fold.train_start_idx, fold.train_end_idx - 1],
            "eval_range": [fold.eval_start_idx, fold.eval_end_idx - 1],
            "train_start_timestamp": str(df["timestamp"].iloc[fold.train_start_idx]),
            "train_end_timestamp": str(df["timestamp"].iloc[fold.train_end_idx - 1]),
            "eval_start_timestamp": str(df["timestamp"].iloc[fold.eval_start_idx]),
            "eval_end_timestamp": str(df["timestamp"].iloc[fold.eval_end_idx - 1]),
            "eval_rows": int(len(eval_idx)),
            "models": per_model_fold,
        })

    all_eval_idx = np.concatenate(oof_indices)
    y_oof = build_horizon_targets(df, all_eval_idx)
    aggregated = {
        m: compute_segmented_metrics(
            df,
            all_eval_idx,
            np.vstack(oof_preds[m]),
            y_oof,
            low_threshold_1h=low_threshold_1h,
            high_threshold_1h=high_threshold_1h,
        )
        for m in model_names
    }

    return {
        "folds_count": len(folds),
        "total_out_of_fold_windows": int(len(all_eval_idx)),
        "folds": fold_summaries,
        "aggregated_out_of_fold": aggregated,
    }


def run_time_series_validation_pipeline(
    project_root: Optional[pathlib.Path] = None,
    *,
    seed: int = DEFAULT_SEED,
    include_recursive: bool = False,
) -> Dict[str, Any]:
    """
    Execute complete reproducible time-series validation:
    1. Timestamp continuity & SHA-256 dataset provenance check
    2. 4-way purged chronological split (Train -> Validation -> Calibration -> Final Test)
    3. Validation-only hyperparameter tuning & Calibration-only quantile interval calculation
    4. Expanding-window and rolling-window walk-forward validation prior to untouched final test
    5. Final untouched holdout test benchmark across all forecasting models & segments
    """
    random.seed(seed)
    np.random.seed(seed)

    root = project_root or pathlib.Path(__file__).resolve().parents[2]
    dataset_path = root / "ml_model" / "data" / "ER_dataset.csv"
    checkpoint_dir = root / "ml_model" / "deep_learning"

    raw_df = pd.read_csv(dataset_path)
    df, ts_report = validate_and_align_series(raw_df, strict_continuity=True)
    dataset_sha256 = hashlib.sha256(dataset_path.read_bytes()).hexdigest()

    # 4-way leak-free chronological split (60% Train, 15% Val, 10% Cal, 15% Test; purge_gap=24)
    splits = create_chronological_splits(
        df,
        history_length=336,  # guarantees lag_168 + 168 LSTM window with zero warmup NaNs
        max_horizon=24,
        train_frac=0.60,
        val_frac=0.15,
        cal_frac=0.10,
        test_frac=0.15,
        purge_gap=24,
    )

    # Compute P10 / P90 arrival regime thresholds strictly from training targets
    y_train = build_horizon_targets(df, splits.train)
    train_p10_1h = float(np.percentile(y_train[:, 0], 10))
    train_p90_1h = float(np.percentile(y_train[:, 0], 90))

    # Tune Statistical Direct Ridge strictly on chronological validation split
    selected_alphas = tune_ridge_alphas_on_validation(df, splits.train, splits.validation)

    # Calibration split: measure empirical residual quantiles (e.g. 90% conformal interval half-width) strictly on calibration split
    ridge_train_only = fit_statistical_ridge_models(df, splits.train, alphas_by_horizon=selected_alphas)
    cal_preds_ridge = predict_statistical_ridge_models(df, ridge_train_only, splits.calibration)
    y_cal = build_horizon_targets(df, splits.calibration)
    cal_abs_residuals = np.abs(y_cal - cal_preds_ridge)
    calibration_q90 = {
        lbl: round(float(np.quantile(cal_abs_residuals[:, c], 0.90)), 2)
        for c, lbl in enumerate(HORIZON_LABELS)
    }

    # Walk-forward evaluations bounded strictly prior to final_test start!
    pre_test_end_idx = int(splits.final_test[0])
    expanding_folds = generate_walk_forward_folds(
        df,
        strategy="expanding",
        history_length=336,
        max_horizon=24,
        initial_train_size=3600,
        eval_window_size=720,
        step_size=720,
        purge_gap=24,
        max_eval_end_idx=pre_test_end_idx,
    )
    rolling_folds = generate_walk_forward_folds(
        df,
        strategy="rolling",
        history_length=336,
        max_horizon=24,
        initial_train_size=2880,
        rolling_train_size=2880,
        eval_window_size=720,
        step_size=720,
        purge_gap=24,
        max_eval_end_idx=pre_test_end_idx,
    )

    lstm_bundle = load_lstm_checkpoint(checkpoint_dir)
    # Precompute frozen-checkpoint LSTM walk-forward predictions strictly on pre-test rows (< pre_test_end_idx)
    wf_lstm_lookup = _precompute_lstm_lookup(
        df.iloc[:pre_test_end_idx],
        [expanding_folds, rolling_folds],
        checkpoint_dir,
        loaded_bundle=lstm_bundle,
        include_recursive=include_recursive,
    )

    wf_expanding = evaluate_walk_forward(
        df,
        expanding_folds,
        ridge_alphas=selected_alphas,
        checkpoint_dir=checkpoint_dir,
        low_threshold_1h=train_p10_1h,
        high_threshold_1h=train_p90_1h,
        loaded_lstm_bundle=lstm_bundle,
        include_recursive=include_recursive,
        precomputed_lstm_lookup=wf_lstm_lookup,
    )
    wf_rolling = evaluate_walk_forward(
        df,
        rolling_folds,
        ridge_alphas=selected_alphas,
        checkpoint_dir=checkpoint_dir,
        low_threshold_1h=train_p10_1h,
        high_threshold_1h=train_p90_1h,
        loaded_lstm_bundle=lstm_bundle,
        include_recursive=include_recursive,
        precomputed_lstm_lookup=wf_lstm_lookup,
    )

    # Final untouched holdout test evaluation (refit Ridge strictly on pre-test rows <= splits.cal_raw_end_idx - 1)
    pre_test_train_idx = np.concatenate([splits.train, splits.validation, splits.calibration])
    ridge_final_fit = fit_statistical_ridge_models(df, pre_test_train_idx, alphas_by_horizon=selected_alphas)
    final_preds: Dict[str, np.ndarray] = {
        "statistical_direct_ridge": predict_statistical_ridge_models(df, ridge_final_fit, splits.final_test),
    }
    final_preds.update(
        predict_lstm_variants(
            df,
            splits.final_test,
            checkpoint_dir,
            loaded_bundle=lstm_bundle,
            include_recursive=include_recursive,
        )
    )
    final_preds.update(predict_baselines(df, splits.cal_raw_end_idx, splits.final_test))

    y_test = build_horizon_targets(df, splits.final_test)
    final_test_metrics = {
        name: compute_segmented_metrics(
            df,
            splits.final_test,
            preds,
            y_test,
            low_threshold_1h=train_p10_1h,
            high_threshold_1h=train_p90_1h,
        )
        for name, preds in final_preds.items()
    }

    def _split_meta(arr: np.ndarray) -> Dict[str, Any]:
        return {
            "rows": int(len(arr)),
            "start_idx": int(arr[0]),
            "end_idx": int(arr[-1]),
            "start_timestamp": str(df["timestamp"].iloc[arr[0]]),
            "end_timestamp": str(df["timestamp"].iloc[arr[-1]]),
            "max_target_timestamp": str(df["timestamp"].iloc[int(arr[-1]) + 24]),
        }

    return {
        "pipeline_version": PIPELINE_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "random_seed": seed,
        "dataset": {
            "path": "ml_model/data/ER_dataset.csv",
            "sha256": dataset_sha256,
            "provenance": "UNKNOWN / Empirically Synthetic (not real-world EHR data)",
            "total_rows": ts_report.row_count,
            "start_timestamp": ts_report.start_timestamp,
            "end_timestamp": ts_report.end_timestamp,
            "is_contiguous_hourly": ts_report.is_contiguous,
            "missing_gaps_count": ts_report.missing_gaps_count,
        },
        "feature_schemas": {
            "validation_schema_version": FEATURE_SCHEMA_VERSION,
            "lstm_features": list(LSTM_FEATURE_COLUMNS),
            "statistical_ridge_features": list(STATISTICAL_FEATURE_NAMES),
            "horizons_hours": list(HORIZONS),
            "purge_gap_hours": splits.purge_gap,
        },
        "splits": {
            "train": _split_meta(splits.train),
            "validation": _split_meta(splits.validation),
            "calibration": _split_meta(splits.calibration),
            "final_test": _split_meta(splits.final_test),
        },
        "tuning_and_calibration": {
            "ridge_selected_alphas_on_validation": selected_alphas,
            "calibration_90pct_abs_error_interval": calibration_q90,
            "training_arrival_p10_1h": round(train_p10_1h, 2),
            "training_arrival_p90_1h": round(train_p90_1h, 2),
        },
        "walk_forward_expanding": wf_expanding,
        "walk_forward_rolling": wf_rolling,
        "final_untouched_test": final_test_metrics,
        "limitations": [
            "Evaluation uses synthetic/unknown-origin ER_dataset.csv (8,760 hourly records); results do NOT establish clinical validity without real-world EHR validation.",
            "7d and 30d forecast horizons remain unvalidated recursive rollouts outside the 4-output [1h, 3h, 6h, 24h] benchmark.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="ERFlow Chronological & Walk-Forward Time-Series Validation")
    parser.add_argument(
        "--json-out",
        type=str,
        default="ml_model/deep_learning/time_series_validation_report.json",
        help="Output path for versioned JSON validation report.",
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="Deterministic seed (default: 42).")
    parser.add_argument(
        "--include-recursive",
        action="store_true",
        help="Also run 24-step autoregressive LSTM rollout (slower).",
    )
    args = parser.parse_args()

    report = run_time_series_validation_pipeline(seed=args.seed, include_recursive=args.include_recursive)
    out_path = pathlib.Path(args.json_out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(
        f"[ERFlow Time-Series Validation v{report['pipeline_version']}] "
        f"Untouched Final Test (N={report['splits']['final_test']['rows']}, purge={report['feature_schemas']['purge_gap_hours']}h):"
    )
    for model_name, data in report["final_untouched_test"].items():
        h = data["horizons"]
        print(
            f"  {model_name:34s} | "
            f"1h={h['1h']['mae']:5.2f} | 3h={h['3h']['mae']:5.2f} | "
            f"6h={h['6h']['mae']:5.2f} | 24h={h['24h']['mae']:5.2f} "
            f"(24h bias={h['24h']['bias']:+6.2f})"
        )


if __name__ == "__main__":
    main()
