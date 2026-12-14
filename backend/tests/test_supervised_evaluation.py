"""Regression and leakage tests for ERFlow XGBoost comparative evaluation."""

from __future__ import annotations

import json
import pathlib
import sys

import numpy as np
import pandas as pd

PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.utils.supervised_evaluation import (
    CROWDING_CLASSES,
    SUPERVISED_FEATURE_COLUMNS,
    RuleBasedCrowdingBaseline,
    audit_artifact_random_split_leakage,
    build_training_only_preprocessor,
    run_supervised_comparative_evaluation,
)


def _load_supervised_df() -> pd.DataFrame:
    df = pd.read_csv(PROJECT_ROOT / "ml_model" / "data" / "ER_dataset.csv")
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    return df.sort_values("timestamp").reset_index(drop=True)


def test_audit_artifact_random_split_leakage_detects_random80() -> None:
    df = _load_supervised_df()
    audit = audit_artifact_random_split_leakage(df, PROJECT_ROOT / "ml_model" / "supervised")

    assert audit["random80_seed42_detected"] is True
    assert audit["preprocessor_median_max_diff_vs_random80_seed42"] < 1e-6
    assert audit["preprocessor_median_max_diff_vs_chronological80"] > 0.5
    assert audit["chronological_test_rows_contaminated_in_saved_artifacts"] > 1000
    assert audit["chronological_test_contamination_pct"] > 75.0


def test_training_only_preprocessor_and_rule_baseline_zero_test_leakage() -> None:
    df = _load_supervised_df()
    feat_cols = list(SUPERVISED_FEATURE_COLUMNS)

    df_corrupt = df.copy()
    df_corrupt.loc[7008:, "patients_waiting"] = 9999.0
    df_corrupt.loc[7008:, "occupancy_percent"] = 9999.0
    df_corrupt.loc[7008:, "available_doctors"] = 999.0

    prep_clean = build_training_only_preprocessor()
    X_clean = prep_clean.fit_transform(df.iloc[:7008][feat_cols])

    prep_corrupt = build_training_only_preprocessor()
    X_corrupt = prep_corrupt.fit_transform(df_corrupt.iloc[:7008][feat_cols])
    np.testing.assert_array_equal(X_clean, X_corrupt)

    y_trva = df.iloc[:7008]["crowding_level"].map({c: i for i, c in enumerate(CROWDING_CLASSES)}).to_numpy()
    rule_clean = RuleBasedCrowdingBaseline().fit(df.iloc[:7008], y_trva)
    rule_corrupt = RuleBasedCrowdingBaseline().fit(df_corrupt.iloc[:7008], y_trva)
    assert rule_clean.cutoffs == rule_corrupt.cutoffs
    assert rule_clean.occ_weight == rule_corrupt.occ_weight
    assert rule_clean.wait_slope == rule_corrupt.wait_slope


def test_supervised_comparative_evaluation_report_and_baselines() -> None:
    json_path = PROJECT_ROOT / "ml_model" / "supervised" / "supervised_comparative_evaluation.json"
    if json_path.exists():
        report = json.loads(json_path.read_text(encoding="utf-8"))
    else:
        report = run_supervised_comparative_evaluation(PROJECT_ROOT, seed=42)

    # 1. Strict chronological split integrity
    sp = report["splits"]
    assert sp["train"]["range"] == [0, 5255]
    assert sp["validation"]["range"] == [5256, 7007]
    assert sp["final_test"]["range"] == [7008, 8759]
    assert sp["train"]["end_ts"] < sp["validation"]["start_ts"]
    assert sp["validation"]["end_ts"] < sp["final_test"]["start_ts"]
    assert report["artifact_and_leakage_audit"]["crowding_deterministic_formula_match_rate"] == 1.0

    # 2. Classification completeness & comparison integrity
    cls_res = report["crowding_classification_test_results"]
    expected_cls_models = {
        "majority_baseline",
        "stratified_baseline",
        "rule_based_baseline",
        "decision_tree_tuned",
        "logistic_regression_tuned",
        "logistic_regression_balanced",
        "xgb_chronological_tuned",
        "xgb_chronological_balanced",
        "xgb_calibrated_isotonic",
        "xgb_persisted_artifact_audited",
    }
    assert expected_cls_models.issubset(cls_res.keys())
    for key in expected_cls_models:
        m = cls_res[key]
        assert sum(sum(row) for row in m["confusion_matrix"]) == 1752
        for field in (
            "accuracy",
            "balanced_accuracy",
            "macro_f1",
            "weighted_f1",
            "roc_auc_ovr_macro",
            "pr_auc_macro",
            "ece_10bin",
            "multiclass_brier_score",
        ):
            assert field in m

    assert cls_res["logistic_regression_tuned"]["macro_f1"] >= cls_res["xgb_chronological_tuned"]["macro_f1"]
    assert cls_res["xgb_chronological_tuned"]["macro_f1"] > cls_res["majority_baseline"]["macro_f1"] + 0.70
    assert cls_res["rule_based_baseline"]["macro_f1"] > cls_res["stratified_baseline"]["macro_f1"] + 0.50

    # 3. Regression completeness & Linear/Ridge advantage over chronological XGBRegressor
    reg_res = report["waiting_time_regression_test_results"]
    expected_reg_models = {
        "mean_baseline",
        "median_baseline",
        "linear_regression_raw",
        "linear_regression_clipped",
        "ridge_tuned_raw",
        "ridge_tuned_clipped",
        "decision_tree_tuned",
        "xgb_chronological_tuned",
        "xgb_persisted_artifact_audited",
    }
    assert expected_reg_models.issubset(reg_res.keys())
    assert reg_res["linear_regression_clipped"]["mae"] < reg_res["xgb_chronological_tuned"]["mae"]
    assert reg_res["ridge_tuned_clipped"]["r2"] > reg_res["xgb_chronological_tuned"]["r2"]
    assert reg_res["xgb_chronological_tuned"]["mae"] < reg_res["mean_baseline"]["mae"] * 0.25

    # 4. Critical threshold trade-off monotonicity & generated charts
    tradeoffs = report["critical_threshold_tradeoffs"]
    assert [t["critical_prob_threshold"] for t in tradeoffs] == [0.3, 0.4, 0.5, 0.6, 0.7]
    for i in range(len(tradeoffs) - 1):
        assert tradeoffs[i]["recall"] >= tradeoffs[i + 1]["recall"]
        assert tradeoffs[i]["precision"] <= tradeoffs[i + 1]["precision"]

    for rel_chart in report["charts_generated"]:
        p = PROJECT_ROOT / rel_chart
        assert p.exists() and p.stat().st_size > 10_000
