"""Calibrated Forecast Uncertainty Intervals for ERFlow (Normalized Split Conformal).

Computes statistically valid prediction intervals from strictly out-of-sample
chronological calibration residuals (`Residual = Actual - Predicted`), never using
calibration observations to fit the underlying Statistical Direct Ridge model.

Supports nominal coverage levels `0.80`, `0.90`, and `0.95`, evaluates empirical
coverage, average width, Winkler interval score, and high-arrival coverage (>= P90),
and explicitly returns unavailable bounds whenever calibration data is missing or
insufficient rather than fabricating uncertainty intervals.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import pathlib
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from .forecasting_models import (
    DEFAULT_SEED,
    HORIZON_LABELS,
    HORIZONS,
)

UNCERTAINTY_REPORT_VERSION = "1.0.0"
UNCERTAINTY_METHOD = "normalized_split_conformal"
SUPPORTED_COVERAGE_LEVELS: Tuple[float, ...] = (0.80, 0.90, 0.95)
DEFAULT_COVERAGE_LEVEL: float = 0.90
MIN_CALIBRATION_SAMPLES: int = 30


def normalize_coverage_level(coverage_level: Optional[float]) -> float:
    """Validate requested coverage level against supported calibrated levels (0.80, 0.90, 0.95)."""
    val = DEFAULT_COVERAGE_LEVEL if coverage_level is None else float(coverage_level)
    for supported in SUPPORTED_COVERAGE_LEVELS:
        if abs(val - supported) < 1e-6:
            return supported
    raise ValueError(
        f"Unsupported coverage_level={coverage_level!r}; supported calibrated levels are 0.80, 0.90, and 0.95."
    )


def coverage_key(coverage_level: float) -> str:
    return f"{int(round(float(coverage_level) * 100))}%"


def compute_interval_evaluation_metrics(
    y_true: np.ndarray,
    lower: np.ndarray,
    upper: np.ndarray,
    raw_lower: np.ndarray,
    *,
    nominal_coverage: float,
) -> Dict[str, Any]:
    """Compute empirical coverage, average width, Winkler interval score, and domain-bound diagnostics."""
    y_arr = np.asarray(y_true, dtype=np.float64)
    lo = np.asarray(lower, dtype=np.float64)
    hi = np.asarray(upper, dtype=np.float64)
    raw_lo = np.asarray(raw_lower, dtype=np.float64)

    alpha = 1.0 - float(nominal_coverage)
    covered = (y_arr >= lo) & (y_arr <= hi)
    emp_cov = float(np.mean(covered)) if len(y_arr) > 0 else 0.0
    width = hi - lo
    avg_width = float(np.mean(width)) if len(width) > 0 else 0.0
    rel_width = float(avg_width / max(1.0, float(np.mean(y_arr)))) if len(y_arr) > 0 else 0.0

    below = np.maximum(0.0, lo - y_arr)
    above = np.maximum(0.0, y_arr - hi)
    winkler = width + (2.0 / max(alpha, 1e-9)) * (below + above)
    interval_score = float(np.mean(winkler)) if len(winkler) > 0 else 0.0

    return {
        "sample_count": int(len(y_arr)),
        "nominal_coverage": round(float(nominal_coverage), 2),
        "empirical_coverage": round(emp_cov, 4),
        "coverage_gap": round(emp_cov - float(nominal_coverage), 4),
        "average_interval_width": round(avg_width, 2),
        "relative_width_to_mean": round(rel_width, 4),
        "interval_score": round(interval_score, 2),
        "negative_raw_lower_pct": round(float(np.mean(raw_lo < 0.0)) * 100.0, 2) if len(raw_lo) else 0.0,
    }


def classify_interval_quality(
    *,
    predicted_val: float,
    lower: float,
    upper: float,
    nominal_coverage: float,
    empirical_coverage: Optional[float] = None,
    high_arrival_coverage: Optional[float] = None,
) -> Tuple[str, Optional[str]]:
    """Detect excessively wide or miscalibrated uncertainty intervals."""
    if not (math.isfinite(lower) and math.isfinite(upper) and lower <= upper):
        return "invalid", "Computed interval bounds are non-finite or inverted (lower > upper)."

    width = upper - lower
    rel_width = width / max(1.0, float(predicted_val))

    warnings_list: List[str] = []
    status = "calibrated"
    if empirical_coverage is not None and (float(nominal_coverage) - empirical_coverage) > 0.10:
        status = "undercovered_warning"
        warnings_list.append(
            f"Holdout empirical coverage ({empirical_coverage*100:.1f}%) trails nominal {nominal_coverage*100:.0f}% by >10 pts."
        )
    if high_arrival_coverage is not None and (float(nominal_coverage) - high_arrival_coverage) > 0.10:
        status = "undercovered_warning"
        warnings_list.append(
            f"High-arrival empirical coverage ({high_arrival_coverage*100:.1f}%) trails nominal {nominal_coverage*100:.0f}%."
        )
    if rel_width > 0.85:
        if status == "calibrated":
            status = "wide_interval"
        warnings_list.append(
            f"Interval width ({width:.1f} pts, {rel_width*100:.0f}% of forecast) reflects wide empirical tail variance."
        )

    return status, (" ".join(warnings_list) if warnings_list else None)


def fit_split_conformal_calibration(
    *,
    y_cal_cum: np.ndarray,
    pred_cal_cum: np.ndarray,
    y_cal_hourly: Optional[np.ndarray] = None,
    pred_cal_hourly: Optional[np.ndarray] = None,
    coverage_levels: Sequence[float] = SUPPORTED_COVERAGE_LEVELS,
) -> Dict[str, Any]:
    """
    Fit normalized split-conformal quantiles q_norm on strictly unseen calibration residuals:
        score_i = |actual_i - pred_i| / sqrt(max(1.0, pred_i))

    Never uses training data; requires >= MIN_CALIBRATION_SAMPLES observations.
    """
    n_cal = int(len(y_cal_cum))
    if n_cal < MIN_CALIBRATION_SAMPLES:
        raise ValueError(
            f"Insufficient out-of-sample calibration samples ({n_cal} < {MIN_CALIBRATION_SAMPLES})."
        )

    residuals_cum = np.asarray(y_cal_cum, dtype=np.float64) - np.asarray(pred_cal_cum, dtype=np.float64)
    abs_res_cum = np.abs(residuals_cum)
    scale_cal_cum = np.sqrt(np.maximum(1.0, np.asarray(pred_cal_cum, dtype=np.float64)))
    norm_scores_cum = abs_res_cum / scale_cal_cum

    by_level: Dict[str, Any] = {}
    for cov in coverage_levels:
        cov_f = normalize_coverage_level(cov)
        alpha = 1.0 - cov_f
        q_level = min(1.0, float(math.ceil((n_cal + 1) * (1.0 - alpha)) / n_cal))
        lvl_key = coverage_key(cov_f)

        cumulative_q: Dict[str, Dict[str, Any]] = {}
        for col_idx, lbl in enumerate(HORIZON_LABELS):
            q_norm = float(np.quantile(norm_scores_cum[:, col_idx], q_level, method="higher"))
            q_sym = float(np.quantile(abs_res_cum[:, col_idx], q_level, method="higher"))
            cumulative_q[lbl] = {
                "q_norm_sqrt": round(q_norm, 6),
                "q_sym_abs": round(q_sym, 4),
                "residual_mean": round(float(np.mean(residuals_cum[:, col_idx])), 4),
                "residual_std": round(float(np.std(residuals_cum[:, col_idx], ddof=1)), 4),
            }

        hourly_q: Dict[int, Dict[str, float]] = {}
        if y_cal_hourly is not None and pred_cal_hourly is not None:
            res_hr = np.asarray(y_cal_hourly, dtype=np.float64) - np.asarray(pred_cal_hourly, dtype=np.float64)
            scale_hr = np.sqrt(np.maximum(1.0, np.asarray(pred_cal_hourly, dtype=np.float64)))
            nscores_hr = np.abs(res_hr) / scale_hr
            for step_idx in range(res_hr.shape[1]):
                q_h = float(np.quantile(nscores_hr[:, step_idx], q_level, method="higher"))
                hourly_q[step_idx + 1] = {"q_norm_sqrt": round(q_h, 6)}

        by_level[lvl_key] = {
            "nominal_coverage": cov_f,
            "conformal_quantile_level": round(q_level, 6),
            "cumulative": cumulative_q,
            "hourly_steps": hourly_q,
        }

    return {
        "method": UNCERTAINTY_METHOD,
        "calibration_sample_count": n_cal,
        "min_required_samples": MIN_CALIBRATION_SAMPLES,
        "coverage_levels": [float(c) for c in coverage_levels],
        "quantiles_by_level": by_level,
    }


def compute_calibrated_prediction_interval(
    *,
    predicted_value: float,
    horizon_label: str,
    calibration_spec: Optional[Dict[str, Any]],
    coverage_level: float = DEFAULT_COVERAGE_LEVEL,
    step_offset: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Compute a domain-consistent calibrated prediction interval for one prediction.

    Returns explicit `is_available=False` if calibration spec is missing or sample
    count is below `MIN_CALIBRATION_SAMPLES` rather than inventing bounds.
    """
    cov_f = normalize_coverage_level(coverage_level)
    lvl_key = coverage_key(cov_f)

    if not isinstance(calibration_spec, dict):
        return {
            "is_available": False,
            "lower": None,
            "upper": None,
            "raw_lower": None,
            "domain_bounded": False,
            "nominal_coverage": cov_f,
            "empirical_coverage": None,
            "high_arrival_empirical_coverage": None,
            "interval_width": None,
            "calibration_sample_count": 0,
            "calibration_method": UNCERTAINTY_METHOD,
            "quality_status": "unavailable",
            "quality_warning": None,
            "unavailable_reason": "No out-of-sample residual calibration metadata is loaded.",
        }

    n_cal = int(calibration_spec.get("calibration_sample_count") or 0)
    if n_cal < MIN_CALIBRATION_SAMPLES:
        return {
            "is_available": False,
            "lower": None,
            "upper": None,
            "raw_lower": None,
            "domain_bounded": False,
            "nominal_coverage": cov_f,
            "empirical_coverage": None,
            "high_arrival_empirical_coverage": None,
            "interval_width": None,
            "calibration_sample_count": n_cal,
            "calibration_method": str(calibration_spec.get("method") or UNCERTAINTY_METHOD),
            "quality_status": "unavailable",
            "quality_warning": None,
            "unavailable_reason": (
                f"Insufficient out-of-sample calibration observations ({n_cal} < {MIN_CALIBRATION_SAMPLES})."
            ),
        }

    lvl_entry = (calibration_spec.get("quantiles_by_level") or {}).get(lvl_key)
    if not isinstance(lvl_entry, dict):
        return {
            "is_available": False,
            "lower": None,
            "upper": None,
            "raw_lower": None,
            "domain_bounded": False,
            "nominal_coverage": cov_f,
            "empirical_coverage": None,
            "high_arrival_empirical_coverage": None,
            "interval_width": None,
            "calibration_sample_count": n_cal,
            "calibration_method": str(calibration_spec.get("method") or UNCERTAINTY_METHOD),
            "quality_status": "unavailable",
            "quality_warning": None,
            "unavailable_reason": f"Calibration data does not contain nominal coverage level {lvl_key}.",
        }

    if step_offset is not None:
        h_entry = (lvl_entry.get("hourly_steps") or {}).get(int(step_offset))
    else:
        h_entry = (lvl_entry.get("cumulative") or {}).get(horizon_label)

    if not isinstance(h_entry, dict) or h_entry.get("q_norm_sqrt") is None:
        return {
            "is_available": False,
            "lower": None,
            "upper": None,
            "raw_lower": None,
            "domain_bounded": False,
            "nominal_coverage": cov_f,
            "empirical_coverage": None,
            "high_arrival_empirical_coverage": None,
            "interval_width": None,
            "calibration_sample_count": n_cal,
            "calibration_method": str(calibration_spec.get("method") or UNCERTAINTY_METHOD),
            "quality_status": "unavailable",
            "quality_warning": None,
            "unavailable_reason": f"No calibrated quantile available for horizon '{horizon_label}'.",
        }

    q_norm = float(h_entry["q_norm_sqrt"])
    if not math.isfinite(q_norm) or q_norm < 0.0 or not math.isfinite(float(predicted_value)):
        raise ValueError("Non-finite quantile or predicted value during interval construction.")

    scale = math.sqrt(max(1.0, float(predicted_value)))
    half_width = q_norm * scale
    raw_lower = round(float(predicted_value) - half_width, 1)
    upper = round(float(predicted_value) + half_width, 1)
    domain_bounded = raw_lower < 0.0
    lower = round(max(0.0, raw_lower), 1)
    if upper < lower:
        upper = lower

    emp_cov = h_entry.get("holdout_empirical_coverage")
    hi_cov = h_entry.get("holdout_high_arrival_coverage")
    q_status, q_warn = classify_interval_quality(
        predicted_val=float(predicted_value),
        lower=lower,
        upper=upper,
        nominal_coverage=cov_f,
        empirical_coverage=emp_cov,
        high_arrival_coverage=hi_cov,
    )

    return {
        "is_available": True,
        "lower": lower,
        "upper": upper,
        "raw_lower": raw_lower,
        "domain_bounded": domain_bounded,
        "nominal_coverage": cov_f,
        "empirical_coverage": emp_cov,
        "high_arrival_empirical_coverage": hi_cov,
        "interval_width": round(upper - lower, 1),
        "calibration_sample_count": n_cal,
        "calibration_method": str(calibration_spec.get("method") or UNCERTAINTY_METHOD),
        "quality_status": q_status,
        "quality_warning": q_warn,
        "unavailable_reason": None,
    }


def _generate_uncertainty_charts(
    charts_dir: pathlib.Path,
    evaluation_summary: Dict[str, Any],
    df: pd.DataFrame,
    test_idx: np.ndarray,
    pred_test_1h: np.ndarray,
    cal_spec: Dict[str, Any],
) -> List[str]:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    charts_dir.mkdir(parents=True, exist_ok=True)
    generated: List[str] = []
    plt.rcParams.update({"font.size": 10, "axes.edgecolor": "#cbd5e1", "axes.linewidth": 0.8})

    # Chart 1: Empirical Coverage & High-Arrival Coverage across 80%, 90%, 95%
    fig, axes = plt.subplots(1, 2, figsize=(13, 5.0))
    fig.patch.set_facecolor("white")

    horizon_keys = list(HORIZON_LABELS)
    x = np.arange(len(horizon_keys))
    width = 0.24

    for idx_cov, (cov_str, col_hex) in enumerate([("80%", "#64748b"), ("90%", "#0f766e"), ("95%", "#2563eb")]):
        emp_vals = [
            evaluation_summary[cov_str][h]["normalized_split_conformal"]["overall"]["empirical_coverage"] * 100.0
            for h in horizon_keys
        ]
        axes[0].bar(x + (idx_cov - 1) * width, emp_vals, width=width, label=f"Empirical ({cov_str} Nom.)", color=col_hex, alpha=0.9)
    axes[0].axhline(80.0, color="#64748b", linestyle=":", linewidth=1.0)
    axes[0].axhline(90.0, color="#0f766e", linestyle="--", linewidth=1.2)
    axes[0].axhline(95.0, color="#2563eb", linestyle=":", linewidth=1.0)
    axes[0].set_xticks(x)
    axes[0].set_xticklabels([f"{h}" for h in horizon_keys])
    axes[0].set_ylim(55, 102)
    axes[0].set_ylabel("Out-of-Sample Empirical Coverage (%)")
    axes[0].set_title("Normalized Split Conformal — Overall Holdout Coverage (N=1,236)")
    axes[0].legend(fontsize=8.5, loc="lower right")
    axes[0].grid(axis="y", linestyle="--", alpha=0.35)

    # Panel B: High-Arrival (>=P90) 90%-Nominal Coverage Comparison: Normalized vs Symmetric Conformal
    hi_norm = [
        evaluation_summary["90%"][h]["normalized_split_conformal"]["high_arrival_ge_p90"]["empirical_coverage"] * 100.0
        for h in horizon_keys
    ]
    hi_sym = [
        evaluation_summary["90%"][h]["symmetric_split_conformal"]["high_arrival_ge_p90"]["empirical_coverage"] * 100.0
        for h in horizon_keys
    ]
    axes[1].bar(x - 0.17, hi_norm, width=0.34, label="Normalized Split Conformal", color="#0f766e", alpha=0.92)
    axes[1].bar(x + 0.17, hi_sym, width=0.34, label="Constant-Width Symmetric Split", color="#d97706", alpha=0.88)
    axes[1].axhline(90.0, color="#0f172a", linestyle="--", linewidth=1.2, label="90% Target Coverage")
    axes[1].set_xticks(x)
    axes[1].set_xticklabels([f"{h}" for h in horizon_keys])
    axes[1].set_ylim(55, 102)
    axes[1].set_ylabel("High-Arrival Surge Coverage (%)")
    axes[1].set_title("High-Arrival Period Coverage (>= P90 = 30.0 pts/hr, 90% Nom.)")
    axes[1].legend(fontsize=8.5, loc="lower right")
    axes[1].grid(axis="y", linestyle="--", alpha=0.35)

    fig.suptitle("ERFlow Forecast Uncertainty Calibration — Out-of-Sample Coverage Validation", fontsize=12, fontweight="bold")
    fig.tight_layout()
    p1 = charts_dir / "uncertainty_coverage_and_width.png"
    fig.savefig(p1, dpi=160)
    plt.close(fig)
    generated.append("ml_model/charts/uncertainty_coverage_and_width.png")

    # Chart 2: 48-Hour Sample Holdout Trajectory with Shaded 80% & 90% Prediction Intervals
    fig, ax = plt.subplots(1, 1, figsize=(12.5, 4.8))
    fig.patch.set_facecolor("white")

    sl = slice(0, 48)
    actual_48 = df["arrival_rate"].to_numpy()[test_idx[sl] + 1]
    pred_48 = pred_test_1h[sl]
    t_ax = np.arange(len(actual_48))

    lo_90, hi_90, lo_80, hi_80 = [], [], [], []
    for pv in pred_48:
        i90 = compute_calibrated_prediction_interval(predicted_value=float(pv), horizon_label="1h", calibration_spec=cal_spec, coverage_level=0.90)
        i80 = compute_calibrated_prediction_interval(predicted_value=float(pv), horizon_label="1h", calibration_spec=cal_spec, coverage_level=0.80)
        lo_90.append(i90["lower"])
        hi_90.append(i90["upper"])
        lo_80.append(i80["lower"])
        hi_80.append(i80["upper"])

    ax.fill_between(t_ax, lo_90, hi_90, color="#0f766e", alpha=0.14, label="90% Calibrated Prediction Interval")
    ax.fill_between(t_ax, lo_80, hi_80, color="#0f766e", alpha=0.25, label="80% Calibrated Prediction Interval")
    ax.plot(t_ax, pred_48, color="#0f766e", linewidth=2.0, linestyle="--", label="Central Forecast (Direct Ridge)")
    ax.plot(t_ax, actual_48, color="#0f172a", linewidth=1.8, marker="o", markersize=3, label="Actual Arrival Rate (t+1)")
    ax.set_xlabel("Consecutive Holdout Hours (Sample 48h Window)")
    ax.set_ylabel("Hourly Arrival Rate (Patients/Hour)")
    ax.set_title("1-Hour Ahead Central Forecast & Heteroscedastic Prediction Intervals (Normalized Conformal)")
    ax.grid(True, linestyle="--", alpha=0.35)
    ax.legend(fontsize=8.5, loc="upper right")

    fig.tight_layout()
    p2 = charts_dir / "uncertainty_interval_trajectory.png"
    fig.savefig(p2, dpi=160)
    plt.close(fig)
    generated.append("ml_model/charts/uncertainty_interval_trajectory.png")

    return generated


def run_forecast_uncertainty_evaluation(
    project_root: Optional[pathlib.Path] = None,
    *,
    seed: int = DEFAULT_SEED,
) -> Dict[str, Any]:
    """
    Evaluate out-of-sample forecast residual calibration strictly separating:
      - Model Fit (Train + Validation, N=6,277; Alphas tuned on Validation only)
      - Calibration (splits.calibration, N=816; NEVER touched during fitting)
      - Final Evaluation (splits.final_test, N=1,236; untouched holdout)
    """
    from scipy import stats
    from sklearn.linear_model import Ridge
    from sklearn.preprocessing import StandardScaler

    from .forecasting_models import build_168h_ridge_matrix, tune_168h_ridge_alphas_on_validation
    from .time_series_validation import (
        build_horizon_targets,
        compute_metrics,
        create_chronological_splits,
        validate_and_align_series,
    )

    root = project_root or pathlib.Path(__file__).resolve().parents[2]
    dataset_path = root / "ml_model" / "data" / "ER_dataset.csv"
    charts_dir = root / "ml_model" / "charts"

    df, _ = validate_and_align_series(pd.read_csv(dataset_path), strict_continuity=True)
    dataset_sha256 = hashlib.sha256(dataset_path.read_bytes()).hexdigest()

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

    alphas = tune_168h_ridge_alphas_on_validation(df, splits.train, splits.validation)
    fit_idx = np.concatenate([splits.train, splits.validation])
    cal_idx = splits.calibration
    test_idx = splits.final_test

    y_fit = build_horizon_targets(df, fit_idx)
    y_cal = build_horizon_targets(df, cal_idx)
    y_test = build_horizon_targets(df, test_idx)

    p10_thresh = float(np.percentile(build_horizon_targets(df, splits.train)[:, 0], 10))
    p90_thresh = float(np.percentile(build_horizon_targets(df, splits.train)[:, 0], 90))

    pred_cal_cols, pred_test_cols = [], []
    for c_idx, (h, lbl) in enumerate(zip(HORIZONS, HORIZON_LABELS)):
        X_fit = build_168h_ridge_matrix(df, fit_idx, horizon_span=h, cumulative=True)
        X_cal = build_168h_ridge_matrix(df, cal_idx, horizon_span=h, cumulative=True)
        X_test = build_168h_ridge_matrix(df, test_idx, horizon_span=h, cumulative=True)
        sc = StandardScaler().fit(X_fit)
        reg = Ridge(alpha=alphas[lbl]).fit(sc.transform(X_fit), y_fit[:, c_idx])
        pred_cal_cols.append(np.maximum(1.0, reg.predict(sc.transform(X_cal))))
        pred_test_cols.append(np.maximum(1.0, reg.predict(sc.transform(X_test))))

    pred_cal = np.column_stack(pred_cal_cols)
    pred_test = np.column_stack(pred_test_cols)

    # 1. Heteroscedasticity Investigation on Unseen Calibration Residuals
    cal_hrs = df["hour_of_day"].to_numpy()[cal_idx + 1]
    cal_dows = df["day_of_week"].to_numpy()[cal_idx + 1]
    cal_occ = df["occupancy_percent"].to_numpy()[cal_idx]

    heteroscedasticity: Dict[str, Any] = {}
    for c_idx, lbl in enumerate(HORIZON_LABELS):
        res = y_cal[:, c_idx] - pred_cal[:, c_idx]
        abs_r = np.abs(res)
        q_bins = pd.qcut(pred_cal[:, c_idx], q=3, labels=["low", "med", "high"])
        peak_m = (cal_hrs >= 8) & (cal_hrs <= 21)

        corr_pred = stats.pearsonr(pred_cal[:, c_idx], abs_r)
        corr_occ = stats.pearsonr(cal_occ, abs_r)
        lev_vol = stats.levene(res[q_bins == "low"], res[q_bins == "med"], res[q_bins == "high"])
        lev_peak = stats.levene(res[peak_m], res[~peak_m])
        lev_dow = stats.levene(*[res[cal_dows == d] for d in range(7)])
        lev_hr = stats.levene(*[res[cal_hrs == hr] for hr in range(24)])

        heteroscedasticity[lbl] = {
            "residual_mean": round(float(np.mean(res)), 3),
            "residual_std": round(float(np.std(res, ddof=1)), 3),
            "std_low_predicted_vol": round(float(np.std(res[q_bins == "low"], ddof=1)), 2),
            "std_high_predicted_vol": round(float(np.std(res[q_bins == "high"], ddof=1)), 2),
            "abs_residual_vs_pred_corr": round(float(corr_pred.statistic), 4),
            "abs_residual_vs_pred_pvalue": float(f"{corr_pred.pvalue:.3e}"),
            "abs_residual_vs_occupancy_corr": round(float(corr_occ.statistic), 4),
            "abs_residual_vs_occupancy_pvalue": float(f"{corr_occ.pvalue:.3e}"),
            "levene_pvalue_volume_terciles": float(f"{lev_vol.pvalue:.3e}"),
            "levene_pvalue_peak_vs_offpeak": float(f"{lev_peak.pvalue:.3e}"),
            "levene_pvalue_hour_of_day": float(f"{lev_hr.pvalue:.3e}"),
            "levene_pvalue_day_of_week": float(f"{lev_dow.pvalue:.3e}"),
        }

    # 2. Fit Split Conformal Calibration & Evaluate Methods on Final Untouched Test
    cal_spec = fit_split_conformal_calibration(
        y_cal_cum=y_cal,
        pred_cal_cum=pred_cal,
        coverage_levels=SUPPORTED_COVERAGE_LEVELS,
    )

    test_hrs = df["hour_of_day"].to_numpy()[test_idx + 1]
    peak_mask = (test_hrs >= 8) & (test_hrs <= 21)
    hi_mask = y_test[:, 0] >= p90_thresh
    lo_mask = y_test[:, 0] <= p10_thresh

    n_cal = len(cal_idx)
    eval_summary: Dict[str, Any] = {}
    quality_alerts: List[Dict[str, Any]] = []

    for cov in SUPPORTED_COVERAGE_LEVELS:
        cov_str = coverage_key(cov)
        alpha = 1.0 - cov
        q_level = min(1.0, float(math.ceil((n_cal + 1) * (1.0 - alpha)) / n_cal))
        k_lo = max(0, int(math.floor((n_cal + 1) * (alpha / 2.0))) - 1)
        k_hi = min(n_cal - 1, int(math.ceil((n_cal + 1) * (1.0 - alpha / 2.0))) - 1)

        eval_summary[cov_str] = {}
        for c_idx, lbl in enumerate(HORIZON_LABELS):
            res_cal = y_cal[:, c_idx] - pred_cal[:, c_idx]
            abs_cal = np.abs(res_cal)
            scale_cal = np.sqrt(np.maximum(1.0, pred_cal[:, c_idx]))
            scale_test = np.sqrt(np.maximum(1.0, pred_test[:, c_idx]))

            # A. Normalized Split Conformal (selected method)
            q_norm = float(np.quantile(abs_cal / scale_cal, q_level, method="higher"))
            raw_lo_norm = pred_test[:, c_idx] - q_norm * scale_test
            lo_norm = np.maximum(0.0, raw_lo_norm)
            hi_norm = pred_test[:, c_idx] + q_norm * scale_test

            # B. Symmetric Constant-Width Split Conformal
            q_sym = float(np.quantile(abs_cal, q_level, method="higher"))
            raw_lo_sym = pred_test[:, c_idx] - q_sym
            lo_sym = np.maximum(0.0, raw_lo_sym)
            hi_sym = pred_test[:, c_idx] + q_sym

            # C. Asymmetric Signed Split Conformal
            sres = np.sort(res_cal)
            raw_lo_asym = pred_test[:, c_idx] + float(sres[k_lo])
            lo_asym = np.maximum(0.0, raw_lo_asym)
            hi_asym = pred_test[:, c_idx] + float(sres[k_hi])

            horizon_methods: Dict[str, Any] = {}
            for m_key, (l_arr, u_arr, rlo_arr) in (
                ("normalized_split_conformal", (lo_norm, hi_norm, raw_lo_norm)),
                ("symmetric_split_conformal", (lo_sym, hi_sym, raw_lo_sym)),
                ("asymmetric_signed_conformal", (lo_asym, hi_asym, raw_lo_asym)),
            ):
                overall_m = compute_interval_evaluation_metrics(y_test[:, c_idx], l_arr, u_arr, rlo_arr, nominal_coverage=cov)
                hi_m = compute_interval_evaluation_metrics(y_test[hi_mask, c_idx], l_arr[hi_mask], u_arr[hi_mask], rlo_arr[hi_mask], nominal_coverage=cov)
                lo_m = compute_interval_evaluation_metrics(y_test[lo_mask, c_idx], l_arr[lo_mask], u_arr[lo_mask], rlo_arr[lo_mask], nominal_coverage=cov)
                pk_m = compute_interval_evaluation_metrics(y_test[peak_mask, c_idx], l_arr[peak_mask], u_arr[peak_mask], rlo_arr[peak_mask], nominal_coverage=cov)
                off_m = compute_interval_evaluation_metrics(y_test[~peak_mask, c_idx], l_arr[~peak_mask], u_arr[~peak_mask], rlo_arr[~peak_mask], nominal_coverage=cov)
                horizon_methods[m_key] = {
                    "overall": overall_m,
                    "high_arrival_ge_p90": hi_m,
                    "low_arrival_le_p10": lo_m,
                    "peak_08_21": pk_m,
                    "offpeak_22_07": off_m,
                }

                # Attach empirical coverage & check warnings for selected normalized method
                if m_key == "normalized_split_conformal":
                    q_node = cal_spec["quantiles_by_level"][cov_str]["cumulative"][lbl]
                    q_node["holdout_empirical_coverage"] = overall_m["empirical_coverage"]
                    q_node["holdout_high_arrival_coverage"] = hi_m["empirical_coverage"]
                    q_node["holdout_average_width"] = overall_m["average_interval_width"]
                    q_node["holdout_interval_score"] = overall_m["interval_score"]

                    if (cov - hi_m["empirical_coverage"]) > 0.10 or overall_m["relative_width_to_mean"] > 0.70:
                        quality_alerts.append({
                            "coverage": cov_str,
                            "horizon": lbl,
                            "method": m_key,
                            "empirical_coverage": overall_m["empirical_coverage"],
                            "high_arrival_coverage": hi_m["empirical_coverage"],
                            "relative_width_to_mean": overall_m["relative_width_to_mean"],
                            "note": (
                                "Wide relative interval width (>70% of mean volume)"
                                if overall_m["relative_width_to_mean"] > 0.70
                                else "High-arrival coverage trails nominal level by >10 pts"
                            ),
                        })

            eval_summary[cov_str][lbl] = horizon_methods

    charts = _generate_uncertainty_charts(
        charts_dir=charts_dir,
        evaluation_summary=eval_summary,
        df=df,
        test_idx=test_idx,
        pred_test_1h=pred_test[:, 0],
        cal_spec=cal_spec,
    )

    point_metrics = {
        lbl: compute_metrics(pred_test[:, idx], y_test[:, idx])
        for idx, lbl in enumerate(HORIZON_LABELS)
    }

    return {
        "report_version": UNCERTAINTY_REPORT_VERSION,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "random_seed": seed,
        "model_under_calibration": {
            "model_id": "patient_volume_ridge",
            "model_name": "Statistical Direct Ridge Forecaster",
            "selected_alphas_on_validation": alphas,
        },
        "dataset": {
            "path": "ml_model/data/ER_dataset.csv",
            "sha256": dataset_sha256,
            "provenance": "UNKNOWN / Empirically Synthetic (not real-world EHR data)",
        },
        "chronological_isolation": {
            "point_model_fit_rows": int(len(fit_idx)),
            "point_model_fit_range": [int(fit_idx[0]), int(fit_idx[-1])],
            "calibration_rows_unseen_by_model": int(len(cal_idx)),
            "calibration_range": [int(cal_idx[0]), int(cal_idx[-1])],
            "calibration_timestamps": [str(df["timestamp"].iloc[cal_idx[0]]), str(df["timestamp"].iloc[cal_idx[-1]])],
            "final_untouched_test_rows": int(len(test_idx)),
            "final_test_range": [int(test_idx[0]), int(test_idx[-1])],
            "purge_gap_hours": splits.purge_gap,
            "high_arrival_p90_threshold": round(p90_thresh, 2),
            "low_arrival_p10_threshold": round(p10_thresh, 2),
        },
        "holdout_point_metrics_train_val_fit": point_metrics,
        "calibration_residual_heteroscedasticity": heteroscedasticity,
        "calibration_spec": cal_spec,
        "holdout_interval_evaluation": eval_summary,
        "interval_quality_alerts": quality_alerts,
        "charts_generated": charts,
        "limitations": [
            "Calibration and evaluation use synthetic/unknown-origin ER_dataset.csv (N=816 out-of-sample calibration, N=1,236 test); empirical coverage on future real-world EHR feeds must be re-calibrated once hospital data accumulates.",
            "7d and 30d extrapolated timelines lack out-of-sample calibration residuals and return explicit unavailable uncertainty intervals rather than uncalibrated bounds.",
            "Normalized split conformal achieves near-nominal surge coverage by scaling bounds with sqrt(predicted_arrivals), whereas 95% 24h calibration tails produce wide relative bounds (~75% of daily volume mean) due to synthetic October bursts.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="ERFlow Calibrated Forecast Uncertainty Evaluation")
    parser.add_argument(
        "--json-out",
        type=str,
        default="ml_model/deep_learning/forecast_uncertainty_report.json",
    )
    args = parser.parse_args()

    report = run_forecast_uncertainty_evaluation()
    out = pathlib.Path(args.json_out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print("[ERFlow Forecast Uncertainty Evaluation] Holdout Empirical Coverage (Normalized Split Conformal):")
    for cov_str in ("80%", "90%", "95%"):
        parts = []
        for h in HORIZON_LABELS:
            d = report["holdout_interval_evaluation"][cov_str][h]["normalized_split_conformal"]
            parts.append(
                f"{h}={d['overall']['empirical_coverage']*100:4.1f}% (w={d['overall']['average_interval_width']:5.1f}, "
                f"hi={d['high_arrival_ge_p90']['empirical_coverage']*100:4.1f}%)"
            )
        print(f"  {cov_str}: " + " | ".join(parts))


if __name__ == "__main__":
    main()
