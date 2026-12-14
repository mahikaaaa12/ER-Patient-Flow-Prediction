import json
from pathlib import Path

import numpy as np
import pandas as pd

from backend.utils.lstm_evaluation import (
    TEST_END_INCLUSIVE_IDX,
    TEST_START_IDX,
    TRAIN_START_IDX,
    VAL_START_IDX,
    batch_predict_lstm_direct,
    build_lstm_feature_table,
    compute_metrics,
    fit_and_predict_statistical_ridge,
    load_lstm_checkpoint,
)


PROJECT_ROOT = Path(__file__).resolve().parents[2]
EVAL_JSON_PATH = PROJECT_ROOT / "ml_model" / "deep_learning" / "lstm_comparative_evaluation.json"


def test_chronological_splits_have_no_overlap_and_match_holdout_csv():
    df = pd.read_csv(PROJECT_ROOT / "ml_model" / "data" / "ER_dataset.csv")
    csv_res = pd.read_csv(PROJECT_ROOT / "ml_model" / "deep_learning" / "lstm_test_results.csv")

    assert TRAIN_START_IDX < VAL_START_IDX < TEST_START_IDX <= TEST_END_INCLUSIVE_IDX
    assert TEST_END_INCLUSIVE_IDX - TEST_START_IDX + 1 == len(csv_res) == 1286
    assert str(df["timestamp"].iloc[TEST_START_IDX]) == str(csv_res["timestamp"].iloc[0])
    assert str(df["timestamp"].iloc[TEST_END_INCLUSIVE_IDX]) == str(csv_res["timestamp"].iloc[-1])


def test_training_alignment_bug_reproduces_csv_and_differs_from_prod_alignment():
    df = pd.read_csv(PROJECT_ROOT / "ml_model" / "data" / "ER_dataset.csv")
    csv_res = pd.read_csv(PROJECT_ROOT / "ml_model" / "deep_learning" / "lstm_test_results.csv")
    model, fs, ts = load_lstm_checkpoint(PROJECT_ROOT / "ml_model" / "deep_learning")

    subset_indices = np.arange(TEST_START_IDX, TEST_START_IDX + 15)
    csv_preds = csv_res[["predicted_1h", "predicted_3h", "predicted_6h", "predicted_24h"]].iloc[:15].to_numpy()

    fdf_train_style = build_lstm_feature_table(df, shift_rolling=True)
    pred_train_aligned = batch_predict_lstm_direct(model, fs, ts, fdf_train_style, subset_indices, end_offset=-1)
    assert np.max(np.abs(np.round(pred_train_aligned) - csv_preds)) == 0.0

    fdf_prod_style = build_lstm_feature_table(df, shift_rolling=False)
    pred_prod_aligned = batch_predict_lstm_direct(model, fs, ts, fdf_prod_style, subset_indices, end_offset=0)
    # Unshifted end_offset=0 differs meaningfully from CSV training alignment
    assert np.mean(np.abs(pred_prod_aligned - csv_preds)) > 2.0


def test_statistical_ridge_beats_production_lstm_on_identical_test_windows():
    df = pd.read_csv(PROJECT_ROOT / "ml_model" / "data" / "ER_dataset.csv")
    rates = df["arrival_rate"].astype(float).to_numpy()
    val_indices = np.arange(VAL_START_IDX, TEST_START_IDX)
    test_indices = np.arange(TEST_START_IDX, TEST_END_INCLUSIVE_IDX + 1)
    y_test = np.column_stack([
        np.array([sum(rates[i + 1 : i + 1 + h]) for i in test_indices], dtype=np.float64)
        for h in (1, 3, 6, 24)
    ])

    _, ridge_test, selected_alphas = fit_and_predict_statistical_ridge(df, test_indices, val_indices)
    assert set(selected_alphas.keys()) == {"1h", "3h", "6h", "24h"}

    model, fs, ts = load_lstm_checkpoint(PROJECT_ROOT / "ml_model" / "deep_learning")
    fdf_prod = build_lstm_feature_table(df, shift_rolling=False)
    # Direct evaluation on identical full 1,286 test windows (~0.4s)
    lstm_prod = batch_predict_lstm_direct(model, fs, ts, fdf_prod, test_indices, end_offset=0)

    for idx, horizon in enumerate(("1h", "3h", "6h", "24h")):
        m_ridge = compute_metrics(ridge_test[:, idx], y_test[:, idx])
        m_lstm = compute_metrics(lstm_prod[:, idx], y_test[:, idx])
        assert m_ridge["mae"] < m_lstm["mae"], f"Expected Ridge < Prod LSTM MAE at {horizon}"
        assert m_ridge["rmse"] < m_lstm["rmse"], f"Expected Ridge < Prod LSTM RMSE at {horizon}"


def test_saved_evaluation_report_contains_all_baselines_metrics_and_honest_verdict():
    assert EVAL_JSON_PATH.exists()
    data = json.loads(EVAL_JSON_PATH.read_text(encoding="utf-8"))

    required_models = {
        "lstm_recorded_csv",
        "lstm_current_train_aligned",
        "lstm_current_prod_runtime",
        "lstm_current_recursive_prod",
        "baseline_persistence",
        "baseline_seasonal_naive_24h",
        "baseline_seasonal_naive_168h",
        "baseline_historical_hourly_avg",
        "baseline_historical_hour_dow_avg",
        "statistical_direct_ridge",
    }
    assert required_models.issubset(set(data["final_test_metrics"].keys()))

    for name in required_models:
        entry = data["final_test_metrics"][name]
        assert entry["non_overlapping_24h"]["windows"] == 54
        for hz in ("1h", "3h", "6h", "24h"):
            metrics = entry["horizons"][hz]
            for metric_key in ("mae", "rmse", "mape_pct", "smape_pct", "bias"):
                assert metric_key in metrics
        slices = entry["slices"]
        assert "by_hour_of_day" in slices and len(slices["by_hour_of_day"]) == 24
        assert "by_day_of_week" in slices and len(slices["by_day_of_week"]) == 7
        assert "high_arrival_periods" in slices

    assert data["pipeline_audit_findings"]["training_sequence_offset_bug"]["detected"] is True
    assert data["pipeline_audit_findings"]["scaler_leakage_check"]["global_scaler_leakage_detected"] is False
    assert data["model_selection_recommendation"]["production_lstm_beats_all_baselines"] is False
    assert data["final_test_metrics"]["lstm_recorded_csv"]["horizons"]["1h"]["mae"] == 3.39
