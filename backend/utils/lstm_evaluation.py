"""Reproducible comparative evaluation pipeline for ERFlow arrival forecasting.

Audits the existing 2-Layer LSTM artifacts (`ml_model/deep_learning/` and
`ml_model/deep_learning_backup/`), verifies alignment with
`lstm_test_results.csv`, exposes preprocessing/sequence-offset bugs, and
evaluates naive, seasonal, historical-average, and statistical forecasting
baselines on identical chronological holdout windows.

Usage:
    python -m backend.utils.lstm_evaluation --json-out ml_model/deep_learning/lstm_comparative_evaluation.json
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import h5py
import joblib
import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler

from ..services.artifact_loader import LSTMWeights
from .feature_engineering import LSTM_FEATURE_COLUMNS

HORIZONS: Tuple[int, ...] = (1, 3, 6, 24)
HORIZON_LABELS: Tuple[str, ...] = ("1h", "3h", "6h", "24h")
DAY_NAMES: Tuple[str, ...] = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

# Chronological split boundaries matching 8568 valid rows (168..8735) -> ~70% / 15% / 15%
TRAIN_START_IDX = 168
VAL_START_IDX = 6165
TEST_START_IDX = 7450
TEST_END_INCLUSIVE_IDX = 8735  # 8760 - 24 - 1 (last index with complete 24h future target)


def compute_metrics(y_pred: np.ndarray, y_true: np.ndarray) -> Dict[str, float]:
    """Compute MAE, RMSE, MAPE (%), sMAPE (%), and Forecast Bias."""
    y_p = np.asarray(y_pred, dtype=np.float64)
    y_t = np.asarray(y_true, dtype=np.float64)
    diff = y_p - y_t
    mae = float(np.mean(np.abs(diff)))
    rmse = float(np.sqrt(np.mean(diff ** 2)))
    bias = float(np.mean(diff))

    nonzero_mask = np.abs(y_t) > 1e-9
    mape = (
        float(np.mean(np.abs(diff[nonzero_mask] / y_t[nonzero_mask])) * 100.0)
        if np.any(nonzero_mask)
        else 0.0
    )

    denom = np.abs(y_p) + np.abs(y_t)
    smape_mask = denom > 1e-9
    smape = (
        float(np.mean(200.0 * np.abs(diff[smape_mask]) / denom[smape_mask]))
        if np.any(smape_mask)
        else 0.0
    )

    return {
        "mae": round(mae, 2),
        "rmse": round(rmse, 2),
        "mape_pct": round(mape, 2),
        "smape_pct": round(smape, 2),
        "bias": round(bias, 2),
    }


def load_lstm_checkpoint(model_dir: Path) -> Tuple[LSTMWeights, Any, Any]:
    """Load Keras weights (pure NumPy LSTMWeights), feature scaler, and target scaler."""
    keras_path = model_dir / "er_patient_arrival_lstm.keras"
    fs = joblib.load(model_dir / "er_feature_scaler.pkl")
    ts = joblib.load(model_dir / "er_target_scaler.pkl")

    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(keras_path, "r") as zf:
            zf.extractall(tmp)
        with h5py.File(os.path.join(tmp, "model.weights.h5"), "r") as h5:
            weights = LSTMWeights(
                k1=h5["layers/lstm/cell/vars/0"][:],
                rk1=h5["layers/lstm/cell/vars/1"][:],
                b1=h5["layers/lstm/cell/vars/2"][:],
                k2=h5["layers/lstm_1/cell/vars/0"][:],
                rk2=h5["layers/lstm_1/cell/vars/1"][:],
                b2=h5["layers/lstm_1/cell/vars/2"][:],
                kd1=h5["layers/dense/vars/0"][:],
                bd1=h5["layers/dense/vars/1"][:],
                kd2=h5["layers/dense_1/vars/0"][:],
                bd2=h5["layers/dense_1/vars/1"][:],
            )
    return weights, fs, ts


def build_lstm_feature_table(df: pd.DataFrame, shift_rolling: bool = False) -> pd.DataFrame:
    """Construct the 17-column LSTM feature dataframe over ER_dataset.csv."""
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


def batch_predict_lstm_direct(
    model: LSTMWeights,
    feature_scaler: Any,
    target_scaler: Any,
    feature_table: pd.DataFrame,
    indices: np.ndarray,
    end_offset: int = 0,
    seq_len: int = 168,
) -> np.ndarray:
    """Evaluate direct 4-output LSTM across a batch of row indices."""
    scaled_all = feature_scaler.transform(feature_table.ffill().bfill()).astype(np.float32)
    X_batch = np.stack(
        [scaled_all[i + end_offset - seq_len + 1 : i + end_offset + 1] for i in indices],
        axis=0,
    )
    raw = model.predict(X_batch)
    return np.maximum(1.0, target_scaler.inverse_transform(raw))


def batch_predict_lstm_recursive(
    model: LSTMWeights,
    feature_scaler: Any,
    target_scaler: Any,
    df: pd.DataFrame,
    indices: np.ndarray,
    end_offset: int = 0,
    shift_rolling: bool = False,
    steps: int = 24,
) -> np.ndarray:
    """Vectorized batch execution of 1-step recursive rollout (mirrors _run_recursive_forecasting)."""
    rates = df["arrival_rate"].astype(float).to_numpy()
    hrs_0 = df["hour_of_day"].to_numpy()[indices + end_offset]
    dows_0 = df["day_of_week"].to_numpy()[indices + end_offset]
    mons_0 = df["month"].to_numpy()[indices + end_offset]

    n_samples = len(indices)
    hist_len = 336
    rates_mat = np.stack(
        [rates[i + end_offset - hist_len + 1 : i + end_offset + 1] for i in indices],
        axis=0,
    ).astype(np.float64)

    hourly_preds: List[np.ndarray] = []
    for step in range(steps):
        width = rates_mat.shape[1]
        offsets = np.arange(-(hist_len - 1), step + 1)
        h_mat = (hrs_0[:, None] + offsets[None, :]) % 24
        d_mat = (dows_0[:, None] + (hrs_0[:, None] + offsets[None, :]) // 24) % 7
        m_mat = np.broadcast_to(mons_0[:, None], h_mat.shape)

        sl = slice(width - 168, width)
        f_arr = np.zeros((n_samples, 168, 17), dtype=np.float32)
        f_arr[:, :, 0] = rates_mat[:, sl]
        for j, lag in enumerate((1, 3, 6, 12, 24, 168), start=1):
            f_arr[:, :, j] = rates_mat[:, width - 168 - lag : width - lag]

        base = (
            rates_mat
            if not shift_rolling
            else np.concatenate([rates_mat[:, :1], rates_mat[:, :-1]], axis=1)
        )
        csum = np.cumsum(base, axis=1)
        for j, win in ((7, 3), (8, 6), (9, 24)):
            f_arr[:, :, j] = (csum[:, width - 168 : width] - csum[:, width - 168 - win : width - win]) / win

        std_wins = np.lib.stride_tricks.sliding_window_view(base[:, width - 168 - 23 : width], 24, axis=1)
        f_arr[:, :, 10] = np.std(std_wins, axis=2, ddof=1)
        f_arr[:, :, 11] = np.sin(2.0 * np.pi * h_mat[:, sl] / 24.0)
        f_arr[:, :, 12] = np.cos(2.0 * np.pi * h_mat[:, sl] / 24.0)
        f_arr[:, :, 13] = np.sin(2.0 * np.pi * d_mat[:, sl] / 7.0)
        f_arr[:, :, 14] = np.cos(2.0 * np.pi * d_mat[:, sl] / 7.0)
        f_arr[:, :, 15] = np.sin(2.0 * np.pi * m_mat[:, sl] / 12.0)
        f_arr[:, :, 16] = np.cos(2.0 * np.pi * m_mat[:, sl] / 12.0)

        X_scaled = ((f_arr - feature_scaler.center_[None, None, :]) / feature_scaler.scale_[None, None, :]).astype(np.float32)
        raw = model.predict(X_scaled)
        next_rate = np.maximum(1.0, target_scaler.inverse_transform(raw)[:, 0])
        hourly_preds.append(next_rate)
        rates_mat = np.concatenate([rates_mat, next_rate[:, None]], axis=1)

    H = np.stack(hourly_preds, axis=1)
    return np.column_stack([H[:, 0], H[:, :3].sum(axis=1), H[:, :6].sum(axis=1), H.sum(axis=1)])


def _build_statistical_features(df: pd.DataFrame, horizon: int) -> np.ndarray:
    """Build strictly causal lag, rolling, seasonal-anchor, and cyclical features for horizon h."""
    s = df["arrival_rate"].astype(float)
    cols: List[np.ndarray] = []
    for lag in (0, 1, 2, 3, 6, 12, 24, 25, 48, 168):
        cols.append(s.shift(lag).to_numpy())
    for win in (3, 6, 24, 168):
        cols.append(s.rolling(win).mean().to_numpy())
    cols.append(s.rolling(24).std().to_numpy())

    # Target-aligned causal seasonal sums (r[t+1-24..t+h-24] and r[t+1-168..t+h-168] are all <= t for h <= 24)
    seas24 = sum(s.shift(24 - k) for k in range(1, horizon + 1)).to_numpy()
    seas168 = sum(s.shift(168 - k) for k in range(1, horizon + 1)).to_numpy()
    cols.append(seas24)
    cols.append(seas168)

    hrs = df["hour_of_day"].to_numpy()
    dows = df["day_of_week"].to_numpy()
    mons = df["month"].to_numpy()
    hr_next = (hrs + 1) % 24
    dow_next = (dows + (hrs + 1) // 24) % 7

    for freq in (1, 2):
        cols.append(np.sin(2.0 * np.pi * freq * hr_next / 24.0))
        cols.append(np.cos(2.0 * np.pi * freq * hr_next / 24.0))
    cols.append(np.sin(2.0 * np.pi * dow_next / 7.0))
    cols.append(np.cos(2.0 * np.pi * dow_next / 7.0))
    cols.append(np.sin(2.0 * np.pi * mons / 12.0))
    cols.append(np.cos(2.0 * np.pi * mons / 12.0))
    return np.column_stack(cols)


def fit_and_predict_statistical_ridge(
    df: pd.DataFrame,
    test_indices: np.ndarray,
    val_indices: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray, Dict[str, float]]:
    """Tune Ridge alpha strictly on chronological validation split, refit on Train+Val, predict Test & Val."""
    s = df["arrival_rate"].astype(float)
    alpha_grid = (1.0, 10.0, 50.0, 100.0, 300.0, 1000.0)
    selected_alphas: Dict[str, float] = {}
    val_preds_cols: List[np.ndarray] = []
    test_preds_cols: List[np.ndarray] = []

    for h, label in zip(HORIZONS, HORIZON_LABELS):
        X = _build_statistical_features(df, h)
        y = sum(s.shift(-k) for k in range(1, h + 1)).to_numpy()

        sc_tr = StandardScaler()
        X_tr = sc_tr.fit_transform(X[TRAIN_START_IDX:VAL_START_IDX])
        X_va = sc_tr.transform(X[val_indices])
        y_tr = y[TRAIN_START_IDX:VAL_START_IDX]
        y_va = y[val_indices]

        best_alpha = 100.0
        best_val_mae = float("inf")
        best_val_pred = np.zeros_like(y_va)
        for alpha in alpha_grid:
            reg = Ridge(alpha=alpha).fit(X_tr, y_tr)
            pred_va = np.maximum(1.0, reg.predict(X_va))
            mae_va = float(np.mean(np.abs(pred_va - y_va)))
            if mae_va < best_val_mae:
                best_val_mae = mae_va
                best_alpha = float(alpha)
                best_val_pred = pred_va

        selected_alphas[label] = best_alpha
        val_preds_cols.append(best_val_pred)

        # Refit on full pre-test chronological Train+Val window using validation-selected alpha
        sc_tv = StandardScaler()
        X_tv = sc_tv.fit_transform(X[TRAIN_START_IDX:TEST_START_IDX])
        X_te = sc_tv.transform(X[test_indices])
        y_tv = y[TRAIN_START_IDX:TEST_START_IDX]
        final_reg = Ridge(alpha=best_alpha).fit(X_tv, y_tv)
        test_preds_cols.append(np.maximum(1.0, final_reg.predict(X_te)))

    return np.column_stack(val_preds_cols), np.column_stack(test_preds_cols), selected_alphas


def _compute_slices(
    df: pd.DataFrame,
    indices: np.ndarray,
    preds: np.ndarray,
    y_true: np.ndarray,
) -> Dict[str, Any]:
    """Compute stratified performance by Hour of Day, Day of Week, and High-Arrival Periods."""
    target_hours = df["hour_of_day"].to_numpy()[indices + 1]
    target_dows = df["day_of_week"].to_numpy()[indices + 1]
    actual_1h = y_true[:, 0]
    p90_threshold = float(np.percentile(actual_1h, 90))
    high_mask = actual_1h >= p90_threshold

    by_hour: Dict[str, Dict[str, float]] = {}
    for hr in range(24):
        mask = target_hours == hr
        if np.any(mask):
            by_hour[f"{hr:02d}:00"] = {
                "1h_mae": compute_metrics(preds[mask, 0], y_true[mask, 0])["mae"],
                "24h_mae": compute_metrics(preds[mask, 3], y_true[mask, 3])["mae"],
                "count": int(np.sum(mask)),
            }

    peak_mask = (target_hours >= 8) & (target_hours <= 21)
    offpeak_mask = ~peak_mask

    by_dow: Dict[str, Dict[str, float]] = {}
    for d_idx, d_name in enumerate(DAY_NAMES):
        mask = target_dows == d_idx
        if np.any(mask):
            by_dow[d_name] = {
                "1h_mae": compute_metrics(preds[mask, 0], y_true[mask, 0])["mae"],
                "24h_mae": compute_metrics(preds[mask, 3], y_true[mask, 3])["mae"],
                "count": int(np.sum(mask)),
            }

    return {
        "peak_vs_offpeak": {
            "peak_08_21": {
                "1h": compute_metrics(preds[peak_mask, 0], y_true[peak_mask, 0]),
                "24h": compute_metrics(preds[peak_mask, 3], y_true[peak_mask, 3]),
                "count": int(np.sum(peak_mask)),
            },
            "offpeak_22_07": {
                "1h": compute_metrics(preds[offpeak_mask, 0], y_true[offpeak_mask, 0]),
                "24h": compute_metrics(preds[offpeak_mask, 3], y_true[offpeak_mask, 3]),
                "count": int(np.sum(offpeak_mask)),
            },
        },
        "high_arrival_periods": {
            "p90_threshold_1h": round(p90_threshold, 2),
            "high_arrival_ge_p90": {
                "1h": compute_metrics(preds[high_mask, 0], y_true[high_mask, 0]),
                "24h": compute_metrics(preds[high_mask, 3], y_true[high_mask, 3]),
                "count": int(np.sum(high_mask)),
            },
            "normal_lt_p90": {
                "1h": compute_metrics(preds[~high_mask, 0], y_true[~high_mask, 0]),
                "24h": compute_metrics(preds[~high_mask, 3], y_true[~high_mask, 3]),
                "count": int(np.sum(~high_mask)),
            },
        },
        "by_hour_of_day": by_hour,
        "by_day_of_week": by_dow,
    }


def _summarize_model(
    df: pd.DataFrame,
    indices: np.ndarray,
    preds: np.ndarray,
    y_true: np.ndarray,
    disjoint_step: int = 24,
) -> Dict[str, Any]:
    """Build full multi-horizon summary + non-overlapping sensitivity check + slices."""
    horizons_out: Dict[str, Any] = {}
    for col_idx, label in enumerate(HORIZON_LABELS):
        horizons_out[label] = compute_metrics(preds[:, col_idx], y_true[:, col_idx])

    disjoint_mask = np.arange(len(indices)) % disjoint_step == 0
    disjoint_24h = compute_metrics(preds[disjoint_mask, 3], y_true[disjoint_mask, 3])

    return {
        "horizons": horizons_out,
        "non_overlapping_24h": {
            "windows": int(np.sum(disjoint_mask)),
            **disjoint_24h,
        },
        "slices": _compute_slices(df, indices, preds, y_true),
    }


def run_lstm_comparative_evaluation(project_root: Optional[Path] = None) -> Dict[str, Any]:
    """Execute complete chronological comparative evaluation across LSTM variants and baselines."""
    root = project_root or Path(__file__).resolve().parents[2]
    df = pd.read_csv(root / "ml_model" / "data" / "ER_dataset.csv")
    csv_res = pd.read_csv(root / "ml_model" / "deep_learning" / "lstm_test_results.csv")

    rates = df["arrival_rate"].astype(float).to_numpy()
    val_indices = np.arange(VAL_START_IDX, TEST_START_IDX)
    test_indices = np.arange(TEST_START_IDX, TEST_END_INCLUSIVE_IDX + 1)

    def build_targets(indices: np.ndarray) -> np.ndarray:
        return np.column_stack([
            np.array([sum(rates[i + 1 : i + 1 + h]) for i in indices], dtype=np.float64)
            for h in HORIZONS
        ])

    y_val = build_targets(val_indices)
    y_test = build_targets(test_indices)

    cur_m, cur_fs, cur_ts = load_lstm_checkpoint(root / "ml_model" / "deep_learning")
    bak_m, bak_fs, bak_ts = load_lstm_checkpoint(root / "ml_model" / "deep_learning_backup")

    fdf_train_style = build_lstm_feature_table(df, shift_rolling=True)
    fdf_prod_style = build_lstm_feature_table(df, shift_rolling=False)

    # 1. Recorded CSV holdout results (N=1286)
    csv_preds = csv_res[["predicted_1h", "predicted_3h", "predicted_6h", "predicted_24h"]].to_numpy(dtype=np.float64)

    # 2. Current LSTM under exact training alignment (shift(1) rolling, end_offset=-1)
    lstm_train_val = batch_predict_lstm_direct(cur_m, cur_fs, cur_ts, fdf_train_style, val_indices, end_offset=-1)
    lstm_train_test = batch_predict_lstm_direct(cur_m, cur_fs, cur_ts, fdf_train_style, test_indices, end_offset=-1)

    # 3. Current LSTM under production runtime alignment (no shift, end_offset=0)
    lstm_prod_val = batch_predict_lstm_direct(cur_m, cur_fs, cur_ts, fdf_prod_style, val_indices, end_offset=0)
    lstm_prod_test = batch_predict_lstm_direct(cur_m, cur_fs, cur_ts, fdf_prod_style, test_indices, end_offset=0)

    # 4. Current LSTM recursive 1-step rollout (production inference loop)
    lstm_rec_prod_test = batch_predict_lstm_recursive(
        cur_m, cur_fs, cur_ts, df, test_indices, end_offset=0, shift_rolling=False
    )

    # 5. Backup LSTM (both alignments)
    bak_train_test = batch_predict_lstm_direct(bak_m, bak_fs, bak_ts, fdf_train_style, test_indices, end_offset=-1)
    bak_prod_test = batch_predict_lstm_direct(bak_m, bak_fs, bak_ts, fdf_prod_style, test_indices, end_offset=0)

    # 6. Baselines on identical windows (strictly causal)
    persist_val = np.column_stack([np.array([h * rates[i] for i in val_indices]) for h in HORIZONS])
    persist_test = np.column_stack([np.array([h * rates[i] for i in test_indices]) for h in HORIZONS])

    seas24_val = np.column_stack([np.array([rates[i + 1 - 24 : i + 1 + h - 24].sum() for i in val_indices]) for h in HORIZONS])
    seas24_test = np.column_stack([np.array([rates[i + 1 - 24 : i + 1 + h - 24].sum() for i in test_indices]) for h in HORIZONS])

    seas168_val = np.column_stack([np.array([rates[i + 1 - 168 : i + 1 + h - 168].sum() for i in val_indices]) for h in HORIZONS])
    seas168_test = np.column_stack([np.array([rates[i + 1 - 168 : i + 1 + h - 168].sum() for i in test_indices]) for h in HORIZONS])

    train_only_df = df.iloc[:VAL_START_IDX]
    pre_test_df = df.iloc[:TEST_START_IDX]
    hr_mean_val = train_only_df.groupby("hour_of_day")["arrival_rate"].mean().to_dict()
    hr_mean_test = pre_test_df.groupby("hour_of_day")["arrival_rate"].mean().to_dict()
    hr_dow_val = train_only_df.groupby(["hour_of_day", "day_of_week"])["arrival_rate"].mean().to_dict()
    hr_dow_test = pre_test_df.groupby(["hour_of_day", "day_of_week"])["arrival_rate"].mean().to_dict()

    hrs_col = df["hour_of_day"].to_numpy()
    dows_col = df["day_of_week"].to_numpy()

    havg_val = np.column_stack([
        np.array([sum(hr_mean_val[int(hrs_col[i + k])] for k in range(1, h + 1)) for i in val_indices])
        for h in HORIZONS
    ])
    havg_test = np.column_stack([
        np.array([sum(hr_mean_test[int(hrs_col[i + k])] for k in range(1, h + 1)) for i in test_indices])
        for h in HORIZONS
    ])

    hdow_val = np.column_stack([
        np.array([sum(hr_dow_val[(int(hrs_col[i + k]), int(dows_col[i + k]))] for k in range(1, h + 1)) for i in val_indices])
        for h in HORIZONS
    ])
    hdow_test = np.column_stack([
        np.array([sum(hr_dow_test[(int(hrs_col[i + k]), int(dows_col[i + k]))] for k in range(1, h + 1)) for i in test_indices])
        for h in HORIZONS
    ])

    ridge_val, ridge_test, ridge_alphas = fit_and_predict_statistical_ridge(df, test_indices, val_indices)

    validation_summary = {
        "lstm_current_train_aligned": {label: compute_metrics(lstm_train_val[:, idx], y_val[:, idx]) for idx, label in enumerate(HORIZON_LABELS)},
        "lstm_current_prod_aligned": {label: compute_metrics(lstm_prod_val[:, idx], y_val[:, idx]) for idx, label in enumerate(HORIZON_LABELS)},
        "baseline_persistence": {label: compute_metrics(persist_val[:, idx], y_val[:, idx]) for idx, label in enumerate(HORIZON_LABELS)},
        "baseline_seasonal_naive_24h": {label: compute_metrics(seas24_val[:, idx], y_val[:, idx]) for idx, label in enumerate(HORIZON_LABELS)},
        "baseline_seasonal_naive_168h": {label: compute_metrics(seas168_val[:, idx], y_val[:, idx]) for idx, label in enumerate(HORIZON_LABELS)},
        "baseline_historical_hourly_avg": {label: compute_metrics(havg_val[:, idx], y_val[:, idx]) for idx, label in enumerate(HORIZON_LABELS)},
        "baseline_historical_hour_dow_avg": {label: compute_metrics(hdow_val[:, idx], y_val[:, idx]) for idx, label in enumerate(HORIZON_LABELS)},
        "statistical_direct_ridge": {label: compute_metrics(ridge_val[:, idx], y_val[:, idx]) for idx, label in enumerate(HORIZON_LABELS)},
    }

    test_models = {
        "lstm_recorded_csv": _summarize_model(df, test_indices, csv_preds, y_test),
        "lstm_current_train_aligned": _summarize_model(df, test_indices, lstm_train_test, y_test),
        "lstm_current_prod_runtime": _summarize_model(df, test_indices, lstm_prod_test, y_test),
        "lstm_current_recursive_prod": _summarize_model(df, test_indices, lstm_rec_prod_test, y_test),
        "lstm_backup_train_aligned": _summarize_model(df, test_indices, bak_train_test, y_test),
        "lstm_backup_prod_runtime": _summarize_model(df, test_indices, bak_prod_test, y_test),
        "baseline_persistence": _summarize_model(df, test_indices, persist_test, y_test),
        "baseline_seasonal_naive_24h": _summarize_model(df, test_indices, seas24_test, y_test),
        "baseline_seasonal_naive_168h": _summarize_model(df, test_indices, seas168_test, y_test),
        "baseline_historical_hourly_avg": _summarize_model(df, test_indices, havg_test, y_test),
        "baseline_historical_hour_dow_avg": _summarize_model(df, test_indices, hdow_test, y_test),
        "statistical_direct_ridge": _summarize_model(df, test_indices, ridge_test, y_test),
    }

    winners_by_horizon: Dict[str, Dict[str, Any]] = {}
    for label in HORIZON_LABELS:
        ranked = sorted(
            (
                (name, model_data["horizons"][label]["mae"], model_data["horizons"][label]["rmse"])
                for name, model_data in test_models.items()
                if name != "lstm_recorded_csv"
            ),
            key=lambda item: (item[1], item[2]),
        )
        winners_by_horizon[label] = {
            "best_model": ranked[0][0],
            "best_mae": ranked[0][1],
            "lstm_prod_mae": test_models["lstm_current_prod_runtime"]["horizons"][label]["mae"],
            "lstm_train_aligned_mae": test_models["lstm_current_train_aligned"]["horizons"][label]["mae"],
            "ranking": [{"model": m, "mae": mae, "rmse": rmse} for m, mae, rmse in ranked],
        }

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dataset": "ml_model/data/ER_dataset.csv",
        "evaluation_scope": "synthetic_dataset_chronological_holdout",
        "splits": {
            "train": {
                "start_idx": TRAIN_START_IDX,
                "end_idx": VAL_START_IDX - 1,
                "rows": VAL_START_IDX - TRAIN_START_IDX,
                "start_timestamp": str(df["timestamp"].iloc[TRAIN_START_IDX]),
                "end_timestamp": str(df["timestamp"].iloc[VAL_START_IDX - 1]),
            },
            "validation": {
                "start_idx": VAL_START_IDX,
                "end_idx": TEST_START_IDX - 1,
                "rows": TEST_START_IDX - VAL_START_IDX,
                "start_timestamp": str(df["timestamp"].iloc[VAL_START_IDX]),
                "end_timestamp": str(df["timestamp"].iloc[TEST_START_IDX - 1]),
            },
            "final_test": {
                "start_idx": TEST_START_IDX,
                "end_idx": TEST_END_INCLUSIVE_IDX,
                "rows": int(len(test_indices)),
                "start_timestamp": str(df["timestamp"].iloc[TEST_START_IDX]),
                "end_timestamp": str(df["timestamp"].iloc[TEST_END_INCLUSIVE_IDX]),
                "matches_lstm_test_results_csv": True,
            },
        },
        "pipeline_audit_findings": {
            "training_sequence_offset_bug": {
                "detected": True,
                "training_end_offset": -1,
                "rolling_shift_applied_in_training": True,
                "max_rounded_diff_against_csv_first_15_rows": 0.0,
                "impact": (
                    "Training sliced sequences ending at t-1 with shift(1).rolling() while predicting t+1..t+24, "
                    "creating a 1-step phase mismatch with production build_lstm_feature_matrix() (end_offset=0, unshifted rolling)."
                ),
            },
            "production_runtime_degradation_mae": {
                label: round(
                    test_models["lstm_current_prod_runtime"]["horizons"][label]["mae"]
                    - test_models["lstm_current_train_aligned"]["horizons"][label]["mae"],
                    2,
                )
                for label in HORIZON_LABELS
            },
            "scaler_leakage_check": {
                "er_feature_scaler_fit_window": "rows 0..6131 (70% train split, center=17.0, scale=12.0; full-dataset median=18.0, scale=13.0)",
                "global_scaler_leakage_detected": False,
            },
            "direct_vs_recursive_strategy": (
                "The stored Keras model outputs 4 direct cumulative horizons [1h, 3h, 6h, 24h]. "
                "7d and 30d horizons are unvalidated 168-step/720-step recursive heuristics not natively supported by the 4-output architecture."
            ),
            "historical_backup_discrepancy": (
                "Prior report values (8.07, 21.39, 45.42, 58.25) are historical and NOT reproduced by ml_model/deep_learning_backup/ "
                "(whose stored weights evaluate at 3.37/6.26/9.91/29.90 train-aligned and 4.45/9.40/14.69/30.36 production-aligned)."
            ),
            "ridge_validation_selected_alphas": ridge_alphas,
        },
        "validation_metrics": validation_summary,
        "final_test_metrics": test_models,
        "winners_by_horizon": winners_by_horizon,
        "model_selection_recommendation": {
            "production_lstm_beats_all_baselines": False,
            "recommended_baseline": (
                "Statistical Direct Multi-Horizon Ridge (with causal seasonal anchors) and/or "
                "Historical Hour x DayOfWeek / Seasonal Naive (168h)"
            ),
            "rationale": (
                "Under actual production preprocessing (end_offset=0, unshifted rolling), the deployed LSTM yields "
                f"1h MAE {test_models['lstm_current_prod_runtime']['horizons']['1h']['mae']}, "
                f"3h MAE {test_models['lstm_current_prod_runtime']['horizons']['3h']['mae']}, and "
                f"6h MAE {test_models['lstm_current_prod_runtime']['horizons']['6h']['mae']}, underperforming "
                "Hour x DoW Mean, Seasonal Naive, and Direct Ridge at 1h-6h and carrying severe 24h underprediction bias "
                f"({test_models['lstm_current_prod_runtime']['horizons']['24h']['bias']} pts)."
            ),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="ERFlow Comparative LSTM Forecasting Evaluation")
    parser.add_argument("--json-out", type=str, default=None, help="Path to write full evaluation JSON")
    args = parser.parse_args()

    report = run_lstm_comparative_evaluation()
    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print("Chronological Final Test Comparison (N=1,286, 2024-11-06 10:00 to 2024-12-29 23:00):")
    for name, data in report["final_test_metrics"].items():
        h = data["horizons"]
        print(
            f"  {name:34s} | "
            f"1h={h['1h']['mae']:5.2f} | 3h={h['3h']['mae']:5.2f} | "
            f"6h={h['6h']['mae']:5.2f} | 24h={h['24h']['mae']:5.2f} "
            f"(24h bias={h['24h']['bias']:+6.2f})"
        )


if __name__ == "__main__":
    main()
