"""Comprehensive Target-Generation, Feature Provenance, Leakage Audit & Ablation Pipeline.

Performs automated structural leakage detection, empirical target reconstruction
checks, training-vs-inference feature parity verification, and chronological
feature ablation experiments (Train+Val 0..7007 -> Final Untouched Test 7008..8759).

Usage:
    python -m backend.utils.leakage_audit --json-out ml_model/supervised/target_leakage_audit.json
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import pathlib
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import joblib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LinearRegression, LogisticRegression
from sklearn.metrics import accuracy_score, f1_score, mean_absolute_error, r2_score, root_mean_squared_error
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from ..schemas.hospital_state import HospitalState
from ..services.model_manifest import SUPERVISED_FEATURE_COLUMNS, UNSUPERVISED_FEATURE_COLUMNS
from ..utils.forecasting_models import RIDGE_FEATURE_NAMES_168H

AUDIT_VERSION = "1.0.0"
TRAIN_VAL_END = 7008

# Strict target / oracle exclusion sets enforced on production pipelines
TARGET_COLUMNS: Tuple[str, ...] = (
    "waiting_time_minutes",
    "crowding_level",
    "is_surge",
    "flow_pattern_type",
)
ORACLE_OR_FUTURE_COLUMNS: Tuple[str, ...] = (
    "arrival_rate_base",
    "timestamp",
    "target_1h",
    "target_3h",
    "target_6h",
    "target_24h",
)

FORBIDDEN_BY_PIPELINE: Dict[str, frozenset[str]] = {
    "crowding_classifier": frozenset({*TARGET_COLUMNS, *ORACLE_OR_FUTURE_COLUMNS}),
    "waiting_time_regressor": frozenset({*TARGET_COLUMNS, *ORACLE_OR_FUTURE_COLUMNS}),
    "surge_detector": frozenset({"is_surge", "crowding_level", "flow_pattern_type", *ORACLE_OR_FUTURE_COLUMNS}),
    "flow_pattern_clusterer": frozenset({"is_surge", "crowding_level", "flow_pattern_type", *ORACLE_OR_FUTURE_COLUMNS}),
    "arrival_forecaster": frozenset({*TARGET_COLUMNS, *ORACLE_OR_FUTURE_COLUMNS, "occupancy_percent", "patients_waiting"}),
}

CROWDING_TARGET_PROXY_COLUMNS: frozenset[str] = frozenset({
    "occupancy_percent",
    "patients_waiting",
    "patients_per_bed",
    "patients_per_staff",
})

# Operational inputs directly suppliable via HospitalState at real inference time
HOSPITAL_STATE_FIELDS: frozenset[str] = frozenset(HospitalState.model_fields.keys())
DERIVABLE_AT_INFERENCE: frozenset[str] = frozenset({
    "hour_of_day",
    "day_of_week",
    "is_weekend",
    "month",
    "season",
    "time_period",
    "arrival_rate",
    "available_doctors",
    "available_nurses",
    "available_beds",
    "patients_waiting",
    "severity_level",
    "occupancy_percent",
    "waiting_time_minutes",
    "patients_per_bed",
    "staff_total",
    "patients_per_staff",
})


class LeakageViolationError(ValueError):
    """Raised when forbidden target, oracle, future, or un-available features enter a pipeline."""


def assert_no_forbidden_leakage_features(
    feature_columns: Sequence[str],
    pipeline_name: str,
    *,
    strict_target_proxies: bool = False,
) -> None:
    """Validate that a pipeline's feature list contains no forbidden leakage, oracle, or future columns."""
    if pipeline_name not in FORBIDDEN_BY_PIPELINE:
        raise ValueError(f"Unknown pipeline '{pipeline_name}'. Expected one of {sorted(FORBIDDEN_BY_PIPELINE)}")

    cols_set = set(feature_columns)
    forbidden = cols_set & FORBIDDEN_BY_PIPELINE[pipeline_name]
    if forbidden:
        raise LeakageViolationError(
            f"Pipeline '{pipeline_name}' contains forbidden target/oracle leakage columns: {sorted(forbidden)}"
        )

    for col in feature_columns:
        low = col.lower()
        if any(tok in low for tok in ("future", "target_", "lead_", "oracle", "_base")):
            raise LeakageViolationError(
                f"Pipeline '{pipeline_name}' contains future/target-like column name: '{col}'"
            )

    if strict_target_proxies and pipeline_name == "crowding_classifier":
        proxies = cols_set & CROWDING_TARGET_PROXY_COLUMNS
        if proxies:
            raise LeakageViolationError(
                f"Strict proxy guard triggered on '{pipeline_name}': {sorted(proxies)}"
            )


def _fit_and_eval_ablation_preprocessor(
    train_df: pd.DataFrame,
    test_df: pd.DataFrame,
    cols: Sequence[str],
) -> Tuple[np.ndarray, np.ndarray]:
    cat_cols = [c for c in cols if c in ("season", "time_period")]
    num_cols = [c for c in cols if c not in ("season", "time_period")]
    transformers = []
    if num_cols:
        transformers.append((
            "num",
            Pipeline([("imputer", SimpleImputer(strategy="median")), ("scaler", StandardScaler())]),
            num_cols,
        ))
    if cat_cols:
        transformers.append((
            "cat",
            Pipeline([("imputer", SimpleImputer(strategy="most_frequent")), ("ohe", OneHotEncoder(handle_unknown="ignore", sparse_output=False))]),
            cat_cols,
        ))
    prep = ColumnTransformer(transformers=transformers)
    X_tr = prep.fit_transform(train_df[list(cols)])
    X_te = prep.transform(test_df[list(cols)])
    return X_tr, X_te


def build_feature_provenance_matrix() -> List[Dict[str, str]]:
    """Classify all 22 ER_dataset.csv columns across A/B/C/D/E leakage categories."""
    return [
        {"column": "timestamp", "category": "A_LEGITIMATE_TIME_INDEX", "origin": "Hourly synthetic grid index", "inference_available": "Yes (request timestamp)", "leakage_risk": "Excluded from models; defines chronological order"},
        {"column": "hour_of_day", "category": "A_LEGITIMATE_CALENDAR", "origin": "Exact timestamp.hour", "inference_available": "Yes (HospitalState)", "leakage_risk": "None"},
        {"column": "day_of_week", "category": "A_LEGITIMATE_CALENDAR", "origin": "Exact timestamp.dayofweek", "inference_available": "Yes (HospitalState)", "leakage_risk": "None"},
        {"column": "is_weekend", "category": "A_LEGITIMATE_CALENDAR", "origin": "Exact day_of_week >= 5", "inference_available": "Yes (derived)", "leakage_risk": "None"},
        {"column": "month", "category": "A_LEGITIMATE_CALENDAR", "origin": "Exact timestamp.month", "inference_available": "Yes (HospitalState)", "leakage_risk": "None"},
        {"column": "season", "category": "A_LEGITIMATE_CALENDAR", "origin": "Exact map(month)", "inference_available": "Yes (derived)", "leakage_risk": "None"},
        {"column": "time_period", "category": "A_LEGITIMATE_CALENDAR", "origin": "Exact map(hour_of_day)", "inference_available": "Yes (derived)", "leakage_risk": "None"},
        {"column": "available_doctors", "category": "A_LEGITIMATE_ROSTER", "origin": "UNKNOWN (synthetic uniform/shift)", "inference_available": "Yes (HospitalState)", "leakage_risk": "None (shift supply input)"},
        {"column": "available_nurses", "category": "A_LEGITIMATE_ROSTER", "origin": "UNKNOWN (synthetic uniform/shift)", "inference_available": "Yes (HospitalState)", "leakage_risk": "None (shift supply input)"},
        {"column": "available_beds", "category": "A_LEGITIMATE_ROSTER", "origin": "UNKNOWN (synthetic uniform/shift)", "inference_available": "Yes (HospitalState)", "leakage_risk": "None (shift supply input)"},
        {"column": "staff_total", "category": "A_LEGITIMATE_ROSTER", "origin": "Exact available_doctors + available_nurses", "inference_available": "Yes (derived)", "leakage_risk": "Collinear sum of staffing counts"},
        {"column": "severity_level", "category": "A_LEGITIMATE_TRIAGE", "origin": "UNKNOWN (uniform {1..5})", "inference_available": "Yes (HospitalState)", "leakage_risk": "Moderate linear term (+4.0x) in synthetic wait time"},
        {"column": "arrival_rate", "category": "A_LEGITIMATE_TELEMETRY", "origin": "arrival_rate_base * shock (if surge)", "inference_available": "Yes (HospitalState & history <= t)", "leakage_risk": "Primary target for forecaster (lagged <= t) & statistical surge input"},
        {"column": "patients_waiting", "category": "B_TARGET_PROXY_CONCURRENT", "origin": "UNKNOWN (synthetic queue state)", "inference_available": "Yes (HospitalState snapshot)", "leakage_risk": "HIGH PROXY: r=0.9554 with waiting_time_minutes; drives 100% of synthetic occupancy_percent"},
        {"column": "occupancy_percent", "category": "B_TARGET_PROXY_FORMULA_COMPONENT", "origin": "100% int(min(100, floor(pw/(beds+10)*100)))", "inference_available": "Yes (HospitalState)", "leakage_risk": "CONFIRMED COMPONENT LEAK: 60% of deterministic crowding_level rule (0.6*occ + 0.4*wait)"},
        {"column": "patients_per_bed", "category": "B_TARGET_PROXY_DERIVED", "origin": "Exact pw / (available_beds + 1)", "inference_available": "Yes (derived)", "leakage_risk": "Deterministic collinear ratio duplicating patients_waiting/occupancy"},
        {"column": "patients_per_staff", "category": "B_TARGET_PROXY_DERIVED", "origin": "Exact pw / (staff_total + 1)", "inference_available": "Yes (derived)", "leakage_risk": "Deterministic collinear ratio (r=0.8679 with waiting_time_minutes)"},
        {"column": "waiting_time_minutes", "category": "C_TARGET_AND_D_CASCADED_POST_OUTCOME", "origin": "Linear 5-var eq + N(0,5) clipped [5,240]", "inference_available": "Optional (if omitted, predicted by XGB)", "leakage_risk": "Target for waiting_time_model; excluded from supervised inputs; 40% of crowding rule; predicted output cascaded into K-Means/Surge"},
        {"column": "crowding_level", "category": "C_DIRECT_TARGET", "origin": "100% rule(0.6*occ + 0.4*wait)", "inference_available": "No (predicted target)", "leakage_risk": "Target for crowding_model; strictly excluded from all inputs"},
        {"column": "is_surge", "category": "C_DIRECT_TARGET", "origin": "15 contiguous 3-6h shock blocks (1.67x-2.60x)", "inference_available": "No (predicted target)", "leakage_risk": "Target/ground truth for surge detection; strictly excluded from inputs"},
        {"column": "arrival_rate_base", "category": "C_DIRECT_ORACLE_LEAKAGE", "origin": "Base pre-shock Poisson demand", "inference_available": "NO (UNOBSERVABLE IN REAL ER)", "leakage_risk": "CONFIRMED ORACLE LEAK for is_surge if ever included (100% arrival_rate==base iff non-surge); strictly excluded"},
        {"column": "flow_pattern_type", "category": "C_DETERMINISTIC_SYNTHETIC_LABEL", "origin": "100% rule(occ, waiting_time_minutes)", "inference_available": "No", "leakage_risk": "Excluded from K-Means (kmeans clusters without labels)"},
    ]


def verify_training_inference_parity(root: pathlib.Path) -> Dict[str, Any]:
    """Verify saved runtime model artifact schemas match backend inference feature builders identically."""
    prep = joblib.load(root / "backend" / "artifacts" / "supervised" / "preprocessor_reg.pkl")
    unsupervised_scaler = joblib.load(root / "backend" / "artifacts" / "unsupervised" / "unsupervised_scaler.joblib")
    ridge_bundle = joblib.load(root / "backend" / "artifacts" / "deep_learning" / "statistical_direct_ridge.joblib")

    sup_artifact_cols = [str(c) for c in prep.feature_names_in_]
    unsup_artifact_cols = [str(c) for c in unsupervised_scaler.feature_names_in_]
    ridge_artifact_cols = [str(c) for c in ridge_bundle["feature_names"]]

    # Validate runtime availability & zero forbidden columns
    assert_no_forbidden_leakage_features(SUPERVISED_FEATURE_COLUMNS, "crowding_classifier")
    assert_no_forbidden_leakage_features(SUPERVISED_FEATURE_COLUMNS, "waiting_time_regressor")
    assert_no_forbidden_leakage_features(UNSUPERVISED_FEATURE_COLUMNS, "surge_detector")
    assert_no_forbidden_leakage_features(UNSUPERVISED_FEATURE_COLUMNS, "flow_pattern_clusterer")
    assert_no_forbidden_leakage_features(ridge_artifact_cols, "arrival_forecaster")

    sup_missing_from_inference = sorted(set(SUPERVISED_FEATURE_COLUMNS) - DERIVABLE_AT_INFERENCE)
    unsup_missing_from_inference = sorted(set(UNSUPERVISED_FEATURE_COLUMNS) - DERIVABLE_AT_INFERENCE)

    return {
        "supervised_schema_parity": sup_artifact_cols == list(SUPERVISED_FEATURE_COLUMNS),
        "unsupervised_schema_parity": unsup_artifact_cols == list(UNSUPERVISED_FEATURE_COLUMNS),
        "ridge_forecast_schema_parity": ridge_artifact_cols == list(RIDGE_FEATURE_NAMES_168H),
        "supervised_missing_at_inference": sup_missing_from_inference,
        "unsupervised_missing_at_inference": unsup_missing_from_inference,
        "all_supervised_features_derivable_from_hospital_state": len(sup_missing_from_inference) == 0,
        "all_unsupervised_features_derivable_from_hospital_state": len(unsup_missing_from_inference) == 0,
        "unsupervised_cascaded_dependency_note": (
            "When HospitalState.waiting_time_minutes is None, unsupervised_service cascades waiting_time_model prediction into K-Means and surge centroid distance."
        ),
    }


def run_feature_ablation_experiments(df: pd.DataFrame) -> Dict[str, Any]:
    """Compare full, no-component, no-proxy, roster-only, and calendar-only feature sets on chronological holdout."""
    tr_df = df.iloc[:TRAIN_VAL_END].copy()
    te_df = df.iloc[TRAIN_VAL_END:].copy()

    classes = sorted(df["crowding_level"].unique().tolist())  # Critical, High, Low, Moderate
    cmap = {c: i for i, c in enumerate(classes)}
    y_cls_tr = tr_df["crowding_level"].map(cmap).to_numpy()
    y_cls_te = te_df["crowding_level"].map(cmap).to_numpy()

    y_reg_tr = tr_df["waiting_time_minutes"].to_numpy(dtype=np.float64)
    y_reg_te = te_df["waiting_time_minutes"].to_numpy(dtype=np.float64)

    all_16 = list(SUPERVISED_FEATURE_COLUMNS)
    no_occ_15 = [c for c in all_16 if c != "occupancy_percent"]
    no_queue_proxies_12 = [
        c for c in all_16 if c not in ("occupancy_percent", "patients_waiting", "patients_per_bed", "patients_per_staff")
    ]
    roster_cal_only_11 = [c for c in no_queue_proxies_12 if c != "arrival_rate"]
    calendar_only_6 = ["hour_of_day", "day_of_week", "is_weekend", "month", "season", "time_period"]

    ablation_sets = [
        ("all_16_current_features", all_16),
        ("no_occupancy_15_features", no_occ_15),
        ("no_queue_or_occupancy_proxies_12", no_queue_proxies_12),
        ("roster_acuity_calendar_11", roster_cal_only_11),
        ("calendar_only_6", calendar_only_6),
    ]

    crowding_ablation: Dict[str, Any] = {}
    wait_ablation: Dict[str, Any] = {}

    for name, cols in ablation_sets:
        X_tr, X_te = _fit_and_eval_ablation_preprocessor(tr_df, te_df, cols)

        # Classification: Logistic Regression & XGBoost
        log_m = LogisticRegression(C=5.0, max_iter=3000, random_state=42).fit(X_tr, y_cls_tr)
        xgb_c = xgb.XGBClassifier(
            n_estimators=200, max_depth=4, learning_rate=0.05, subsample=0.9,
            colsample_bytree=0.9, random_state=42, eval_metric="mlogloss", n_jobs=1,
        ).fit(X_tr, y_cls_tr)

        lp = log_m.predict(X_te)
        xp = xgb_c.predict(X_te)
        crowding_ablation[name] = {
            "feature_count": len(cols),
            "features": cols,
            "logistic_accuracy": round(float(accuracy_score(y_cls_te, lp)), 4),
            "logistic_macro_f1": round(float(f1_score(y_cls_te, lp, average="macro")), 4),
            "xgb_accuracy": round(float(accuracy_score(y_cls_te, xp)), 4),
            "xgb_macro_f1": round(float(f1_score(y_cls_te, xp, average="macro")), 4),
        }

        # Regression: Clipped LinearRegression [5, 240] & XGBRegressor
        lin_m = LinearRegression().fit(X_tr, y_reg_tr)
        xgb_r = xgb.XGBRegressor(
            n_estimators=200, max_depth=3, learning_rate=0.05, subsample=0.9,
            colsample_bytree=0.9, random_state=42, n_jobs=1,
        ).fit(X_tr, y_reg_tr)

        lin_pred = np.clip(lin_m.predict(X_te), 5.0, 240.0)
        xgb_pred = np.clip(xgb_r.predict(X_te), 5.0, 240.0)
        wait_ablation[name] = {
            "feature_count": len(cols),
            "features": cols,
            "linear_clipped_mae": round(float(mean_absolute_error(y_reg_te, lin_pred)), 3),
            "linear_clipped_rmse": round(float(root_mean_squared_error(y_reg_te, lin_pred)), 3),
            "linear_clipped_r2": round(float(r2_score(y_reg_te, lin_pred)), 4),
            "xgb_clipped_mae": round(float(mean_absolute_error(y_reg_te, xgb_pred)), 3),
            "xgb_clipped_rmse": round(float(root_mean_squared_error(y_reg_te, xgb_pred)), 3),
            "xgb_clipped_r2": round(float(r2_score(y_reg_te, xgb_pred)), 4),
        }

    return {"crowding_classifier": crowding_ablation, "waiting_time_regressor": wait_ablation}


def _generate_ablation_chart(charts_dir: pathlib.Path, ablation: Dict[str, Any]) -> str:
    charts_dir.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update({"font.size": 9.5, "axes.edgecolor": "#cbd5e1", "axes.linewidth": 0.8})

    fig, axes = plt.subplots(1, 2, figsize=(13, 4.8))
    fig.patch.set_facecolor("white")

    order = [
        ("all_16_current_features", "All 16\n(With Proxies)"),
        ("no_occupancy_15_features", "No Occupancy\n(15 Features)"),
        ("no_queue_or_occupancy_proxies_12", "No Queue/Occ\n(Arrival+Roster 12)"),
        ("roster_acuity_calendar_11", "Roster+Acuity\n(No Arr/Queue 11)"),
        ("calendar_only_6", "Calendar Only\n(Pre-Arrival 6)"),
    ]
    x = np.arange(len(order))

    cls = ablation["crowding_classifier"]
    xgb_f1 = [cls[k]["xgb_macro_f1"] * 100.0 for k, _ in order]
    log_f1 = [cls[k]["logistic_macro_f1"] * 100.0 for k, _ in order]

    axes[0].bar(x - 0.17, log_f1, width=0.34, label="Logistic Macro F1 (%)", color="#0f766e", alpha=0.9)
    axes[0].bar(x + 0.17, xgb_f1, width=0.34, label="XGBoost Macro F1 (%)", color="#2563eb", alpha=0.88)
    axes[0].set_xticks(x)
    axes[0].set_xticklabels([lbl for _, lbl in order], rotation=16, ha="right", fontsize=8.3)
    axes[0].set_ylabel("Holdout Macro F1 (%)")
    axes[0].set_ylim(0, 108)
    axes[0].set_title("Crowding Proxy Ablation (Unseen Test N=1,752)")
    axes[0].legend(fontsize=8.2, loc="upper right")
    axes[0].grid(axis="y", linestyle="--", alpha=0.35)
    for xi, v in enumerate(xgb_f1):
        axes[0].text(xi + 0.17, v + 1.8, f"{v:.1f}%", ha="center", fontsize=7.5, fontweight="bold")

    reg = ablation["waiting_time_regressor"]
    xgb_r2 = [max(0.0, reg[k]["xgb_clipped_r2"]) * 100.0 for k, _ in order]
    lin_r2 = [max(0.0, reg[k]["linear_clipped_r2"]) * 100.0 for k, _ in order]

    axes[1].bar(x - 0.17, lin_r2, width=0.34, label="Linear R² (%)", color="#0f766e", alpha=0.9)
    axes[1].bar(x + 0.17, xgb_r2, width=0.34, label="XGBoost R² (%)", color="#d97706", alpha=0.88)
    axes[1].set_xticks(x)
    axes[1].set_xticklabels([lbl for _, lbl in order], rotation=16, ha="right", fontsize=8.3)
    axes[1].set_ylabel("Holdout Explained Variance R² (%)")
    axes[1].set_ylim(0, 108)
    axes[1].set_title("Waiting-Time Proxy Ablation (Unseen Test N=1,752)")
    axes[1].legend(fontsize=8.2, loc="upper right")
    axes[1].grid(axis="y", linestyle="--", alpha=0.35)
    for xi, v in enumerate(xgb_r2):
        axes[1].text(xi + 0.17, v + 1.8, f"{v:.1f}%", ha="center", fontsize=7.5, fontweight="bold")

    fig.suptitle("ERFlow Target-Proxy Dependency — Performance Drop When Proxies Are Removed", fontsize=11.5, fontweight="bold")
    fig.tight_layout()
    chart_path = charts_dir / "leakage_ablation_comparison.png"
    fig.savefig(chart_path, dpi=160)
    plt.close(fig)
    return "ml_model/charts/leakage_ablation_comparison.png"


def run_comprehensive_leakage_audit(project_root: Optional[pathlib.Path] = None) -> Dict[str, Any]:
    """Run complete target reconstruction, provenance verification, parity checks, and feature ablations."""
    root = project_root or pathlib.Path(__file__).resolve().parents[2]
    ds_path = root / "ml_model" / "data" / "ER_dataset.csv"
    df = pd.read_csv(ds_path)
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df = df.sort_values("timestamp").reset_index(drop=True)

    # Exact deterministic reconstructions
    occ_formula = np.floor(np.clip(df["patients_waiting"] / (df["available_beds"] + 10.0) * 100.0, 0, 100)).astype(int)
    occ_match = float(np.mean(occ_formula == df["occupancy_percent"]))

    crowd_score = 0.6 * df["occupancy_percent"] + 0.4 * df["waiting_time_minutes"]
    crowd_re = np.where(crowd_score < 20, "Low", np.where(crowd_score < 40, "Moderate", np.where(crowd_score < 65, "High", "Critical")))
    crowd_match = float(np.mean(crowd_re == df["crowding_level"]))

    fp_re = np.where(
        (df["occupancy_percent"] < 25) & (df["waiting_time_minutes"] < 30),
        "Normal Period",
        np.where((df["occupancy_percent"] < 60) & (df["waiting_time_minutes"] < 70), "Busy Period", "Peak Demand"),
    )
    fp_match = float(np.mean(fp_re == df["flow_pattern_type"]))

    non_surge_mask = df["is_surge"] == 0
    oracle_eq_non_surge = float(np.mean(df.loc[non_surge_mask, "arrival_rate"] == df.loc[non_surge_mask, "arrival_rate_base"]))

    parity = verify_training_inference_parity(root)
    ablation = run_feature_ablation_experiments(df)
    chart_rel = _generate_ablation_chart(root / "ml_model" / "charts", ablation)

    return {
        "audit_version": AUDIT_VERSION,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "dataset": {
            "path": "ml_model/data/ER_dataset.csv",
            "sha256": hashlib.sha256(ds_path.read_bytes()).hexdigest(),
            "rows": int(len(df)),
            "columns": int(len(df.columns)),
            "provenance": "UNKNOWN source / Empirically Synthetic (no generator script or external notebooks in repository)",
        },
        "deterministic_reconstructions": {
            "occupancy_formula_match_rate": round(occ_match, 6),
            "crowding_level_formula_match_rate": round(crowd_match, 6),
            "flow_pattern_type_formula_match_rate": round(fp_match, 6),
            "non_surge_arrival_equals_base_rate": round(oracle_eq_non_surge, 6),
        },
        "training_inference_parity": parity,
        "feature_provenance_matrix": build_feature_provenance_matrix(),
        "ablation_experiments": ablation,
        "chart_generated": chart_rel,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="ERFlow Target-Generation & Data-Leakage Audit")
    parser.add_argument(
        "--json-out",
        default="ml_model/supervised/target_leakage_audit.json",
        help="Output JSON path relative to repository root.",
    )
    args = parser.parse_args()
    root = pathlib.Path(__file__).resolve().parents[2]
    report = run_comprehensive_leakage_audit(root)
    out = root / args.json_out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print("[ERFlow Leakage Audit & Feature Ablation] Chronological Holdout (N=1,752):")
    for k, m in report["ablation_experiments"]["crowding_classifier"].items():
        print(f"  Crowding | {k:34s} | XGB F1={m['xgb_macro_f1']:.4f} Acc={m['xgb_accuracy']:.4f} | Log F1={m['logistic_macro_f1']:.4f}")
    for k, m in report["ablation_experiments"]["waiting_time_regressor"].items():
        print(f"  WaitTime | {k:34s} | XGB MAE={m['xgb_clipped_mae']:5.2f} R2={m['xgb_clipped_r2']:7.4f} | Lin MAE={m['linear_clipped_mae']:5.2f} R2={m['linear_clipped_r2']:7.4f}")


if __name__ == "__main__":
    main()
