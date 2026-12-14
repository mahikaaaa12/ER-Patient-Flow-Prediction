"""
Centralized Model Artifact Manifest, Integrity Verification, and Compatibility Validator.

Provides:
- Pydantic schemas (`ArtifactDependencySpec`, `ModelManifestEntry`, `CentralModelManifest`)
- Pre-load SHA-256 checksum & manifest integrity verification (`ArtifactIntegrityError`)
- Post-load model / preprocessor / feature-schema / runtime compatibility checks (`ArtifactCompatibilityError`)
- Sanitized metadata view helpers preventing exposure of internal artifact paths to unauthorized callers
- Training pipeline helper (`generate_central_manifest`) for generating verified manifests
"""

from __future__ import annotations

import hashlib
import importlib
import json
import pathlib
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple

from pydantic import BaseModel, Field

from ..utils.feature_engineering import LSTM_FEATURE_COLUMNS
from ..utils.forecasting_models import (
    REQUIRED_HISTORY_HOURS,
    RIDGE_FEATURE_NAMES_168H,
    RIDGE_MODEL_VERSION,
    RIDGE_SCHEMA_VERSION,
)


SUPERVISED_FEATURE_COLUMNS: Tuple[str, ...] = (
    "hour_of_day",
    "day_of_week",
    "is_weekend",
    "month",
    "arrival_rate",
    "available_beds",
    "available_doctors",
    "available_nurses",
    "patients_waiting",
    "severity_level",
    "occupancy_percent",
    "patients_per_bed",
    "staff_total",
    "patients_per_staff",
    "season",
    "time_period",
)

UNSUPERVISED_FEATURE_COLUMNS: Tuple[str, ...] = (
    "arrival_rate",
    "waiting_time_minutes",
    "severity_level",
    "occupancy_percent",
    "patients_per_bed",
    "patients_per_staff",
)

MONITORING_KEY_TO_MODEL_ID: Dict[str, str] = {
    "waiting_time_model": "waiting_time_regressor",
    "crowding_model": "crowding_classifier",
    "flow_pattern_model": "flow_pattern_clusterer",
    "high_demand_model": "surge_detector",
    "patient_volume_model": "patient_volume_ridge",
}


class ArtifactManifestError(RuntimeError):
    """Base error raised when a model manifest or artifact fails validation."""


class ArtifactIntegrityError(ArtifactManifestError):
    """Raised when a manifest is invalid or an artifact file is missing / checksum-mismatched."""


class ArtifactCompatibilityError(ArtifactManifestError):
    """Raised when runtime versions, preprocessors, or feature schemas fail compatibility verification."""


class ArtifactDependencySpec(BaseModel):
    """Inventory entry for a preprocessor, scaler, encoder, PCA transform, or model config file."""

    artifact_id: str
    artifact_type: Literal["model", "preprocessor", "scaler", "encoder", "pca", "config", "metadata", "dataset"]
    artifact_path: str
    sha256: str = Field(..., min_length=64, max_length=64)
    library_versions: Dict[str, str] = Field(default_factory=dict)
    original_training_library_versions: Dict[str, str] = Field(default_factory=dict)
    trained_at: str = Field(default="NOT RECORDED")
    feature_schema_version: Optional[str] = None
    expected_features: Optional[List[str]] = None


class ModelManifestEntry(BaseModel):
    """Traceability record describing a single production ML/DL inference model."""

    model_id: str
    monitoring_key: str
    model_name: str
    model_version: str
    model_type: str
    artifact_path: Optional[str] = None
    sha256: Optional[str] = None
    training_dataset_version: str
    dataset_provenance_ref: str
    feature_schema_version: str
    feature_columns: List[str] = Field(default_factory=list)
    preprocessing_dependencies: List[str] = Field(default_factory=list)
    python_version: str
    original_training_python_version: str = Field(default="NOT RECORDED")
    library_versions: Dict[str, str] = Field(default_factory=dict)
    original_training_library_versions: Dict[str, str] = Field(default_factory=dict)
    trained_at: str = Field(default="NOT RECORDED")
    evaluation_report: str
    validation_status: str
    lifecycle_stage: Literal["EXPERIMENTAL", "VALIDATED", "APPROVED", "PRODUCTION", "DEPRECATED"] = Field(
        default="EXPERIMENTAL"
    )
    latest_experiment_id: Optional[str] = None
    experiments_index_ref: str = Field(default="ml_model/experiments/index.json")


class CentralModelManifest(BaseModel):
    """Centralized, checksum-verified manifest governing all production ERFlow ML artifacts."""

    manifest_version: str = Field(default="2.0.0")
    generated_at_utc: str
    runtime_requirements: Dict[str, str]
    verified_runtime: Dict[str, str] = Field(default_factory=dict)
    training_provenance: Dict[str, Any] = Field(default_factory=dict)
    models: Dict[str, ModelManifestEntry]
    preprocessing_components: Dict[str, ArtifactDependencySpec]
    checksums_sha256: Dict[str, str] = Field(default_factory=dict)


def compute_file_sha256(path: pathlib.Path) -> str:
    """Compute hex SHA-256 digest of a file."""
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def check_runtime_compatibility(manifest: CentralModelManifest) -> None:
    """Verify active Python and ML library versions against manifest runtime requirements."""
    reqs = manifest.runtime_requirements
    py_req = reqs.get("python")
    if py_req and py_req not in {"UNKNOWN", "NOT RECORDED"}:
        req_parts = py_req.split(".")[:2]
        actual_parts = [str(sys.version_info.major), str(sys.version_info.minor)]
        if actual_parts != req_parts:
            raise ArtifactCompatibilityError(
                f"Incompatible Python minor version: active {'.'.join(actual_parts)} != required {'.'.join(req_parts)}"
            )

    module_map = {
        "numpy": "numpy",
        "pandas": "pandas",
        "scikit_learn": "sklearn",
        "xgboost": "xgboost",
        "joblib": "joblib",
        "h5py": "h5py",
    }
    for req_key, mod_name in module_map.items():
        expected = reqs.get(req_key)
        if not expected or expected in {"UNKNOWN", "NOT RECORDED"}:
            continue
        try:
            mod = importlib.import_module(mod_name)
        except ImportError as exc:
            raise ArtifactCompatibilityError(
                f"Required runtime dependency '{req_key}' is not installed: {exc}"
            ) from exc
        actual_ver = str(getattr(mod, "__version__", "UNKNOWN"))
        if actual_ver != expected:
            raise ArtifactCompatibilityError(
                f"Runtime dependency version mismatch for '{req_key}': active={actual_ver}, manifest_required={expected}"
            )


def verify_manifest_checksums(
    manifest: CentralModelManifest,
    artifact_root: pathlib.Path,
) -> None:
    """
    Verify presence and SHA-256 checksums of all registered models and preprocessing
    artifacts strictly BEFORE deserialization.
    """
    required_models = {
        "waiting_time_regressor",
        "crowding_classifier",
        "flow_pattern_clusterer",
        "surge_detector",
        "patient_volume_ridge",
        "patient_volume_lstm",
    }
    missing_models = required_models - set(manifest.models.keys())
    if missing_models:
        raise ArtifactIntegrityError(
            f"Manifest is missing required production model definitions: {sorted(missing_models)}"
        )

    # Check every preprocessing component
    for comp_id, comp in manifest.preprocessing_components.items():
        target = (artifact_root / comp.artifact_path).resolve()
        if not target.exists() or not target.is_file():
            raise ArtifactIntegrityError(
                f"Missing preprocessing artifact '{comp_id}' at manifest path '{comp.artifact_path}'."
            )
        actual = compute_file_sha256(target)
        if actual != comp.sha256:
            raise ArtifactIntegrityError(
                f"SHA-256 checksum verification failed for preprocessing component '{comp_id}' "
                f"('{comp.artifact_path}'): expected {comp.sha256}, got {actual}."
            )

    # Check every model entry and its preprocessing references
    for model_id, entry in manifest.models.items():
        for dep_id in entry.preprocessing_dependencies:
            if dep_id not in manifest.preprocessing_components:
                raise ArtifactIntegrityError(
                    f"Model '{model_id}' references unknown preprocessing dependency '{dep_id}'."
                )
        if entry.artifact_path is not None:
            target = (artifact_root / entry.artifact_path).resolve()
            if not target.exists() or not target.is_file():
                raise ArtifactIntegrityError(
                    f"Missing model artifact '{model_id}' at manifest path '{entry.artifact_path}'."
                )
            if not entry.sha256:
                raise ArtifactIntegrityError(
                    f"Manifest entry '{model_id}' defines artifact_path without a SHA-256 checksum."
                )
            actual = compute_file_sha256(target)
            if actual != entry.sha256:
                raise ArtifactIntegrityError(
                    f"SHA-256 checksum verification failed for model '{model_id}' "
                    f"('{entry.artifact_path}'): expected {entry.sha256}, got {actual}."
                )

    # Verify flat checksum table consistency if populated
    for rel_path, expected_sha in manifest.checksums_sha256.items():
        target = (artifact_root / rel_path).resolve()
        if not target.exists():
            raise ArtifactIntegrityError(f"Missing manifest checksum target '{rel_path}'.")
        actual = compute_file_sha256(target)
        if actual != expected_sha:
            raise ArtifactIntegrityError(
                f"SHA-256 checksum mismatch in checksums_sha256 for '{rel_path}'."
            )


def load_and_validate_manifest(
    artifact_root: pathlib.Path,
    *,
    manifest_filename: str = "ARTIFACT_MANIFEST.json",
    check_checksums: bool = True,
    check_runtime: bool = True,
) -> CentralModelManifest:
    """Load, schema-validate, and integrity-check the centralized artifact manifest."""
    manifest_path = artifact_root / manifest_filename
    if not manifest_path.exists():
        raise ArtifactIntegrityError(
            f"Central model artifact manifest not found at '{manifest_path.name}'."
        )
    try:
        raw_text = manifest_path.read_text(encoding="utf-8")
        raw_data = json.loads(raw_text)
        manifest = CentralModelManifest.model_validate(raw_data)
    except Exception as exc:
        raise ArtifactIntegrityError(f"Invalid model artifact manifest format: {exc}") from exc

    if check_runtime:
        check_runtime_compatibility(manifest)
    if check_checksums:
        verify_manifest_checksums(manifest, artifact_root)
    return manifest


def verify_loaded_model_compatibility(
    manifest: CentralModelManifest,
    *,
    xgb_classifier: Any,
    xgb_regressor: Any,
    supervised_preprocessor: Any,
    label_encoder: Any,
    kmeans_model: Any,
    unsupervised_scaler: Any,
    pca_model: Any,
    lstm_model: Any,
    lstm_feature_scaler: Any,
    lstm_target_scaler: Any,
    lstm_config: Dict[str, Any],
    ridge_forecaster: Optional[Dict[str, Any]] = None,
) -> None:
    """
    Validate post-load compatibility between loaded model objects, preprocessing pipelines,
    and expected feature schemas. Raises ArtifactCompatibilityError on any mismatch.
    """
    # 1. Supervised preprocessor & XGBoost models
    prep_features = tuple(str(c) for c in getattr(supervised_preprocessor, "feature_names_in_", ()))
    expected_sup = tuple(manifest.models["waiting_time_regressor"].feature_columns)
    if expected_sup != SUPERVISED_FEATURE_COLUMNS or prep_features != expected_sup:
        raise ArtifactCompatibilityError(
            f"Supervised feature schema mismatch: preprocessor has {prep_features}, expected {SUPERVISED_FEATURE_COLUMNS}."
        )

    clf_features = tuple(manifest.models["crowding_classifier"].feature_columns)
    if clf_features != SUPERVISED_FEATURE_COLUMNS:
        raise ArtifactCompatibilityError(
            f"Crowding classifier manifest feature schema mismatch: {clf_features}."
        )

    n_reg = int(getattr(xgb_regressor, "n_features_in_", -1))
    n_clf = int(getattr(xgb_classifier, "n_features_in_", -1))
    try:
        out_width = len(supervised_preprocessor.get_feature_names_out())
    except Exception:
        out_width = -1
    if out_width <= 0 or n_reg != out_width or n_clf != out_width:
        raise ArtifactCompatibilityError(
            f"Supervised preprocessor output width ({out_width}) incompatible with XGBoost inputs "
            f"(regressor={n_reg}, classifier={n_clf})."
        )

    classes = {str(c) for c in getattr(label_encoder, "classes_", [])}
    if not {"Low", "Moderate", "High", "Critical"}.issubset(classes):
        raise ArtifactCompatibilityError(
            f"Unexpected crowding label encoder classes: {sorted(classes)}"
        )

    # 2. Unsupervised K-Means + StandardScaler + PCA
    unsup_scaler_feats = tuple(str(c) for c in getattr(unsupervised_scaler, "feature_names_in_", ()))
    expected_unsup = tuple(manifest.models["flow_pattern_clusterer"].feature_columns)
    if expected_unsup != UNSUPERVISED_FEATURE_COLUMNS or unsup_scaler_feats != expected_unsup:
        raise ArtifactCompatibilityError(
            f"Unsupervised scaler feature schema mismatch: scaler has {unsup_scaler_feats}, expected {UNSUPERVISED_FEATURE_COLUMNS}."
        )
    if int(getattr(kmeans_model, "n_features_in_", -1)) != len(UNSUPERVISED_FEATURE_COLUMNS):
        raise ArtifactCompatibilityError("KMeans n_features_in_ does not match unsupervised feature schema.")
    if int(getattr(kmeans_model, "n_clusters", -1)) != 3:
        raise ArtifactCompatibilityError("KMeans cluster count mismatch (expected 3 operational clusters).")
    if int(getattr(pca_model, "n_features_in_", -1)) != len(UNSUPERVISED_FEATURE_COLUMNS):
        raise ArtifactCompatibilityError("PCA n_features_in_ does not match unsupervised feature schema.")

    # 3. LSTM model, scalers, and config
    lstm_scaler_feats = tuple(str(c) for c in getattr(lstm_feature_scaler, "feature_names_in_", ()))
    expected_lstm = tuple(manifest.models["patient_volume_lstm"].feature_columns)
    cfg_feats = tuple(str(c) for c in lstm_config.get("feature_columns", []))
    if (
        expected_lstm != tuple(LSTM_FEATURE_COLUMNS)
        or lstm_scaler_feats != expected_lstm
        or cfg_feats != expected_lstm
    ):
        raise ArtifactCompatibilityError(
            "LSTM feature schema mismatch across manifest, feature scaler, and er_lstm_config.json."
        )
    if int(lstm_config.get("sequence_length", -1)) != 168:
        raise ArtifactCompatibilityError("LSTM sequence_length mismatch (expected 168).")
    if int(getattr(lstm_target_scaler, "n_features_in_", -1)) != 4:
        raise ArtifactCompatibilityError("LSTM target_scaler width mismatch (expected 4 horizons).")
    if getattr(lstm_model, "k_lstm1", None) is None or lstm_model.k_lstm1.shape[0] != len(LSTM_FEATURE_COLUMNS):
        raise ArtifactCompatibilityError("LSTM input kernel shape mismatch against 17-feature schema.")
    if getattr(lstm_model, "k_d2", None) is None or lstm_model.k_d2.shape[1] != 4:
        raise ArtifactCompatibilityError("LSTM output head shape mismatch against 4 horizon outputs.")

    # 4. Statistical Direct Ridge Forecaster (Primary Production Arrival Forecaster)
    if ridge_forecaster is None:
        raise ArtifactCompatibilityError("Statistical Direct Ridge forecaster bundle is not loaded.")
    ridge_feats = tuple(str(c) for c in ridge_forecaster.get("feature_names", ()))
    expected_ridge = tuple(manifest.models["patient_volume_ridge"].feature_columns)
    if expected_ridge != RIDGE_FEATURE_NAMES_168H or ridge_feats != expected_ridge:
        raise ArtifactCompatibilityError(
            "Statistical Direct Ridge feature schema mismatch between manifest and model bundle."
        )
    if int(ridge_forecaster.get("required_history_hours", -1)) != REQUIRED_HISTORY_HOURS:
        raise ArtifactCompatibilityError("Statistical Direct Ridge required_history_hours mismatch (expected 168).")
    cum_models = ridge_forecaster.get("cumulative_models") or {}
    if set(cum_models.keys()) != {1, 3, 6, 24}:
        raise ArtifactCompatibilityError("Statistical Direct Ridge missing required cumulative horizon models {1,3,6,24}.")
    hourly_models = ridge_forecaster.get("hourly_models") or {}
    if len(hourly_models) != 24:
        raise ArtifactCompatibilityError("Statistical Direct Ridge missing 24-hour hourly profile models.")


def _lookup_latest_experiment_metadata(
    entry: ModelManifestEntry,
    artifact_root: Optional[pathlib.Path] = None,
) -> Dict[str, Optional[str]]:
    """
    Look up latest evaluation timestamp & decision for a manifest entry from
    the experiments index file without exposing raw filesystem paths.
    """
    candidate_paths: List[pathlib.Path] = []
    if artifact_root is not None:
        candidate_paths.append(artifact_root / "experiments" / "index.json")
        candidate_paths.append(artifact_root.parent / entry.experiments_index_ref)
        candidate_paths.append(artifact_root.parent.parent / entry.experiments_index_ref)
    repo_root = pathlib.Path(__file__).resolve().parents[2]
    candidate_paths.append(repo_root / entry.experiments_index_ref)
    candidate_paths.append(repo_root / "ml_model" / "experiments" / "index.json")

    index_path = next((p for p in candidate_paths if p.exists() and p.is_file()), None)
    if index_path is None:
        return {}

    try:
        raw = json.loads(index_path.read_text(encoding="utf-8"))
        experiments = raw.get("experiments") or []
    except Exception:
        return {}

    matched: Optional[Dict[str, Any]] = None
    if entry.latest_experiment_id:
        for rec in experiments:
            if rec.get("experiment_id") == entry.latest_experiment_id:
                matched = rec
                break

    if matched is None:
        for rec in reversed(experiments):
            if rec.get("model_id") == entry.model_id and rec.get("model_version") == entry.model_version:
                matched = rec
                break

    if not matched:
        return {}

    return {
        "last_evaluation_timestamp": matched.get("evaluation_timestamp"),
        "evaluation_decision": matched.get("decision"),
        "latest_experiment_id": matched.get("experiment_id") or entry.latest_experiment_id,
    }


def sanitize_model_metadata_entry(
    entry: ModelManifestEntry,
    manifest: CentralModelManifest,
    *,
    include_internal: bool = False,
    artifact_root: Optional[pathlib.Path] = None,
    last_loaded_at: Optional[str] = None,
    manifest_verified: bool = True,
    health_status: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Serialize a manifest model entry for API consumers.
    Never exposes raw OS filesystem paths; omits even relative artifact paths unless
    `include_internal=True` (administrator monitoring permission).
    """
    deps = []
    for dep_id in entry.preprocessing_dependencies:
        comp = manifest.preprocessing_components.get(dep_id)
        if comp:
            dep_item: Dict[str, Any] = {
                "artifact_id": comp.artifact_id,
                "artifact_type": comp.artifact_type,
                "sha256_verified": bool(manifest_verified),
                "checksum_prefix": comp.sha256[:12],
                "library_versions": comp.library_versions,
                "trained_at": comp.trained_at,
            }
            if include_internal:
                dep_item["artifact_key"] = comp.artifact_path
                dep_item["sha256"] = comp.sha256
            deps.append(dep_item)

    exp_meta = _lookup_latest_experiment_metadata(entry, artifact_root=artifact_root)

    payload: Dict[str, Any] = {
        "model_id": entry.model_id,
        "monitoring_key": entry.monitoring_key,
        "model_name": entry.model_name,
        "model_version": entry.model_version,
        "model_type": entry.model_type,
        "model_algorithm": entry.model_type,
        "lifecycle_stage": entry.lifecycle_stage,
        "sha256_verified": bool(manifest_verified),
        "checksum_prefix": entry.sha256[:12] if entry.sha256 else None,
        "training_dataset_version": entry.training_dataset_version,
        "dataset_provenance_ref": entry.dataset_provenance_ref,
        "feature_schema_version": entry.feature_schema_version,
        "feature_columns": list(entry.feature_columns),
        "preprocessing_dependencies": deps,
        "python_version": entry.python_version,
        "original_training_python_version": entry.original_training_python_version,
        "library_versions": entry.library_versions,
        "original_training_library_versions": entry.original_training_library_versions,
        "trained_at": entry.trained_at,
        "last_loaded_at": last_loaded_at,
        "evaluation_report": entry.evaluation_report,
        "last_evaluation_timestamp": exp_meta.get("last_evaluation_timestamp"),
        "evaluation_decision": exp_meta.get("evaluation_decision"),
        "latest_experiment_id": exp_meta.get("latest_experiment_id") or entry.latest_experiment_id,
        "validation_status": entry.validation_status,
    }
    if health_status is not None:
        payload["health_status"] = health_status
    if include_internal:
        payload["artifact_key"] = entry.artifact_path
        payload["sha256"] = entry.sha256
    return payload


def generate_central_manifest(
    artifact_root: pathlib.Path,
    *,
    model_version_overrides: Optional[Dict[str, str]] = None,
    trained_at_overrides: Optional[Dict[str, str]] = None,
    validation_status_overrides: Optional[Dict[str, str]] = None,
) -> CentralModelManifest:
    """
    Build a complete, SHA-256-verified CentralModelManifest directly from artifacts under
    `artifact_root`. Used both by build/registration scripts and training pipelines.
    """
    import h5py
    import joblib
    import numpy as np
    import pandas as pd
    import sklearn
    import xgboost as xgb
    import zipfile

    ver_ov = model_version_overrides or {}
    ts_ov = trained_at_overrides or {}
    val_ov = validation_status_overrides or {}

    py_exact = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    runtime_reqs = {
        "python": py_exact,
        "numpy": np.__version__,
        "pandas": pd.__version__,
        "scikit_learn": sklearn.__version__,
        "xgboost": xgb.__version__,
        "joblib": joblib.__version__,
        "h5py": h5py.__version__,
    }

    # Inspect verifiable keras save timestamp if present inside .keras archive
    keras_trained_at = "NOT RECORDED"
    keras_orig_ver = "NOT RECORDED"
    keras_path = artifact_root / "deep_learning/er_patient_arrival_lstm.keras"
    if keras_path.exists():
        with zipfile.ZipFile(keras_path, "r") as zf:
            if "metadata.json" in zf.namelist():
                meta = json.loads(zf.read("metadata.json").decode("utf-8"))
                keras_trained_at = str(meta.get("date_saved") or "NOT RECORDED")
                if meta.get("keras_version"):
                    keras_orig_ver = str(meta["keras_version"])

    lstm_cfg_path = artifact_root / "deep_learning/er_lstm_config.json"
    lstm_cfg = json.loads(lstm_cfg_path.read_text(encoding="utf-8")) if lstm_cfg_path.exists() else {}

    ridge_trained_at = "NOT RECORDED"
    ridge_orig_sklearn = sklearn.__version__
    ridge_path = artifact_root / "deep_learning/statistical_direct_ridge.joblib"
    if ridge_path.exists():
        try:
            ridge_meta = joblib.load(ridge_path)
            ridge_trained_at = str(ridge_meta.get("trained_at_utc") or "NOT RECORDED")
        except Exception:
            pass

    def _sha(rel: str) -> str:
        target = artifact_root / rel
        if not target.exists():
            raise ArtifactIntegrityError(f"Cannot build manifest: missing file '{rel}'")
        return compute_file_sha256(target)

    # Link latest experiment IDs and lifecycle stages from ml_model/experiments/index.json when present
    exp_index: Dict[str, Dict[str, Any]] = {}
    for candidate_root in (artifact_root.parent, artifact_root.resolve().parents[1]):
        idx_file = candidate_root / "ml_model" / "experiments" / "index.json"
        if not idx_file.exists():
            idx_file = candidate_root / "experiments" / "index.json"
        if idx_file.exists():
            try:
                raw_idx = json.loads(idx_file.read_text(encoding="utf-8"))
                for item in raw_idx.get("experiments", []):
                    if isinstance(item, dict) and item.get("model_id"):
                        exp_index[item["model_id"]] = item
                break
            except Exception:
                pass

    def _exp_stage(mid: str, default_stage: str) -> str:
        return str(exp_index.get(mid, {}).get("lifecycle_stage") or default_stage)

    def _exp_id(mid: str) -> Optional[str]:
        return exp_index.get(mid, {}).get("experiment_id")

    preprocessing_components: Dict[str, ArtifactDependencySpec] = {
        "supervised_preprocessor": ArtifactDependencySpec(
            artifact_id="supervised_preprocessor",
            artifact_type="preprocessor",
            artifact_path="supervised/preprocessor_reg.pkl",
            sha256=_sha("supervised/preprocessor_reg.pkl"),
            library_versions={"scikit_learn": sklearn.__version__, "joblib": joblib.__version__},
            original_training_library_versions={"scikit_learn": "1.6.1"},
            trained_at="NOT RECORDED",
            feature_schema_version="supervised-v1.0",
            expected_features=list(SUPERVISED_FEATURE_COLUMNS),
        ),
        "crowding_label_encoder": ArtifactDependencySpec(
            artifact_id="crowding_label_encoder",
            artifact_type="encoder",
            artifact_path="supervised/label_encoder.pkl",
            sha256=_sha("supervised/label_encoder.pkl"),
            library_versions={"scikit_learn": sklearn.__version__, "joblib": joblib.__version__},
            original_training_library_versions={"scikit_learn": "1.6.1"},
            trained_at="NOT RECORDED",
        ),
        "unsupervised_scaler": ArtifactDependencySpec(
            artifact_id="unsupervised_scaler",
            artifact_type="scaler",
            artifact_path="unsupervised/unsupervised_scaler.joblib",
            sha256=_sha("unsupervised/unsupervised_scaler.joblib"),
            library_versions={"scikit_learn": sklearn.__version__, "joblib": joblib.__version__},
            original_training_library_versions={"scikit_learn": "1.5.0"},
            trained_at="NOT RECORDED",
            feature_schema_version="unsupervised-v1.0",
            expected_features=list(UNSUPERVISED_FEATURE_COLUMNS),
        ),
        "unsupervised_pca": ArtifactDependencySpec(
            artifact_id="unsupervised_pca",
            artifact_type="pca",
            artifact_path="unsupervised/pca_model.joblib",
            sha256=_sha("unsupervised/pca_model.joblib"),
            library_versions={"scikit_learn": sklearn.__version__, "joblib": joblib.__version__},
            original_training_library_versions={"scikit_learn": "1.5.0"},
            trained_at="NOT RECORDED",
            feature_schema_version="unsupervised-v1.0",
        ),
        "unsupervised_cluster_profiles": ArtifactDependencySpec(
            artifact_id="unsupervised_cluster_profiles",
            artifact_type="metadata",
            artifact_path="unsupervised/cluster_profiles.json",
            sha256=_sha("unsupervised/cluster_profiles.json"),
            trained_at="NOT RECORDED",
        ),
        "unsupervised_kmeans_model": ArtifactDependencySpec(
            artifact_id="unsupervised_kmeans_model",
            artifact_type="model",
            artifact_path="unsupervised/kmeans_model.joblib",
            sha256=_sha("unsupervised/kmeans_model.joblib"),
            library_versions={"scikit_learn": sklearn.__version__, "joblib": joblib.__version__},
            original_training_library_versions={"scikit_learn": "1.5.0"},
            trained_at="NOT RECORDED",
            feature_schema_version="unsupervised-v1.0",
            expected_features=list(UNSUPERVISED_FEATURE_COLUMNS),
        ),
        "lstm_feature_scaler": ArtifactDependencySpec(
            artifact_id="lstm_feature_scaler",
            artifact_type="scaler",
            artifact_path="deep_learning/er_feature_scaler.pkl",
            sha256=_sha("deep_learning/er_feature_scaler.pkl"),
            library_versions={"scikit_learn": sklearn.__version__, "joblib": joblib.__version__},
            original_training_library_versions={"scikit_learn": "1.6.1"},
            trained_at="NOT RECORDED",
            feature_schema_version="lstm-v1.0",
            expected_features=list(LSTM_FEATURE_COLUMNS),
        ),
        "lstm_target_scaler": ArtifactDependencySpec(
            artifact_id="lstm_target_scaler",
            artifact_type="scaler",
            artifact_path="deep_learning/er_target_scaler.pkl",
            sha256=_sha("deep_learning/er_target_scaler.pkl"),
            library_versions={"scikit_learn": sklearn.__version__, "joblib": joblib.__version__},
            original_training_library_versions={"scikit_learn": "1.6.1"},
            trained_at="NOT RECORDED",
        ),
        "lstm_config": ArtifactDependencySpec(
            artifact_id="lstm_config",
            artifact_type="config",
            artifact_path="deep_learning/er_lstm_config.json",
            sha256=_sha("deep_learning/er_lstm_config.json"),
            trained_at="NOT RECORDED",
            feature_schema_version="lstm-v1.0",
            expected_features=list(lstm_cfg.get("feature_columns") or LSTM_FEATURE_COLUMNS),
        ),
    }

    models: Dict[str, ModelManifestEntry] = {
        "waiting_time_regressor": ModelManifestEntry(
            model_id="waiting_time_regressor",
            monitoring_key="waiting_time_model",
            model_name="XGBoost Regressor",
            model_version=ver_ov.get("waiting_time_regressor", "1.0.0"),
            model_type="XGBoost Regressor",
            artifact_path="supervised/final_xgb_regressor.pkl",
            sha256=_sha("supervised/final_xgb_regressor.pkl"),
            training_dataset_version="ER_dataset.csv (origin UNKNOWN; synthetic 8,760 hourly rows)",
            dataset_provenance_ref="docs/DATASET_PROVENANCE.md",
            feature_schema_version="supervised-v1.0",
            feature_columns=list(SUPERVISED_FEATURE_COLUMNS),
            preprocessing_dependencies=["supervised_preprocessor"],
            python_version=py_exact,
            original_training_python_version="NOT RECORDED",
            library_versions={"xgboost": xgb.__version__, "scikit_learn": sklearn.__version__, "joblib": joblib.__version__},
            original_training_library_versions={"xgboost": "2.1.4 (booster [2,1,4])", "scikit_learn": "1.6.1"},
            trained_at=ts_ov.get("waiting_time_regressor", "NOT RECORDED"),
            evaluation_report="ml_model/XGBOOST_WAITING_TIME_EVALUATION.md",
            validation_status=val_ov.get("waiting_time_regressor", "PASS (PROTOTYPE READY - SYNTHETIC ONLY)"),
            lifecycle_stage=_exp_stage("waiting_time_regressor", "PRODUCTION"),
            latest_experiment_id=_exp_id("waiting_time_regressor"),
        ),
        "crowding_classifier": ModelManifestEntry(
            model_id="crowding_classifier",
            monitoring_key="crowding_model",
            model_name="XGBoost Classifier",
            model_version=ver_ov.get("crowding_classifier", "1.0.0"),
            model_type="XGBoost Classifier",
            artifact_path="supervised/final_xgb_classifier.pkl",
            sha256=_sha("supervised/final_xgb_classifier.pkl"),
            training_dataset_version="ER_dataset.csv (origin UNKNOWN; synthetic 8,760 hourly rows)",
            dataset_provenance_ref="docs/DATASET_PROVENANCE.md",
            feature_schema_version="supervised-v1.0",
            feature_columns=list(SUPERVISED_FEATURE_COLUMNS),
            preprocessing_dependencies=["supervised_preprocessor", "crowding_label_encoder"],
            python_version=py_exact,
            original_training_python_version="NOT RECORDED",
            library_versions={"xgboost": xgb.__version__, "scikit_learn": sklearn.__version__, "joblib": joblib.__version__},
            original_training_library_versions={"xgboost": "2.1.4 (booster [2,1,4])", "scikit_learn": "1.6.1"},
            trained_at=ts_ov.get("crowding_classifier", "NOT RECORDED"),
            evaluation_report="ml_model/XGBOOST_CROWDING_EVALUATION.md",
            validation_status=val_ov.get("crowding_classifier", "PASS (PROTOTYPE READY - SYNTHETIC ONLY)"),
            lifecycle_stage=_exp_stage("crowding_classifier", "PRODUCTION"),
            latest_experiment_id=_exp_id("crowding_classifier"),
        ),
        "flow_pattern_clusterer": ModelManifestEntry(
            model_id="flow_pattern_clusterer",
            monitoring_key="flow_pattern_model",
            model_name="K-Means Clustering",
            model_version=ver_ov.get("flow_pattern_clusterer", "1.0.0"),
            model_type="K-Means (K=3) + PCA (2D)",
            artifact_path="unsupervised/kmeans_model.joblib",
            sha256=_sha("unsupervised/kmeans_model.joblib"),
            training_dataset_version="ER_dataset.csv (origin UNKNOWN; synthetic 8,760 hourly rows)",
            dataset_provenance_ref="docs/DATASET_PROVENANCE.md",
            feature_schema_version="unsupervised-v1.0",
            feature_columns=list(UNSUPERVISED_FEATURE_COLUMNS),
            preprocessing_dependencies=["unsupervised_scaler", "unsupervised_pca", "unsupervised_cluster_profiles"],
            python_version=py_exact,
            original_training_python_version="NOT RECORDED",
            library_versions={"scikit_learn": sklearn.__version__, "joblib": joblib.__version__},
            original_training_library_versions={"scikit_learn": "1.5.0"},
            trained_at=ts_ov.get("flow_pattern_clusterer", "NOT RECORDED"),
            evaluation_report="ml_model/ML_VALIDATION_REPORT.md",
            validation_status=val_ov.get("flow_pattern_clusterer", "PASS (PROTOTYPE READY - SYNTHETIC ONLY)"),
            lifecycle_stage=_exp_stage("flow_pattern_clusterer", "PRODUCTION"),
            latest_experiment_id=_exp_id("flow_pattern_clusterer"),
        ),
        "surge_detector": ModelManifestEntry(
            model_id="surge_detector",
            monitoring_key="high_demand_model",
            model_name="Hybrid K-Means and Statistical Surge Detector",
            model_version=ver_ov.get("surge_detector", "1.0.0"),
            model_type="4-State Hybrid K-Means Tail + Diurnal Statistical Thresholds",
            artifact_path=None,
            sha256=None,
            training_dataset_version="ER_dataset.csv (origin UNKNOWN; synthetic 8,760 hourly rows)",
            dataset_provenance_ref="docs/DATASET_PROVENANCE.md",
            feature_schema_version="unsupervised-v1.0",
            feature_columns=list(UNSUPERVISED_FEATURE_COLUMNS),
            preprocessing_dependencies=["unsupervised_kmeans_model", "unsupervised_scaler", "unsupervised_cluster_profiles"],
            python_version=py_exact,
            original_training_python_version="NOT RECORDED",
            library_versions={"scikit_learn": sklearn.__version__, "numpy": np.__version__},
            original_training_library_versions={"scikit_learn": "1.5.0"},
            trained_at=ts_ov.get("surge_detector", "NOT RECORDED"),
            evaluation_report="ml_model/SURGE_DETECTION_EVALUATION.md",
            validation_status=val_ov.get("surge_detector", "PASS (4-STATE CALIBRATED - SYNTHETIC ONLY)"),
            lifecycle_stage=_exp_stage("surge_detector", "PRODUCTION"),
            latest_experiment_id=_exp_id("surge_detector"),
        ),
        "patient_volume_ridge": ModelManifestEntry(
            model_id="patient_volume_ridge",
            monitoring_key="patient_volume_model",
            model_name="Statistical Direct Ridge Forecaster",
            model_version=ver_ov.get("patient_volume_ridge", RIDGE_MODEL_VERSION),
            model_type="Direct Multi-Horizon Ridge Regression (Causal 168h Features)",
            artifact_path="deep_learning/statistical_direct_ridge.joblib",
            sha256=_sha("deep_learning/statistical_direct_ridge.joblib"),
            training_dataset_version="ER_dataset.csv (origin UNKNOWN; synthetic 8,760 hourly rows; pre-test split)",
            dataset_provenance_ref="docs/DATASET_PROVENANCE.md",
            feature_schema_version=RIDGE_SCHEMA_VERSION,
            feature_columns=list(RIDGE_FEATURE_NAMES_168H),
            preprocessing_dependencies=[],
            python_version=py_exact,
            original_training_python_version=py_exact,
            library_versions={"scikit_learn": sklearn.__version__, "numpy": np.__version__, "joblib": joblib.__version__},
            original_training_library_versions={"scikit_learn": ridge_orig_sklearn, "joblib": joblib.__version__},
            trained_at=ts_ov.get("patient_volume_ridge", ridge_trained_at),
            evaluation_report="ml_model/FORECAST_MODEL_COMPARISON.md",
            validation_status=val_ov.get("patient_volume_ridge", "PASS (PRIMARY PRODUCTION FORECASTER - SYNTHETIC ONLY)"),
            lifecycle_stage=_exp_stage("patient_volume_ridge", "PRODUCTION"),
            latest_experiment_id=_exp_id("patient_volume_ridge"),
        ),
        "patient_volume_lstm": ModelManifestEntry(
            model_id="patient_volume_lstm",
            monitoring_key="patient_volume_lstm_legacy",
            model_name="LSTM Neural Network (Legacy Comparison)",
            model_version=ver_ov.get("patient_volume_lstm", "1.0.0"),
            model_type="2-Layer LSTM (Pure-NumPy HDF5 Inference)",
            artifact_path="deep_learning/er_patient_arrival_lstm.keras",
            sha256=_sha("deep_learning/er_patient_arrival_lstm.keras"),
            training_dataset_version="ER_dataset.csv (origin UNKNOWN; synthetic 8,760 hourly rows)",
            dataset_provenance_ref="docs/DATASET_PROVENANCE.md",
            feature_schema_version="lstm-v1.0",
            feature_columns=list(LSTM_FEATURE_COLUMNS),
            preprocessing_dependencies=["lstm_feature_scaler", "lstm_target_scaler", "lstm_config"],
            python_version=py_exact,
            original_training_python_version="NOT RECORDED",
            library_versions={"numpy": np.__version__, "h5py": h5py.__version__, "scikit_learn": sklearn.__version__},
            original_training_library_versions={"keras": keras_orig_ver, "scikit_learn": "1.6.1"},
            trained_at=ts_ov.get("patient_volume_lstm", keras_trained_at),
            evaluation_report="ml_model/FORECAST_MODEL_COMPARISON.md",
            validation_status=val_ov.get("patient_volume_lstm", "DEPRECATED (REPLACED BY STATISTICAL DIRECT RIDGE - UNDERPERFORMS ON 1h-24h)"),
            lifecycle_stage=_exp_stage("patient_volume_lstm", "DEPRECATED"),
            latest_experiment_id=_exp_id("patient_volume_lstm"),
        ),
    }

    checksums: Dict[str, str] = {}
    for p in sorted(artifact_root.rglob("*")):
        if p.is_file() and p.name != "ARTIFACT_MANIFEST.json":
            rel = p.relative_to(artifact_root).as_posix()
            checksums[rel] = compute_file_sha256(p)

    return CentralModelManifest(
        manifest_version="2.0.0",
        generated_at_utc=datetime.now(timezone.utc).isoformat(),
        runtime_requirements=runtime_reqs,
        verified_runtime=runtime_reqs,
        models=models,
        preprocessing_components=preprocessing_components,
        checksums_sha256=checksums,
    )
