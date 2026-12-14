"""Automated regression tests preventing target/oracle leakage and verifying provenance & ablations."""

from __future__ import annotations

import json
import pathlib
import sys

import pytest

PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.services.model_manifest import SUPERVISED_FEATURE_COLUMNS, UNSUPERVISED_FEATURE_COLUMNS
from backend.utils.forecasting_models import RIDGE_FEATURE_NAMES_168H, build_168h_ridge_features
from backend.utils.leakage_audit import (
    LeakageViolationError,
    _fit_and_eval_ablation_preprocessor,
    assert_no_forbidden_leakage_features,
    run_comprehensive_leakage_audit,
    verify_training_inference_parity,
)


def test_leakage_guard_rejects_target_oracle_future_and_strict_proxies() -> None:
    # 1. Valid production feature sets pass standard check
    assert_no_forbidden_leakage_features(SUPERVISED_FEATURE_COLUMNS, "crowding_classifier")
    assert_no_forbidden_leakage_features(SUPERVISED_FEATURE_COLUMNS, "waiting_time_regressor")
    assert_no_forbidden_leakage_features(UNSUPERVISED_FEATURE_COLUMNS, "surge_detector")
    assert_no_forbidden_leakage_features(UNSUPERVISED_FEATURE_COLUMNS, "flow_pattern_clusterer")
    assert_no_forbidden_leakage_features(RIDGE_FEATURE_NAMES_168H, "arrival_forecaster")

    # 2. Oracle & direct target leakage columns must raise LeakageViolationError
    for bad_col in (
        "arrival_rate_base",
        "is_surge",
        "crowding_level",
        "waiting_time_minutes",
        "flow_pattern_type",
        "target_1h",
        "future_arrival_3h",
        "timestamp",
    ):
        with pytest.raises(LeakageViolationError):
            assert_no_forbidden_leakage_features([*SUPERVISED_FEATURE_COLUMNS, bad_col], "crowding_classifier")

    # 3. Direct surge oracle arrival_rate_base blocked for surge detector
    with pytest.raises(LeakageViolationError):
        assert_no_forbidden_leakage_features([*UNSUPERVISED_FEATURE_COLUMNS, "arrival_rate_base"], "surge_detector")

    # 4. Forecaster blocks synchronous occupancy/wait queue variables
    with pytest.raises(LeakageViolationError):
        assert_no_forbidden_leakage_features([*RIDGE_FEATURE_NAMES_168H, "occupancy_percent"], "arrival_forecaster")

    # 5. Strict proxy guard catches formula component & collinear queue proxies on crowding_classifier
    with pytest.raises(LeakageViolationError):
        assert_no_forbidden_leakage_features(SUPERVISED_FEATURE_COLUMNS, "crowding_classifier", strict_target_proxies=True)


def test_training_inference_feature_parity_and_availability() -> None:
    parity = verify_training_inference_parity(PROJECT_ROOT)
    assert parity["supervised_schema_parity"] is True
    assert parity["unsupervised_schema_parity"] is True
    assert parity["ridge_forecast_schema_parity"] is True
    assert parity["supervised_missing_at_inference"] == []
    assert parity["unsupervised_missing_at_inference"] == []
    assert parity["all_supervised_features_derivable_from_hospital_state"] is True
    assert parity["all_unsupervised_features_derivable_from_hospital_state"] is True


def test_leakage_audit_report_reconstructions_and_ablation_drop() -> None:
    json_path = PROJECT_ROOT / "ml_model" / "supervised" / "target_leakage_audit.json"
    if json_path.exists():
        report = json.loads(json_path.read_text(encoding="utf-8"))
    else:
        report = run_comprehensive_leakage_audit(PROJECT_ROOT)

    rec = report["deterministic_reconstructions"]
    assert rec["occupancy_formula_match_rate"] == 1.0
    assert rec["crowding_level_formula_match_rate"] == 1.0
    assert rec["flow_pattern_type_formula_match_rate"] == 1.0
    assert rec["non_surge_arrival_equals_base_rate"] == 1.0

    # Feature ablation proves severe drop when queue/occupancy proxies + arrival_rate are removed
    crowd = report["ablation_experiments"]["crowding_classifier"]
    assert crowd["all_16_current_features"]["xgb_macro_f1"] > 0.90
    assert crowd["no_queue_or_occupancy_proxies_12"]["xgb_macro_f1"] < crowd["all_16_current_features"]["xgb_macro_f1"] - 0.05
    assert crowd["roster_acuity_calendar_11"]["xgb_macro_f1"] < 0.65
    assert crowd["calendar_only_6"]["xgb_accuracy"] < 0.60

    wait = report["ablation_experiments"]["waiting_time_regressor"]
    assert wait["all_16_current_features"]["linear_clipped_mae"] < 4.5
    assert wait["no_queue_or_occupancy_proxies_12"]["linear_clipped_mae"] > wait["all_16_current_features"]["linear_clipped_mae"]
    assert wait["roster_acuity_calendar_11"]["xgb_clipped_mae"] > 10.0

    chart = PROJECT_ROOT / report["chart_generated"]
    assert chart.exists() and chart.stat().st_size > 10_000


def test_scaling_and_future_corruption_invariance() -> None:
    import numpy as np
    import pandas as pd

    df = pd.read_csv(PROJECT_ROOT / "ml_model" / "data" / "ER_dataset.csv")
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df = df.sort_values("timestamp").reset_index(drop=True)

    df_corrupt = df.copy()
    df_corrupt.loc[7008:, "patients_waiting"] = 99999.0
    df_corrupt.loc[7008:, "arrival_rate"] = 99999.0

    X_tr_clean, _ = _fit_and_eval_ablation_preprocessor(df.iloc[:7008], df.iloc[7008:], SUPERVISED_FEATURE_COLUMNS)
    X_tr_corrupt, _ = _fit_and_eval_ablation_preprocessor(df_corrupt.iloc[:7008], df_corrupt.iloc[7008:], SUPERVISED_FEATURE_COLUMNS)
    np.testing.assert_array_equal(X_tr_clean, X_tr_corrupt)

    # Direct Ridge features at t=7000 depend strictly on [t-167 .. t] with zero future leakage
    v_clean = build_168h_ridge_features(
        df["arrival_rate"].iloc[7000 - 167 : 7001].to_numpy(),
        int(df["hour_of_day"].iloc[7000]),
        int(df["day_of_week"].iloc[7000]),
        int(df["month"].iloc[7000]),
    )
    v_corrupt = build_168h_ridge_features(
        df_corrupt["arrival_rate"].iloc[7000 - 167 : 7001].to_numpy(),
        int(df_corrupt["hour_of_day"].iloc[7000]),
        int(df_corrupt["day_of_week"].iloc[7000]),
        int(df_corrupt["month"].iloc[7000]),
    )
    np.testing.assert_array_equal(v_clean, v_corrupt)
