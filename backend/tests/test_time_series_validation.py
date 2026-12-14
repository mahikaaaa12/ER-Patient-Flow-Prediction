"""Regression, anti-leakage, and reproducibility tests for ERFlow time-series validation."""

import hashlib
import json
import pathlib

import numpy as np
import pandas as pd
import pytest

from backend.utils.time_series_validation import (
    FEATURE_SCHEMA_VERSION,
    HORIZON_LABELS,
    HORIZONS,
    PIPELINE_VERSION,
    ChronologicalSplits,
    MissingTimestampError,
    TimeSeriesLeakageError,
    build_horizon_targets,
    compute_segmented_metrics,
    create_chronological_splits,
    fit_statistical_ridge_models,
    generate_walk_forward_folds,
    predict_baselines,
    predict_lstm_variants,
    predict_statistical_ridge_models,
    tune_ridge_alphas_on_validation,
    validate_and_align_series,
    verify_no_split_leakage,
)

PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[2]
DATASET_PATH = PROJECT_ROOT / "ml_model" / "data" / "ER_dataset.csv"
CHECKPOINT_DIR = PROJECT_ROOT / "ml_model" / "deep_learning"
REPORT_PATH = CHECKPOINT_DIR / "time_series_validation_report.json"


def _make_synthetic_hourly_df(rows: int = 1200) -> pd.DataFrame:
    ts = pd.date_range("2025-01-01 00:00:00", periods=rows, freq="h")
    idx = np.arange(rows, dtype=np.float64)
    rates = 25.0 + 8.0 * np.sin(2.0 * np.pi * (idx % 24) / 24.0) + 0.01 * idx
    return pd.DataFrame({
        "timestamp": ts.strftime("%Y-%m-%d %H:%M:%S"),
        "arrival_rate": rates,
        "hour_of_day": ts.hour,
        "day_of_week": ts.dayofweek,
        "month": ts.month,
    })


def test_validate_and_align_series_rejects_gaps_duplicates_and_non_monotonic():
    base = _make_synthetic_hourly_df(100)
    clean_df, report = validate_and_align_series(base, strict_continuity=True)
    assert report.is_contiguous is True
    assert report.missing_gaps_count == 0
    assert report.row_count == 100
    assert len(clean_df) == 100

    # Non-monotonic timestamps must raise
    shuffled = base.iloc[[0, 2, 1] + list(range(3, 100))].copy()
    with pytest.raises(MissingTimestampError, match="monotonically"):
        validate_and_align_series(shuffled, strict_continuity=True)

    # Duplicate timestamps must raise
    dup = pd.concat([base.iloc[:5], base.iloc[4:5], base.iloc[5:]], ignore_index=True)
    with pytest.raises(MissingTimestampError, match="duplicate"):
        validate_and_align_series(dup, strict_continuity=True)

    # Missing hourly row raises in strict_continuity=True, isolates runs in False
    gapped = base.drop(index=[40]).reset_index(drop=True)
    with pytest.raises(MissingTimestampError, match="missing hourly"):
        validate_and_align_series(gapped, strict_continuity=True)

    tolerant_df, gap_report = validate_and_align_series(gapped, strict_continuity=False)
    assert gap_report.is_contiguous is False
    assert gap_report.missing_gaps_count == 1
    assert tolerant_df["_contiguous_run_id"].iloc[39] == 0
    assert tolerant_df["_contiguous_run_id"].iloc[40] == 1


def test_four_way_chronological_splits_and_purge_gap_enforcement():
    df, _ = validate_and_align_series(_make_synthetic_hourly_df(1600), strict_continuity=True)

    # purge_gap < max_horizon violates causal boundary and must raise
    with pytest.raises(TimeSeriesLeakageError, match="purge_gap"):
        create_chronological_splits(df, history_length=168, max_horizon=24, purge_gap=23)

    splits = create_chronological_splits(
        df,
        history_length=168,
        max_horizon=24,
        train_frac=0.60,
        val_frac=0.15,
        cal_frac=0.10,
        test_frac=0.15,
        purge_gap=24,
    )
    verify_no_split_leakage(splits)

    assert len(splits.train) > 0
    assert len(splits.validation) > 0
    assert len(splits.calibration) > 0
    assert len(splits.final_test) > 0

    # No target row touched by an earlier split may meet or exceed the next split's first anchor
    assert splits.train[-1] + 24 < splits.validation[0]
    assert splits.validation[-1] + 24 < splits.calibration[0]
    assert splits.calibration[-1] + 24 < splits.final_test[0]

    # Tampered overlapping split triggers TimeSeriesLeakageError
    bad_splits = ChronologicalSplits(
        train=splits.train,
        validation=np.arange(splits.train[-1] + 10, splits.train[-1] + 50, dtype=np.int64),
        calibration=splits.calibration,
        final_test=splits.final_test,
        history_length=168,
        max_horizon=24,
        purge_gap=24,
        train_raw_end_idx=splits.train_raw_end_idx,
        val_raw_end_idx=splits.val_raw_end_idx,
        cal_raw_end_idx=splits.cal_raw_end_idx,
    )
    with pytest.raises(TimeSeriesLeakageError, match="Target leakage"):
        verify_no_split_leakage(bad_splits)


def test_expanding_and_rolling_walk_forward_fold_boundaries():
    df, _ = validate_and_align_series(_make_synthetic_hourly_df(3200), strict_continuity=True)
    max_pre_test = 2700

    expanding = generate_walk_forward_folds(
        df,
        strategy="expanding",
        history_length=336,
        max_horizon=24,
        initial_train_size=1000,
        eval_window_size=360,
        step_size=360,
        purge_gap=24,
        max_eval_end_idx=max_pre_test,
    )
    assert len(expanding) >= 3
    train_sizes_exp = [f.train_end_idx - f.train_start_idx for f in expanding]
    assert train_sizes_exp == sorted(train_sizes_exp)
    assert train_sizes_exp[-1] > train_sizes_exp[0]
    for f in expanding:
        assert f.train_start_idx == 335
        assert f.train_end_idx + 24 <= f.eval_start_idx
        assert f.eval_end_idx <= max_pre_test

    rolling = generate_walk_forward_folds(
        df,
        strategy="rolling",
        history_length=336,
        max_horizon=24,
        initial_train_size=800,
        rolling_train_size=800,
        eval_window_size=360,
        step_size=360,
        purge_gap=24,
        max_eval_end_idx=max_pre_test,
    )
    assert len(rolling) >= 3
    for f in rolling:
        assert (f.train_end_idx - f.train_start_idx) == 800
        assert f.train_end_idx + 24 <= f.eval_start_idx
        assert f.eval_end_idx <= max_pre_test
    assert rolling[1].train_start_idx > rolling[0].train_start_idx


def test_no_future_data_leakage_across_scaling_selection_tuning_and_lstm():
    raw_df = pd.read_csv(DATASET_PATH)
    df, _ = validate_and_align_series(raw_df, strict_continuity=True)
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

    # Corrupt everything at or after validation start -> training fit, feature mask & quantiles must be bit-identical
    df_corrupt_after_train = df.copy()
    df_corrupt_after_train.loc[int(splits.train[-1]) + 25 :, "arrival_rate"] = 999999.0

    alphas = {"1h": 100.0, "3h": 100.0, "6h": 100.0, "24h": 100.0}
    fit_clean = fit_statistical_ridge_models(df, splits.train, alphas_by_horizon=alphas, feature_select_corr_min=0.05)
    fit_corrupt = fit_statistical_ridge_models(
        df_corrupt_after_train, splits.train, alphas_by_horizon=alphas, feature_select_corr_min=0.05
    )

    for lbl in HORIZON_LABELS:
        assert np.array_equal(fit_clean[lbl]["feature_mask"], fit_corrupt[lbl]["feature_mask"])
        assert np.array_equal(fit_clean[lbl]["scaler"].mean_, fit_corrupt[lbl]["scaler"].mean_)
        assert np.array_equal(fit_clean[lbl]["scaler"].scale_, fit_corrupt[lbl]["scaler"].scale_)
        assert np.array_equal(fit_clean[lbl]["model"].coef_, fit_corrupt[lbl]["model"].coef_)

    # Corrupt everything at or after calibration start -> tuning + validation predictions bit-identical
    df_corrupt_after_val = df.copy()
    df_corrupt_after_val.loc[int(splits.validation[-1]) + 25 :, "arrival_rate"] = 999999.0

    tuned_clean = tune_ridge_alphas_on_validation(df, splits.train, splits.validation)
    tuned_corrupt = tune_ridge_alphas_on_validation(df_corrupt_after_val, splits.train, splits.validation)
    assert tuned_clean == tuned_corrupt

    preds_val_clean = predict_statistical_ridge_models(df, fit_clean, splits.validation)
    preds_val_corrupt = predict_statistical_ridge_models(df_corrupt_after_val, fit_corrupt, splits.validation)
    assert np.array_equal(preds_val_clean, preds_val_corrupt)

    # Corrupt future rows beyond LSTM eval slice -> direct & recursive LSTM outputs remain bit-identical
    sub_idx = splits.validation[:12]
    df_corrupt_after_lstm = df.copy()
    df_corrupt_after_lstm.loc[int(sub_idx[-1]) + 1 :, "arrival_rate"] = 999999.0

    lstm_clean = predict_lstm_variants(df, sub_idx, CHECKPOINT_DIR, include_recursive=True)
    lstm_corrupt = predict_lstm_variants(df_corrupt_after_lstm, sub_idx, CHECKPOINT_DIR, include_recursive=True)
    for k in ("lstm_prod_runtime", "lstm_train_aligned", "lstm_recursive_prod"):
        assert np.array_equal(lstm_clean[k], lstm_corrupt[k])


def test_horizon_targets_and_segmented_metrics_alignment():
    df, _ = validate_and_align_series(_make_synthetic_hourly_df(600), strict_continuity=True)
    anchors = np.array([200, 224, 248, 272, 296], dtype=np.int64)
    y = build_horizon_targets(df, anchors)
    rates = df["arrival_rate"].to_numpy()
    for row_i, anchor in enumerate(anchors):
        for col_i, h in enumerate(HORIZONS):
            assert y[row_i, col_i] == pytest.approx(rates[anchor + 1 : anchor + 1 + h].sum())

    # Segmented metrics must include peak/offpeak, day of week, hour of day, P90 & P10 regimes
    eval_anchors = np.arange(200, 440, dtype=np.int64)
    y_eval = build_horizon_targets(df, eval_anchors)
    preds = y_eval * 1.05 + 0.5
    seg = compute_segmented_metrics(
        df,
        eval_anchors,
        preds,
        y_eval,
        low_threshold_1h=float(np.percentile(y_eval[:, 0], 10)),
        high_threshold_1h=float(np.percentile(y_eval[:, 0], 90)),
    )
    assert set(seg["horizons"].keys()) == set(HORIZON_LABELS)
    assert seg["non_overlapping_24h"]["windows"] == 10
    assert "peak_08_21" in seg["slices"]["peak_vs_offpeak"]
    assert "offpeak_22_07" in seg["slices"]["peak_vs_offpeak"]
    assert seg["slices"]["arrival_regimes"]["threshold_source"] == "training_split_quantiles"
    assert seg["slices"]["arrival_regimes"]["high_arrival_ge_p90"]["count"] > 0
    assert seg["slices"]["arrival_regimes"]["low_arrival_le_p10"]["count"] > 0


def test_report_artifact_schema_sha256_and_determinism():
    assert REPORT_PATH.exists(), "Run `python -m backend.utils.time_series_validation` first."
    report = json.loads(REPORT_PATH.read_text(encoding="utf-8"))

    assert report["pipeline_version"] == PIPELINE_VERSION
    assert report["feature_schemas"]["validation_schema_version"] == FEATURE_SCHEMA_VERSION
    assert report["random_seed"] == 42
    assert report["feature_schemas"]["purge_gap_hours"] >= 24

    expected_sha256 = hashlib.sha256(DATASET_PATH.read_bytes()).hexdigest()
    assert report["dataset"]["sha256"] == expected_sha256
    assert report["dataset"]["is_contiguous_hourly"] is True
    assert "not real-world EHR" in report["dataset"]["provenance"]

    # Walk-forward & holdout benchmark findings verified
    ridge_test = report["final_untouched_test"]["statistical_direct_ridge"]["horizons"]
    lstm_prod_test = report["final_untouched_test"]["lstm_prod_runtime"]["horizons"]
    for lbl in HORIZON_LABELS:
        assert ridge_test[lbl]["mae"] < lstm_prod_test[lbl]["mae"]

    assert report["walk_forward_expanding"]["folds_count"] >= 4
    assert report["walk_forward_rolling"]["folds_count"] >= 4

    # Verify deterministic repeatability of baselines + Ridge predictions on ER_dataset splits
    df, _ = validate_and_align_series(pd.read_csv(DATASET_PATH), strict_continuity=True)
    splits = create_chronological_splits(df, history_length=336, max_horizon=24, purge_gap=24)
    alphas_1 = tune_ridge_alphas_on_validation(df, splits.train, splits.validation)
    alphas_2 = tune_ridge_alphas_on_validation(df, splits.train, splits.validation)
    assert alphas_1 == alphas_2

    base_1 = predict_baselines(df, splits.cal_raw_end_idx, splits.final_test)
    base_2 = predict_baselines(df, splits.cal_raw_end_idx, splits.final_test)
    for k in base_1:
        assert np.array_equal(base_1[k], base_2[k])
