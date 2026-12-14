"""Regression tests for ERFlow versioned model evaluation, immutability, lifecycle gates, and manifest linkage."""

from __future__ import annotations

import json
import pathlib
import sys

import pytest

PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.services.model_manifest import load_and_validate_manifest
from backend.utils.experiment_tracking import (
    BaselineComparisonEntry,
    BaselineComparisonMismatchError,
    DuplicateExperimentError,
    EvaluationNature,
    EvaluationWindows,
    InvalidPromotionError,
    ManifestLinkage,
    ModelEvaluationReport,
    ModelSelectionDecision,
    generate_experiment_id,
    get_runtime_dependency_versions,
    record_surge_experiment_from_report,
    save_experiment_report,
    validate_lifecycle_promotion,
)


def _sample_report(
    *,
    model_id: str = "crowding_classifier",
    model_version: str = "1.1.0-cand",
    experiment_id: str | None = None,
    stage: str = "EXPERIMENTAL",
    dataset_sha: str = "abc123",
    test_window: str = "2024-10-19 -> 2024-12-30",
    baseline_sha: str | None = None,
    baseline_window: str | None = None,
    approved_by: str | None = None,
    leakage_ok: bool = True,
) -> ModelEvaluationReport:
    return ModelEvaluationReport(
        model_id=model_id,
        model_version=model_version,
        experiment_id=experiment_id or generate_experiment_id(model_id, model_version),
        model_algorithm="Logistic Regression Candidate",
        lifecycle_stage=stage,
        training_dataset_version="ER_dataset.csv (UNKNOWN; synthetic)",
        dataset_provenance_status="UNKNOWN (synthetic benchmark only)",
        evaluation_nature=EvaluationNature(
            synthetic_data_evaluation=True,
            unknown_provenance_evaluation=True,
            real_world_validation=False,
            clinical_validation=False,
        ),
        feature_schema_version="supervised-v1.0",
        evaluation_windows=EvaluationWindows(
            training_period="2024-01-01 -> 2024-08-06",
            validation_period="2024-08-07 -> 2024-10-18",
            calibration_period="N/A",
            final_test_period=test_window,
            dataset_sha256=dataset_sha,
            sample_counts={"train": 5256, "validation": 1752, "test": 1752},
        ),
        hyperparameters={"C": 5.0},
        dependency_versions=get_runtime_dependency_versions(),
        evaluation_timestamp="2026-12-09T05:20:00+00:00",
        random_seed="NOT RECORDED",
        evaluation_metrics={"macro_f1": 0.9451, "accuracy": 0.9509},
        baseline_comparisons=[
            BaselineComparisonEntry(
                role="baseline",
                model_name="Majority Class Dummy",
                model_version="baseline",
                dataset_sha256=baseline_sha or dataset_sha,
                evaluation_window=baseline_window or test_window,
                metrics={"macro_f1": 0.1392},
            )
        ],
        selection_decision=ModelSelectionDecision(
            decision="BENCHMARK_ONLY",
            reasoning="Evaluated candidate baseline cleanly on chronological split without clinical approval yet.",
            approved_by=approved_by,
            leakage_audit_passed=leakage_ok,
        ),
        known_limitations=["Synthetic evaluation only; NOT RECORDED metadata preserved."],
    )


def test_unique_experiment_ids_and_historical_preservation(tmp_path: pathlib.Path) -> None:
    id1 = generate_experiment_id("crowding_classifier", "1.0.0")
    id2 = generate_experiment_id("crowding_classifier", "1.0.0")
    assert id1 != id2
    assert id1.startswith("exp-")

    r1 = _sample_report(experiment_id=id1)
    r2 = _sample_report(experiment_id=id2)
    p1_json, p1_md = save_experiment_report(r1, tmp_path)
    p2_json, p2_md = save_experiment_report(r2, tmp_path)

    assert p1_json.exists() and p1_md.exists()
    assert p2_json.exists() and p2_md.exists()
    assert p1_json != p2_json

    idx = json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))
    assert len(idx["experiments"]) == 2
    assert [e["experiment_id"] for e in idx["experiments"]] == [id1, id2]

    # Attempting to overwrite same experiment_id raises DuplicateExperimentError
    with pytest.raises(DuplicateExperimentError):
        save_experiment_report(r1, tmp_path)


def test_schema_validation_missing_metadata_and_baseline_consistency(tmp_path: pathlib.Path) -> None:
    # Missing required metrics -> rejected
    bad = _sample_report().model_dump()
    bad["evaluation_metrics"] = {}
    with pytest.raises(ValueError, match="evaluation_metrics"):
        ModelEvaluationReport.model_validate(bad)

    # Mismatched baseline dataset sha256 -> rejected
    with pytest.raises(ValueError, match="differs from report"):
        _sample_report(dataset_sha="sha_a", baseline_sha="sha_b")

    # Mismatched baseline test window -> rejected
    with pytest.raises(ValueError, match="differs from report"):
        _sample_report(test_window="2024-10 -> 2024-12", baseline_window="2024-01 -> 2024-05")

    # Unknown / NOT RECORDED preserved without fabrication
    r = _sample_report()
    assert r.random_seed == "NOT RECORDED"
    assert r.evaluation_nature.synthetic_data_evaluation is True
    assert r.evaluation_nature.clinical_validation is False


def test_lifecycle_promotion_gates_block_metric_only_or_skipped_promotions() -> None:
    exp = _sample_report(stage="EXPERIMENTAL")

    # Direct jump EXPERIMENTAL -> PRODUCTION must fail even with high metrics
    with pytest.raises(InvalidPromotionError):
        validate_lifecycle_promotion("EXPERIMENTAL", "PRODUCTION", exp, approved_by="Admin")

    # Valid transition EXPERIMENTAL -> VALIDATED
    val = validate_lifecycle_promotion("EXPERIMENTAL", "VALIDATED", exp)
    assert val.lifecycle_stage == "VALIDATED"

    # Promoting VALIDATED -> APPROVED without approved_by sign-off must fail
    with pytest.raises(InvalidPromotionError):
        validate_lifecycle_promotion("VALIDATED", "APPROVED", val)

    # Leakage failure blocks validation/promotion
    leaking = _sample_report(stage="EXPERIMENTAL", leakage_ok=False)
    with pytest.raises(InvalidPromotionError):
        validate_lifecycle_promotion("EXPERIMENTAL", "VALIDATED", leaking)

    # Full valid lifecycle path: EXPERIMENTAL -> VALIDATED -> APPROVED -> PRODUCTION -> DEPRECATED
    app = validate_lifecycle_promotion("VALIDATED", "APPROVED", val, approved_by="ML Lead")
    prod = validate_lifecycle_promotion("APPROVED", "PRODUCTION", app)
    dep = validate_lifecycle_promotion("PRODUCTION", "DEPRECATED", prod)
    assert prod.lifecycle_stage == "PRODUCTION"
    assert dep.lifecycle_stage == "DEPRECATED"


def test_manifest_links_to_valid_experiments_and_automated_recorder(tmp_path: pathlib.Path) -> None:
    manifest = load_and_validate_manifest(PROJECT_ROOT / "backend" / "artifacts", check_checksums=True, check_runtime=True)
    exp_root = PROJECT_ROOT / "ml_model" / "experiments"
    idx = json.loads((exp_root / "index.json").read_text(encoding="utf-8"))
    by_id = {e["experiment_id"]: e for e in idx["experiments"]}

    for mid, entry in manifest.models.items():
        assert entry.latest_experiment_id is not None, f"Model '{mid}' missing latest_experiment_id"
        assert entry.latest_experiment_id in by_id
        rec = by_id[entry.latest_experiment_id]
        assert rec["lifecycle_stage"] == entry.lifecycle_stage
        assert (exp_root / rec["json_path"]).exists()
        assert (exp_root / rec["md_path"]).exists()

    # Automated recording helper saves schema-valid JSON & MD into tmp_path
    surge_json = json.loads((PROJECT_ROOT / "ml_model" / "unsupervised" / "surge_comparative_evaluation.json").read_text(encoding="utf-8"))
    eid = record_surge_experiment_from_report(surge_json, tmp_path)
    assert (tmp_path / "index.json").exists()
    assert eid.startswith("exp-")
