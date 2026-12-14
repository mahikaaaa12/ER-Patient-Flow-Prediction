"""
Reproducible Dataset Provenance, Integrity, and Leakage Audit Utility for ERFlow.

Validates schema, types, missing values, duplicates, temporal continuity,
domain bounds, derived-feature invariants, artifact copy parity, and
structural target-leakage indicators on ER_dataset.csv (or updated datasets).

Usage:
    python -m backend.utils.dataset_audit
    python -m backend.utils.dataset_audit --validate --json-out ml_model/DATASET_AUDIT_SUMMARY.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

EXPECTED_COLUMNS: List[str] = [
    "timestamp",
    "hour_of_day",
    "day_of_week",
    "is_weekend",
    "month",
    "season",
    "arrival_rate_base",
    "is_surge",
    "arrival_rate",
    "available_doctors",
    "available_nurses",
    "available_beds",
    "patients_waiting",
    "severity_level",
    "occupancy_percent",
    "waiting_time_minutes",
    "crowding_level",
    "patients_per_bed",
    "staff_total",
    "patients_per_staff",
    "time_period",
    "flow_pattern_type",
]

VALID_SEASONS = {"Winter", "Spring", "Summer", "Fall"}
VALID_TIME_PERIODS = {"Night", "Morning", "Afternoon", "Evening"}
VALID_CROWDING_LEVELS = {"Low", "Moderate", "High", "Critical"}
VALID_FLOW_PATTERNS = {"Normal Period", "Busy Period", "Peak Demand"}

NUMERIC_BOUNDS: Dict[str, Tuple[float, Optional[float]]] = {
    "hour_of_day": (0, 23),
    "day_of_week": (0, 6),
    "is_weekend": (0, 1),
    "month": (1, 12),
    "arrival_rate_base": (0, None),
    "is_surge": (0, 1),
    "arrival_rate": (0, None),
    "available_doctors": (0, None),
    "available_nurses": (0, None),
    "available_beds": (0, None),
    "patients_waiting": (0, None),
    "severity_level": (1, 5),
    "occupancy_percent": (0, 100),
    "waiting_time_minutes": (0, None),
    "patients_per_bed": (0.0, None),
    "staff_total": (0, None),
    "patients_per_staff": (0.0, None),
}


def compute_sha256(file_path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with open(file_path, "rb") as fp:
        for chunk in iter(lambda: fp.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _expected_season(month: int) -> str:
    if month in (12, 1, 2):
        return "Winter"
    if month in (3, 4, 5):
        return "Spring"
    if month in (6, 7, 8):
        return "Summer"
    return "Fall"


def _expected_time_period(hour: int) -> str:
    if 6 <= hour < 12:
        return "Morning"
    if 12 <= hour < 18:
        return "Afternoon"
    if 18 <= hour < 22:
        return "Evening"
    return "Night"


def check_schema_and_types(df: pd.DataFrame) -> Tuple[bool, List[str]]:
    """Verify all expected columns exist and numeric columns have numeric dtypes."""
    errors: List[str] = []
    missing_cols = [c for c in EXPECTED_COLUMNS if c not in df.columns]
    if missing_cols:
        errors.append(f"Missing required columns: {missing_cols}")

    extra_cols = [c for c in df.columns if c not in EXPECTED_COLUMNS]
    if extra_cols:
        errors.append(f"Unexpected extra columns present: {extra_cols}")

    for col in NUMERIC_BOUNDS:
        if col in df.columns and not pd.api.types.is_numeric_dtype(df[col]):
            errors.append(f"Column '{col}' expected numeric dtype, got '{df[col].dtype}'")

    return len(errors) == 0, errors


def check_missing_and_duplicates(df: pd.DataFrame) -> Tuple[Dict[str, Any], List[str]]:
    """Inspect missing values, infinite values, and duplicate rows/timestamps."""
    errors: List[str] = []
    null_counts = {col: int(df[col].isnull().sum()) for col in df.columns}
    total_nulls = sum(null_counts.values())
    if total_nulls > 0:
        non_zero = {k: v for k, v in null_counts.items() if v > 0}
        errors.append(f"Missing values detected: {non_zero}")

    inf_counts: Dict[str, int] = {}
    for col in df.select_dtypes(include=[np.number]).columns:
        infs = int(np.isinf(df[col].to_numpy(dtype=float, copy=False)).sum())
        if infs > 0:
            inf_counts[col] = infs
    if inf_counts:
        errors.append(f"Infinite values detected: {inf_counts}")

    exact_dups = int(df.duplicated().sum())
    if exact_dups > 0:
        errors.append(f"Exact duplicate rows detected: {exact_dups}")

    dup_ts = int(df["timestamp"].duplicated().sum()) if "timestamp" in df.columns else -1
    if dup_ts > 0:
        errors.append(f"Duplicate timestamps detected: {dup_ts}")

    stats = {
        "null_counts": null_counts,
        "total_nulls": total_nulls,
        "infinite_counts": inf_counts,
        "exact_duplicate_rows": exact_dups,
        "duplicate_timestamps": dup_ts,
    }
    return stats, errors


def check_temporal_coverage(df: pd.DataFrame) -> Tuple[Dict[str, Any], List[str]]:
    """Verify timestamp parsing, monotonic ordering, and hourly continuity."""
    errors: List[str] = []
    if "timestamp" not in df.columns:
        return {"parsed": False}, ["Missing 'timestamp' column"]

    ts = pd.to_datetime(df["timestamp"], errors="coerce")
    unparseable = int(ts.isnull().sum())
    if unparseable > 0:
        errors.append(f"Unparseable timestamps detected: {unparseable}")
        return {"parsed": False, "unparseable_count": unparseable}, errors

    is_monotonic = bool(ts.is_monotonic_increasing)
    if not is_monotonic:
        errors.append("Timestamps are not monotonically increasing")

    diffs = ts.diff().dropna()
    non_hourly = int((diffs != pd.Timedelta(hours=1)).sum())
    if non_hourly > 0:
        errors.append(f"Non-1h timestamp gaps/steps detected: {non_hourly}")

    coverage = {
        "parsed": True,
        "start": str(ts.min()),
        "end": str(ts.max()),
        "record_count": int(len(ts)),
        "is_monotonic_increasing": is_monotonic,
        "non_hourly_step_count": non_hourly,
    }
    return coverage, errors


def check_domain_bounds(df: pd.DataFrame) -> Tuple[bool, List[str]]:
    """Validate numeric domain bounds and categorical value sets."""
    errors: List[str] = []
    for col, (low, high) in NUMERIC_BOUNDS.items():
        if col not in df.columns or not pd.api.types.is_numeric_dtype(df[col]):
            continue
        series = df[col].dropna()
        if series.empty:
            continue
        col_min = float(series.min())
        col_max = float(series.max())
        if col_min < low:
            errors.append(f"Column '{col}' has values below minimum {low}: min={col_min}")
        if high is not None and col_max > high:
            errors.append(f"Column '{col}' has values above maximum {high}: max={col_max}")

    categorical_checks = [
        ("season", VALID_SEASONS),
        ("time_period", VALID_TIME_PERIODS),
        ("crowding_level", VALID_CROWDING_LEVELS),
        ("flow_pattern_type", VALID_FLOW_PATTERNS),
    ]
    for col, allowed in categorical_checks:
        if col in df.columns:
            observed = set(df[col].dropna().astype(str).unique())
            invalid = sorted(observed - allowed)
            if invalid:
                errors.append(f"Column '{col}' contains invalid categories: {invalid}")

    return len(errors) == 0, errors


def check_derived_invariants(df: pd.DataFrame) -> Tuple[Dict[str, Any], List[str]]:
    """Verify deterministic relationships among derived columns."""
    errors: List[str] = []
    results: Dict[str, Any] = {}

    if {"day_of_week", "is_weekend"}.issubset(df.columns):
        expected_wknd = (df["day_of_week"] >= 5).astype(int)
        mismatches = int((df["is_weekend"] != expected_wknd).sum())
        results["is_weekend_mismatches"] = mismatches
        if mismatches > 0:
            errors.append(f"is_weekend mismatches day_of_week >= 5 in {mismatches} rows")

    if {"available_doctors", "available_nurses", "staff_total"}.issubset(df.columns):
        expected_staff = df["available_doctors"] + df["available_nurses"]
        mismatches = int((df["staff_total"] != expected_staff).sum())
        results["staff_total_mismatches"] = mismatches
        if mismatches > 0:
            errors.append(f"staff_total mismatches doctors + nurses in {mismatches} rows")

    if {"patients_waiting", "available_beds", "patients_per_bed"}.issubset(df.columns):
        expected_ppb = df["patients_waiting"] / (df["available_beds"] + 1.0)
        max_diff = float(np.max(np.abs(df["patients_per_bed"] - expected_ppb))) if len(df) else 0.0
        results["patients_per_bed_max_diff"] = max_diff
        if max_diff > 1e-6:
            errors.append(f"patients_per_bed deviates from patients_waiting/(available_beds+1): max_diff={max_diff}")

    if {"patients_waiting", "staff_total", "patients_per_staff"}.issubset(df.columns):
        expected_pps = df["patients_waiting"] / (df["staff_total"] + 1.0)
        max_diff = float(np.max(np.abs(df["patients_per_staff"] - expected_pps))) if len(df) else 0.0
        results["patients_per_staff_max_diff"] = max_diff
        if max_diff > 1e-6:
            errors.append(f"patients_per_staff deviates from patients_waiting/(staff_total+1): max_diff={max_diff}")

    if {"month", "season"}.issubset(df.columns):
        expected_s = df["month"].astype(int).map(_expected_season)
        mismatches = int((df["season"] != expected_s).sum())
        results["season_mismatches"] = mismatches
        if mismatches > 0:
            errors.append(f"season mismatches month mapping in {mismatches} rows")

    if {"hour_of_day", "time_period"}.issubset(df.columns):
        expected_tp = df["hour_of_day"].astype(int).map(_expected_time_period)
        mismatches = int((df["time_period"] != expected_tp).sum())
        results["time_period_mismatches"] = mismatches
        if mismatches > 0:
            errors.append(f"time_period mismatches hour_of_day mapping in {mismatches} rows")

    return results, errors


def analyze_distributions_and_leakage(df: pd.DataFrame) -> Dict[str, Any]:
    """Compute column distributions, target balances, and empirical synthetic/leakage diagnostics."""
    numeric_summary: Dict[str, Dict[str, float]] = {}
    for col in df.select_dtypes(include=[np.number]).columns:
        s = df[col].dropna()
        if s.empty:
            continue
        numeric_summary[col] = {
            "min": float(s.min()),
            "max": float(s.max()),
            "mean": round(float(s.mean()), 4),
            "std": round(float(s.std()), 4),
            "median": float(s.median()),
        }

    categorical_summary: Dict[str, Dict[str, int]] = {}
    for col in ["season", "time_period", "crowding_level", "flow_pattern_type"]:
        if col in df.columns:
            categorical_summary[col] = {str(k): int(v) for k, v in df[col].value_counts().items()}

    leakage_signals: Dict[str, Any] = {}
    if {"occupancy_percent", "waiting_time_minutes", "crowding_level"}.issubset(df.columns) and len(df) > 0:
        score = 0.6 * df["occupancy_percent"] + 0.4 * df["waiting_time_minutes"]
        reconstructed = np.where(
            score < 20,
            "Low",
            np.where(score < 40, "Moderate", np.where(score < 65, "High", "Critical")),
        )
        exact_matches = int((reconstructed == df["crowding_level"]).sum())
        leakage_signals["crowding_formula_exact_match_rate"] = round(exact_matches / len(df), 6)

    if {"occupancy_percent", "waiting_time_minutes", "flow_pattern_type"}.issubset(df.columns) and len(df) > 0:
        reconstructed_fp = np.where(
            (df["occupancy_percent"] < 25) & (df["waiting_time_minutes"] < 30),
            "Normal Period",
            np.where(
                (df["occupancy_percent"] < 60) & (df["waiting_time_minutes"] < 70),
                "Busy Period",
                "Peak Demand",
            ),
        )
        exact_fp = int((reconstructed_fp == df["flow_pattern_type"]).sum())
        leakage_signals["flow_pattern_formula_exact_match_rate"] = round(exact_fp / len(df), 6)

    if {"patients_waiting", "available_beds", "occupancy_percent"}.issubset(df.columns) and len(df) > 0:
        occ_est = np.floor(np.clip(df["patients_waiting"] / (df["available_beds"] + 10.0) * 100.0, 0, 100)).astype(int)
        exact_occ = int((occ_est == df["occupancy_percent"]).sum())
        leakage_signals["occupancy_formula_exact_match_rate"] = round(exact_occ / len(df), 6)

    if {"is_surge", "arrival_rate", "arrival_rate_base"}.issubset(df.columns):
        non_surge = df[df["is_surge"] == 0]
        if len(non_surge) > 0:
            leakage_signals["non_surge_arrival_equals_base"] = bool(
                (non_surge["arrival_rate"] == non_surge["arrival_rate_base"]).all()
            )
        surge = df[df["is_surge"] == 1]
        if len(surge) > 0:
            ratios = surge["arrival_rate"] / np.maximum(1e-9, surge["arrival_rate_base"])
            leakage_signals["surge_count"] = int(len(surge))
            leakage_signals["surge_multiplier_min"] = round(float(ratios.min()), 4)
            leakage_signals["surge_multiplier_max"] = round(float(ratios.max()), 4)

    if "waiting_time_minutes" in df.columns and len(df) > 1:
        num_df = df.select_dtypes(include=[np.number])
        corrs = num_df.corr()["waiting_time_minutes"].drop("waiting_time_minutes", errors="ignore")
        leakage_signals["waiting_time_top_correlations"] = {
            str(k): round(float(v), 4)
            for k, v in corrs.reindex(corrs.abs().sort_values(ascending=False).index).head(8).items()
        }

    return {
        "numeric_summary": numeric_summary,
        "categorical_summary": categorical_summary,
        "leakage_and_structure_signals": leakage_signals,
    }


def validate_dataframe(df: pd.DataFrame) -> Dict[str, Any]:
    """Run all schema, missingness, duplicate, temporal, bounds, and derived invariant checks on a DataFrame."""
    if df is None or len(df) == 0:
        return {
            "validation_passed": False,
            "errors": ["Dataset is empty (0 records)"],
            "num_records": 0,
            "num_features": 0 if df is None else len(df.columns),
        }

    all_errors: List[str] = []
    schema_ok, schema_errs = check_schema_and_types(df)
    all_errors.extend(schema_errs)

    dup_missing_stats, dm_errs = check_missing_and_duplicates(df)
    all_errors.extend(dm_errs)

    temporal_stats, temp_errs = check_temporal_coverage(df)
    all_errors.extend(temp_errs)

    bounds_ok, bound_errs = check_domain_bounds(df)
    all_errors.extend(bound_errs)

    derived_stats, derived_errs = check_derived_invariants(df)
    all_errors.extend(derived_errs)

    distributions = analyze_distributions_and_leakage(df)

    return {
        "validation_passed": len(all_errors) == 0,
        "errors": all_errors,
        "num_records": int(len(df)),
        "num_features": int(len(df.columns)),
        "columns": list(df.columns),
        "dtypes": {col: str(df[col].dtype) for col in df.columns},
        "checks": {
            "schema_and_types": schema_ok,
            "domain_bounds": bounds_ok,
            "missing_and_duplicates": dup_missing_stats,
            "temporal_coverage": temporal_stats,
            "derived_invariants": derived_stats,
        },
        **distributions,
    }


def audit_dataset_file(
    dataset_path: str | Path,
    reference_copy_path: Optional[str | Path] = None,
) -> Dict[str, Any]:
    """Load dataset CSV from disk and execute complete provenance, integrity, and leakage audit."""
    ds_path = Path(dataset_path)
    if not ds_path.exists():
        return {
            "validation_passed": False,
            "errors": [f"Dataset file not found: {ds_path}"],
            "dataset_path": str(ds_path),
        }

    df = pd.read_csv(ds_path)
    report = validate_dataframe(df)
    report["dataset_path"] = str(ds_path)
    report["file_size_bytes"] = int(ds_path.stat().st_size)
    report["sha256"] = compute_sha256(ds_path)

    parity: Dict[str, Any] = {"checked": False}
    if reference_copy_path is not None:
        ref_path = Path(reference_copy_path)
        parity["checked"] = True
        parity["reference_copy_path"] = str(ref_path)
        if not ref_path.exists():
            parity["matches"] = False
            report["errors"].append(f"Reference dataset copy not found: {ref_path}")
            report["validation_passed"] = False
        else:
            ref_hash = compute_sha256(ref_path)
            parity["reference_sha256"] = ref_hash
            parity["matches"] = ref_hash == report["sha256"]
            if not parity["matches"]:
                report["errors"].append(
                    f"SHA-256 mismatch between {ds_path} ({report['sha256']}) and {ref_path} ({ref_hash})"
                )
                report["validation_passed"] = False

    report["artifact_parity"] = parity
    from .leakage_audit import verify_training_inference_parity

    try:
        report["pipeline_leakage_guards"] = verify_training_inference_parity(Path(ds_path).resolve().parents[2])
    except Exception as exc:
        report["pipeline_leakage_guards"] = {"checked": False, "error": str(exc)}
    report["provenance"] = {
        "origin_source": "UNKNOWN",
        "documentation_status": "UNDOCUMENTED_IN_REPO (no generation script, hospital source, or notebooks present)",
        "empirical_classification": "SYNTHETIC / PROGRAMMATICALLY GENERATED (inferred from 100% deterministic formulas)",
        "real_world_clinical_validation": False,
    }
    return report


def main(argv: Optional[List[str]] = None) -> int:
    repo_root = Path(__file__).resolve().parents[2]
    default_ds = repo_root / "ml_model" / "data" / "ER_dataset.csv"
    default_ref = repo_root / "backend" / "artifacts" / "data" / "ER_dataset.csv"

    parser = argparse.ArgumentParser(description="ERFlow Dataset Provenance & Integrity Audit")
    parser.add_argument("--dataset", type=Path, default=default_ds, help="Path to ER_dataset.csv")
    parser.add_argument("--artifact-copy", type=Path, default=default_ref, help="Path to backend artifact copy")
    parser.add_argument("--no-parity", action="store_true", help="Skip artifact copy parity check")
    parser.add_argument("--validate", action="store_true", help="Exit non-zero if validation fails")
    parser.add_argument("--json-out", type=Path, default=None, help="Optional path to write JSON audit output")
    args = parser.parse_args(argv)

    ref_copy = None if args.no_parity else args.artifact_copy
    report = audit_dataset_file(args.dataset, reference_copy_path=ref_copy)

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        with open(args.json_out, "w", encoding="utf-8") as fp:
            json.dump(report, fp, indent=2)

    print(json.dumps(report, indent=2))
    if args.validate and not report.get("validation_passed", False):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
