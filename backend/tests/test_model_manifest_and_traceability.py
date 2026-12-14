"""Regression tests for model artifact manifest integrity, compatibility, and API metadata traceability."""

from __future__ import annotations

import json
import pathlib
import shutil

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.services.artifact_loader import ArtifactLoader, artifact_loader
from backend.services.model_manifest import (
    ArtifactCompatibilityError,
    ArtifactIntegrityError,
    CentralModelManifest,
    generate_central_manifest,
    load_and_validate_manifest,
)
from backend.tests.conftest import make_authenticated_headers

REAL_ARTIFACTS = pathlib.Path(__file__).resolve().parents[1] / "artifacts"


def _copy_artifacts_subset(tmp_path: pathlib.Path) -> pathlib.Path:
    dest = tmp_path / "artifacts"
    shutil.copytree(REAL_ARTIFACTS, dest)
    return dest


def test_missing_artifact_and_modified_checksum_fail_before_loading(tmp_path):
    art_dir = _copy_artifacts_subset(tmp_path)

    # 1. Tampered model checksum -> ArtifactIntegrityError before loading
    target = art_dir / "supervised/final_xgb_regressor.pkl"
    target.write_bytes(target.read_bytes() + b"\x00corrupt")
    loader = ArtifactLoader()
    loader.artifacts_dir = str(art_dir)
    with pytest.raises(ArtifactIntegrityError, match="SHA-256 checksum verification failed"):
        loader.load_all()
    assert loader.is_loaded is False
    assert loader.xgb_regressor is None

    # 2. Missing model artifact -> ArtifactIntegrityError
    art_dir2 = _copy_artifacts_subset(tmp_path / "m2")
    (art_dir2 / "deep_learning/er_patient_arrival_lstm.keras").unlink()
    loader2 = ArtifactLoader()
    loader2.artifacts_dir = str(art_dir2)
    with pytest.raises(ArtifactIntegrityError, match="Missing model artifact"):
        loader2.load_all()
    assert loader2.is_loaded is False


def test_missing_preprocessing_artifact_and_invalid_manifest_rejected(tmp_path):
    # 1. Missing preprocessing artifact
    art_dir = _copy_artifacts_subset(tmp_path / "p1")
    (art_dir / "supervised/preprocessor_reg.pkl").unlink()
    loader = ArtifactLoader()
    loader.artifacts_dir = str(art_dir)
    with pytest.raises(ArtifactIntegrityError, match="Missing preprocessing artifact"):
        loader.load_all()
    assert loader.is_loaded is False

    # 2. Invalid / malformed manifest JSON
    art_dir2 = _copy_artifacts_subset(tmp_path / "p2")
    (art_dir2 / "ARTIFACT_MANIFEST.json").write_text("{not-valid-json", encoding="utf-8")
    loader2 = ArtifactLoader()
    loader2.artifacts_dir = str(art_dir2)
    with pytest.raises(ArtifactIntegrityError, match="Invalid model artifact manifest"):
        loader2.load_all()
    assert loader2.is_loaded is False

    # 3. Manifest missing required model entry
    art_dir3 = _copy_artifacts_subset(tmp_path / "p3")
    raw = json.loads((art_dir3 / "ARTIFACT_MANIFEST.json").read_text(encoding="utf-8"))
    del raw["models"]["crowding_classifier"]
    (art_dir3 / "ARTIFACT_MANIFEST.json").write_text(json.dumps(raw), encoding="utf-8")
    loader3 = ArtifactLoader()
    loader3.artifacts_dir = str(art_dir3)
    with pytest.raises(ArtifactIntegrityError, match="missing required production model"):
        loader3.load_all()


def test_feature_schema_mismatch_and_runtime_incompatibility_rejected(tmp_path):
    # 1. Feature schema mismatch in manifest -> ArtifactCompatibilityError
    art_dir = _copy_artifacts_subset(tmp_path / "s1")
    raw = json.loads((art_dir / "ARTIFACT_MANIFEST.json").read_text(encoding="utf-8"))
    raw["models"]["waiting_time_regressor"]["feature_columns"] = ["wrong_col_1", "wrong_col_2"]
    (art_dir / "ARTIFACT_MANIFEST.json").write_text(json.dumps(raw), encoding="utf-8")
    loader = ArtifactLoader()
    loader.artifacts_dir = str(art_dir)
    with pytest.raises(ArtifactCompatibilityError, match="Supervised feature schema mismatch"):
        loader.load_all()
    assert loader.is_loaded is False

    # 2. Runtime incompatibility (incompatible Python / sklearn pin) -> ArtifactCompatibilityError
    art_dir2 = _copy_artifacts_subset(tmp_path / "s2")
    raw2 = json.loads((art_dir2 / "ARTIFACT_MANIFEST.json").read_text(encoding="utf-8"))
    raw2["runtime_requirements"]["scikit_learn"] = "9.9.9"
    (art_dir2 / "ARTIFACT_MANIFEST.json").write_text(json.dumps(raw2), encoding="utf-8")
    loader2 = ArtifactLoader()
    loader2.artifacts_dir = str(art_dir2)
    with pytest.raises(ArtifactCompatibilityError, match="Runtime dependency version mismatch"):
        loader2.load_all()
    assert loader2.is_loaded is False


def test_training_pipeline_manifest_generation_and_validation(tmp_path):
    art_dir = _copy_artifacts_subset(tmp_path)
    (art_dir / "ARTIFACT_MANIFEST.json").unlink()

    manifest = generate_central_manifest(
        art_dir,
        model_version_overrides={"waiting_time_regressor": "1.2.3"},
        trained_at_overrides={"waiting_time_regressor": "2026-12-08T11:00:00Z"},
        validation_status_overrides={"waiting_time_regressor": "PASS (CI VERIFIED)"},
    )
    (art_dir / "ARTIFACT_MANIFEST.json").write_text(manifest.model_dump_json(indent=2), encoding="utf-8")

    validated = load_and_validate_manifest(art_dir, check_checksums=True, check_runtime=True)
    assert isinstance(validated, CentralModelManifest)
    assert validated.models["waiting_time_regressor"].model_version == "1.2.3"
    assert validated.models["waiting_time_regressor"].trained_at == "2026-12-08T11:00:00Z"
    assert validated.models["waiting_time_regressor"].validation_status == "PASS (CI VERIFIED)"


def test_authorized_metadata_endpoints_and_prediction_version_traceability():
    artifact_loader.load_all()
    assert artifact_loader.manifest_verified is True

    admin_headers = make_authenticated_headers(role="ADMINISTRATOR")
    analyst_headers = make_authenticated_headers(role="ANALYST")
    viewer_headers = make_authenticated_headers(role="VIEWER")
    client = TestClient(app)

    # 1. Public /api/health never leaks filesystem paths
    health = client.get("/api/health").json()
    assert health["manifest_verified"] is True
    assert health["model_versions"]["waiting_time_model"] == "1.0.0"
    assert "final_xgb_regressor.pkl" not in json.dumps(health)

    # 2. Unauthenticated and insufficient-role access rejected cleanly
    assert client.get("/api/models/metadata").status_code == 401
    assert client.get("/api/models/metadata", headers=viewer_headers).status_code == 403

    # 3. Analyst gets provenance & validation status WITHOUT internal artifact paths or raw digests
    r_analyst = client.get("/api/models/metadata", headers=analyst_headers)
    assert r_analyst.status_code == 200
    b_analyst = r_analyst.json()
    assert b_analyst["manifest_verified"] is True
    wt_meta = b_analyst["models"]["waiting_time_regressor"]
    assert wt_meta["model_version"] == "1.0.0"
    assert wt_meta["sha256_verified"] is True
    assert "artifact_key" not in wt_meta
    assert "artifact_path" not in wt_meta
    assert "sha256" not in wt_meta
    assert "final_xgb_regressor.pkl" not in json.dumps(b_analyst)

    # 4. Administrator sees logical artifact_key and sha256 (still zero OS absolute filesystem paths)
    r_admin = client.get("/api/models/waiting_time_regressor/metadata", headers=admin_headers)
    assert r_admin.status_code == 200
    admin_model = r_admin.json()["model"]
    assert admin_model["artifact_key"] == "supervised/final_xgb_regressor.pkl"
    assert len(admin_model["sha256"]) == 64

    # Missing model identifier -> 404
    assert client.get("/api/models/nonexistent_model/metadata", headers=admin_headers).status_code == 404

    # 5. Prediction responses embed model_name, model_version, generated_at, validation_status
    payload = {
        "hour_of_day": 12,
        "day_of_week": 2,
        "month": 12,
        "arrival_rate": 24.0,
        "available_beds": 12,
        "available_doctors": 5,
        "available_nurses": 9,
        "patients_waiting": 14,
        "severity_level": 3.0,
        "occupancy_percent": 75.0,
    }
    ov = client.post("/api/dashboard/overview", json=payload, headers=admin_headers)
    assert ov.status_code == 200
    ov_data = ov.json()
    assert ov_data["model_versions"]["waiting_time"] == "1.0.0"
    assert ov_data["generated_at"] is not None
    assert ov_data["waiting_time"]["model_version"] == "1.0.0"
    assert ov_data["waiting_time"]["generated_at"] is not None
    assert "PASS" in ov_data["waiting_time"]["validation_status"]
    assert ov_data["crowding_risk"]["model_version"] == "1.0.0"
    assert ov_data["flow_pattern"]["model_version"] == "1.0.0"
    assert ov_data["surge_detection"]["model_version"] == "1.0.0"


def test_model_health_states_and_enriched_manifest_timestamps():
    from backend.services.monitoring_service import (
        MODEL_HEALTH_AVAILABLE,
        MODEL_HEALTH_DEGRADED,
        MODEL_HEALTH_UNAVAILABLE,
        MODEL_HEALTH_UNKNOWN,
        MODEL_HEALTH_VALIDATION_FAILED,
        monitoring_service,
    )

    artifact_loader.load_all()
    monitoring_service._reset_all()
    assert artifact_loader.last_loaded_at is not None

    analyst_headers = make_authenticated_headers(role="ANALYST")
    client = TestClient(app)

    # /api/health reports authoritative model_health, last_loaded_at, and active Direct Ridge model flag
    health = client.get("/api/health").json()
    assert health["last_loaded_at"] is not None
    assert health["models"]["deep_learning"]["patient_volume_model"] is True
    assert health["model_health"]["waiting_time_model"] == MODEL_HEALTH_AVAILABLE
    assert health["model_health"]["patient_volume_model"] == MODEL_HEALTH_AVAILABLE

    # /api/models/metadata reports algorithm, lifecycle_stage, last_loaded_at, last_evaluation_timestamp
    meta_resp = client.get("/api/models/metadata", headers=analyst_headers)
    assert meta_resp.status_code == 200
    meta_body = meta_resp.json()
    assert meta_body["last_loaded_at"] is not None
    ridge_meta = meta_body["models"]["patient_volume_ridge"]
    assert ridge_meta["model_algorithm"] == ridge_meta["model_type"]
    assert ridge_meta["lifecycle_stage"] == "PRODUCTION"
    assert ridge_meta["last_loaded_at"] is not None
    assert ridge_meta["last_evaluation_timestamp"] is not None
    assert ridge_meta["health_status"] == MODEL_HEALTH_AVAILABLE

    # Authoritative compute_model_health_status state coverage (AVAILABLE, DEGRADED, UNAVAILABLE, VALIDATION_FAILED, UNKNOWN)
    assert (
        monitoring_service.compute_model_health_status("waiting_time_model", {"status": "online"}, None)
        == MODEL_HEALTH_UNKNOWN
    )
    assert (
        monitoring_service.compute_model_health_status(
            "waiting_time_model",
            {"status": "online", "error_count": 1},
            artifact_loader,
        )
        == MODEL_HEALTH_DEGRADED
    )
    assert (
        monitoring_service.compute_model_health_status(
            "waiting_time_model",
            {"status": "offline"},
            artifact_loader,
        )
        == MODEL_HEALTH_UNAVAILABLE
    )
    assert (
        monitoring_service.compute_model_health_status(
            "waiting_time_model",
            {"status": "online", "validation_status": "VALIDATION_FAILED: checksum error"},
            artifact_loader,
        )
        == MODEL_HEALTH_VALIDATION_FAILED
    )
    assert (
        monitoring_service.compute_model_health_status(
            "waiting_time_model",
            {"status": "online", "validation_status": "PASS (PROTOTYPE READY - SYNTHETIC ONLY)"},
            artifact_loader,
        )
        == MODEL_HEALTH_AVAILABLE
    )

