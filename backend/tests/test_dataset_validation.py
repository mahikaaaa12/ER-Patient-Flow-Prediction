"""
Dataset Provenance, Data Integrity, and Leakage Validation Regression Suite.
"""

from pathlib import Path
import numpy as np
import pandas as pd
import pytest

from backend.schemas.hospital_state import HospitalState
from backend.services.deep_learning_service import deep_learning_service
from backend.utils.dataset_audit import (
    EXPECTED_COLUMNS,
    audit_dataset_file,
    main as audit_cli_main,
    validate_dataframe,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
PRIMARY_DATASET = REPO_ROOT / "ml_model" / "data" / "ER_dataset.csv"
ARTIFACT_DATASET = REPO_ROOT / "backend" / "artifacts" / "data" / "ER_dataset.csv"
LSTM_TEST_RESULTS = REPO_ROOT / "ml_model" / "deep_learning" / "lstm_test_results.csv"


def test_primary_dataset_and_artifact_parity_pass_audit():
    """Verify ER_dataset.csv passes all integrity checks and matches backend artifact copy."""
    report = audit_dataset_file(PRIMARY_DATASET, reference_copy_path=ARTIFACT_DATASET)

    assert report["validation_passed"] is True, f"Audit errors: {report.get('errors')}"
    assert report["errors"] == []
    assert report["num_records"] == 8760
    assert report["num_features"] == 22
    assert report["columns"] == EXPECTED_COLUMNS
    assert report["artifact_parity"]["matches"] is True
    assert report["checks"]["missing_and_duplicates"]["total_nulls"] == 0
    assert report["checks"]["missing_and_duplicates"]["exact_duplicate_rows"] == 0
    assert report["checks"]["missing_and_duplicates"]["duplicate_timestamps"] == 0
    assert report["checks"]["temporal_coverage"]["is_monotonic_increasing"] is True
    assert report["checks"]["temporal_coverage"]["non_hourly_step_count"] == 0


def test_provenance_and_leakage_signals_explicitly_classified():
    """Verify unknown source classification and deterministic synthetic/leakage flags."""
    report = audit_dataset_file(PRIMARY_DATASET, reference_copy_path=ARTIFACT_DATASET)

    assert report["provenance"]["origin_source"] == "UNKNOWN"
    assert report["provenance"]["real_world_clinical_validation"] is False

    signals = report["leakage_and_structure_signals"]
    assert signals["crowding_formula_exact_match_rate"] == 1.0
    assert signals["flow_pattern_formula_exact_match_rate"] == 1.0
    assert signals["occupancy_formula_exact_match_rate"] == 1.0
    assert signals["non_surge_arrival_equals_base"] is True
    assert signals["surge_count"] == 67


def test_lstm_test_results_aligned_with_er_dataset():
    """Verify lstm_test_results.csv actual targets match cumulative arrival sums in ER_dataset.csv."""
    assert LSTM_TEST_RESULTS.exists()
    df = pd.read_csv(PRIMARY_DATASET)
    res = pd.read_csv(LSTM_TEST_RESULTS)

    assert len(res) == 1286
    assert res.isnull().sum().sum() == 0

    ts_to_idx = {ts: idx for idx, ts in enumerate(df["timestamp"])}
    for row in res.iloc[::25].itertuples(index=False):
        idx = ts_to_idx[row.timestamp]
        assert df["arrival_rate"].iloc[idx + 1] == row.actual_1h
        assert df["arrival_rate"].iloc[idx + 1 : idx + 4].sum() == row.actual_3h
        assert df["arrival_rate"].iloc[idx + 1 : idx + 7].sum() == row.actual_6h
        assert df["arrival_rate"].iloc[idx + 1 : idx + 25].sum() == row.actual_24h


def test_validation_rejects_missing_file_and_empty_dataframe(tmp_path):
    """Edge case: non-existent CSV path and empty DataFrame must fail explicitly."""
    missing = tmp_path / "does_not_exist.csv"
    rep_missing = audit_dataset_file(missing)
    assert rep_missing["validation_passed"] is False
    assert any("not found" in e.lower() for e in rep_missing["errors"])

    rc = audit_cli_main(["--dataset", str(missing), "--no-parity", "--validate"])
    assert rc == 1

    rep_empty = validate_dataframe(pd.DataFrame(columns=EXPECTED_COLUMNS))
    assert rep_empty["validation_passed"] is False
    assert any("empty" in e.lower() for e in rep_empty["errors"])


def test_validation_rejects_missing_columns_and_nulls():
    """Invalid inputs: missing columns, NaN values, and Inf values must not be silently imputed."""
    df = pd.read_csv(PRIMARY_DATASET).iloc[:24].copy()

    df_missing_col = df.drop(columns=["waiting_time_minutes"])
    rep_col = validate_dataframe(df_missing_col)
    assert rep_col["validation_passed"] is False
    assert any("waiting_time_minutes" in e for e in rep_col["errors"])

    df_nan = df.copy()
    df_nan.loc[3, "occupancy_percent"] = np.nan
    rep_nan = validate_dataframe(df_nan)
    assert rep_nan["validation_passed"] is False
    assert rep_nan["checks"]["missing_and_duplicates"]["total_nulls"] == 1

    df_inf = df.copy()
    df_inf.loc[5, "patients_per_bed"] = np.inf
    rep_inf = validate_dataframe(df_inf)
    assert rep_inf["validation_passed"] is False
    assert any("infinite" in e.lower() for e in rep_inf["errors"])


def test_validation_rejects_duplicates_and_temporal_gaps():
    """Invalid inputs: duplicate timestamps and 2-hour gaps must fail continuity checks."""
    df = pd.read_csv(PRIMARY_DATASET).iloc[:24].copy()

    df_dup = pd.concat([df, df.iloc[[0]]], ignore_index=True)
    rep_dup = validate_dataframe(df_dup)
    assert rep_dup["validation_passed"] is False
    assert rep_dup["checks"]["missing_and_duplicates"]["exact_duplicate_rows"] == 1
    assert rep_dup["checks"]["missing_and_duplicates"]["duplicate_timestamps"] == 1

    df_gap = df.drop(index=10).reset_index(drop=True)
    rep_gap = validate_dataframe(df_gap)
    assert rep_gap["validation_passed"] is False
    assert rep_gap["checks"]["temporal_coverage"]["non_hourly_step_count"] == 1


def test_validation_rejects_invalid_domain_bounds_and_derived_mismatches():
    """Invalid inputs: out-of-range values, unknown categories, and broken derived formulas must fail."""
    df = pd.read_csv(PRIMARY_DATASET).iloc[:24].copy()

    df_bad_bounds = df.copy()
    df_bad_bounds.loc[0, "hour_of_day"] = 25
    df_bad_bounds.loc[1, "occupancy_percent"] = 120
    df_bad_bounds.loc[2, "arrival_rate"] = -5
    df_bad_bounds.loc[3, "crowding_level"] = "Extreme"
    rep_bounds = validate_dataframe(df_bad_bounds)
    assert rep_bounds["validation_passed"] is False
    assert any("hour_of_day" in e for e in rep_bounds["errors"])
    assert any("occupancy_percent" in e for e in rep_bounds["errors"])
    assert any("arrival_rate" in e for e in rep_bounds["errors"])
    assert any("crowding_level" in e for e in rep_bounds["errors"])

    df_bad_derived = df.copy()
    df_bad_derived.loc[0, "staff_total"] = 999
    df_bad_derived.loc[1, "is_weekend"] = 1 - int(df_bad_derived.loc[1, "is_weekend"])
    rep_derived = validate_dataframe(df_bad_derived)
    assert rep_derived["validation_passed"] is False
    assert rep_derived["checks"]["derived_invariants"]["staff_total_mismatches"] == 1
    assert rep_derived["checks"]["derived_invariants"]["is_weekend_mismatches"] == 1


def test_validation_rejects_artifact_copy_parity_mismatch(tmp_path):
    """Verify SHA-256 mismatch against reference artifact copy is caught."""
    tampered = tmp_path / "ER_dataset_tampered.csv"
    df = pd.read_csv(PRIMARY_DATASET).iloc[:24].copy()
    df.to_csv(tampered, index=False)

    report = audit_dataset_file(PRIMARY_DATASET, reference_copy_path=tampered)
    assert report["validation_passed"] is False
    assert report["artifact_parity"]["matches"] is False
    assert any("sha-256 mismatch" in e.lower() for e in report["errors"])


def test_deep_learning_service_honest_provenance_and_unvalidated_horizons():
    """Regression: 7d/30d horizons must not report fabricated validation_metrics or REAL HISTORICAL DATA."""
    state = HospitalState(
        arrival_rate=28.0,
        hour_of_day=14,
        day_of_week=3,
        month=6,
        recent_arrival_history=[20.0 + (i % 10) for i in range(168)],
    )
    res_7d = deep_learning_service.forecast_arrivals(state, horizon="7d")
    res_30d = deep_learning_service.forecast_arrivals(state, horizon="30d")

    assert res_7d.is_available is True
    assert res_7d.forecast_source == "EXPLICIT_HOURLY_SEQUENCE"
    assert "REAL HISTORICAL DATA" not in res_7d.data_source
    assert res_7d.validation_metrics is None

    assert res_30d.is_available is True
    assert res_30d.forecast_source == "EXPLICIT_HOURLY_SEQUENCE"
    assert "REAL HISTORICAL DATA" not in res_30d.data_source
    assert res_30d.validation_metrics is None
