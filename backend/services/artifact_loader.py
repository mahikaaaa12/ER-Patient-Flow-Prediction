import os
import json
import logging
import pathlib
import threading
import zipfile
import tempfile
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple
import joblib
import h5py
import pandas as pd
import numpy as np

from .model_manifest import (
    MONITORING_KEY_TO_MODEL_ID,
    ArtifactCompatibilityError,
    ArtifactIntegrityError,
    CentralModelManifest,
    load_and_validate_manifest,
    sanitize_model_metadata_entry,
    verify_loaded_model_compatibility,
)

logger = logging.getLogger("erflow.artifact_loader")


class LSTMWeights:
    """Container for the extracted weights of er_patient_arrival_lstm.keras."""

    def __init__(self, k1, rk1, b1, k2, rk2, b2, kd1, bd1, kd2, bd2):
        self.k_lstm1 = k1
        self.rk_lstm1 = rk1
        self.b_lstm1 = b1

        self.k_lstm2 = k2
        self.rk_lstm2 = rk2
        self.b_lstm2 = b2

        self.k_d1 = kd1
        self.b_d1 = bd1

        self.k_d2 = kd2
        self.b_d2 = bd2

    @staticmethod
    def _sigmoid(x):
        return 1.0 / (1.0 + np.exp(-np.clip(x, -30.0, 30.0)))

    def _lstm_layer(self, X, kernel, recurrent_kernel, bias, return_sequences=False):
        batch_size, timesteps, _ = X.shape
        units = recurrent_kernel.shape[0]

        h = np.zeros((batch_size, units), dtype=np.float32)
        c = np.zeros((batch_size, units), dtype=np.float32)

        outputs = []
        for t in range(timesteps):
            xt = X[:, t, :]
            z = np.dot(xt, kernel) + np.dot(h, recurrent_kernel) + bias
            i = self._sigmoid(z[:, 0:units])
            f = self._sigmoid(z[:, units:2 * units])
            cand = np.tanh(z[:, 2 * units:3 * units])
            o = self._sigmoid(z[:, 3 * units:4 * units])

            c = f * c + i * cand
            h = o * np.tanh(c)
            if return_sequences:
                outputs.append(h)

        if return_sequences:
            return np.stack(outputs, axis=1)
        return h

    def predict(self, X: np.ndarray, verbose: int = 0) -> np.ndarray:
        """Run exact forward pass through 2 LSTM layers and 2 Dense layers."""
        out_lstm1 = self._lstm_layer(X, self.k_lstm1, self.rk_lstm1, self.b_lstm1, return_sequences=True)
        out_lstm2 = self._lstm_layer(out_lstm1, self.k_lstm2, self.rk_lstm2, self.b_lstm2, return_sequences=False)
        out_d1 = np.maximum(0, np.dot(out_lstm2, self.k_d1) + self.b_d1)  # Dense ReLU
        out_d2 = np.dot(out_d1, self.k_d2) + self.b_d2                   # Dense Linear
        return out_d2


class ArtifactLoader:
    """Singleton responsible for locating and loading ML model artifacts and datasets."""

    def __init__(self):
        self.base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.artifacts_dir = os.path.join(self.base_dir, "artifacts")

        # Supervised
        self.xgb_classifier = None
        self.xgb_regressor = None
        self.supervised_preprocessor = None
        self.label_encoder = None

        # Unsupervised
        self.kmeans_model = None
        self.unsupervised_scaler = None
        self.pca_model = None
        self.cluster_profiles = {}
        # Offline experimentation metadata only; production surge detection executes K-Means + statistical/occupancy rules
        self.dbscan_params = {}

        # Arrival Forecasting (Primary Statistical Direct Ridge + Legacy LSTM Comparison Artifacts)
        self.ridge_forecaster = None
        self.lstm_model = None
        self.lstm_feature_scaler = None
        self.lstm_target_scaler = None
        self.lstm_config = {}

        # Reference Dataset Buffer & Verified Manifest
        self.dataset_df = None
        self.manifest: Optional[CentralModelManifest] = None
        self.manifest_verified: bool = False
        self.is_loaded = False
        self.last_loaded_at: Optional[str] = None
        self.last_load_error: Optional[str] = None
        self._load_lock = threading.Lock()

    def reset_for_testing(self) -> None:
        """Reset loaded artifacts and manifest state cleanly (testing only)."""
        with self._load_lock:
            self._clear_partial_state_unlocked()
            self.last_load_error = None

    def is_model_artifact_loaded(self, monitoring_key: str) -> bool:
        """Return whether required runtime artifacts for a production monitoring key are loaded."""
        if not self.is_loaded:
            return False
        if monitoring_key == "waiting_time_model":
            return self.xgb_regressor is not None and self.supervised_preprocessor is not None
        if monitoring_key == "crowding_model":
            return (
                self.xgb_classifier is not None
                and self.supervised_preprocessor is not None
                and self.label_encoder is not None
            )
        if monitoring_key == "flow_pattern_model":
            return self.kmeans_model is not None and self.unsupervised_scaler is not None
        if monitoring_key == "high_demand_model":
            return self.kmeans_model is not None and self.unsupervised_scaler is not None
        if monitoring_key == "patient_volume_model":
            return self.ridge_forecaster is not None
        return False

    def get_runtime_model_info(self, monitoring_key: str) -> Tuple[str, str, Optional[str]]:
        """Return (model_name, model_version, validation_status) from verified manifest or safe defaults."""
        defaults = {
            "waiting_time_model": ("XGBoost Regressor", "1.0.0", None),
            "crowding_model": ("XGBoost Classifier", "1.0.0", None),
            "flow_pattern_model": ("K-Means Clustering", "1.0.0", None),
            "high_demand_model": ("Hybrid K-Means and Statistical Surge Detector", "1.0.0", None),
            "patient_volume_model": ("Statistical Direct Ridge Forecaster", "2.0.0", None),
        }
        if self.manifest is not None:
            model_id = MONITORING_KEY_TO_MODEL_ID.get(monitoring_key, monitoring_key)
            entry = self.manifest.models.get(model_id)
            if entry is not None:
                return entry.model_name, entry.model_version, entry.validation_status
        return defaults.get(monitoring_key, (monitoring_key, "1.0.0", None))

    def get_model_metadata(self, model_identifier: str, *, include_internal: bool = False) -> Optional[Dict[str, Any]]:
        """Return sanitized manifest metadata for a model_id or monitoring_key."""
        if not self.is_loaded:
            self.load_all()
        if self.manifest is None:
            return None
        resolved_id = MONITORING_KEY_TO_MODEL_ID.get(model_identifier, model_identifier)
        entry = self.manifest.models.get(resolved_id)
        if entry is None:
            return None
        health_map = self._safe_monitoring_health_map()
        return sanitize_model_metadata_entry(
            entry,
            self.manifest,
            include_internal=include_internal,
            artifact_root=pathlib.Path(self.artifacts_dir),
            last_loaded_at=self.last_loaded_at,
            manifest_verified=self.manifest_verified,
            health_status=health_map.get(entry.monitoring_key),
        )

    def get_all_models_metadata(self, *, include_internal: bool = False) -> Dict[str, Any]:
        """Return sanitized central manifest metadata for authorized consumers."""
        if not self.is_loaded:
            self.load_all()
        if self.manifest is None:
            return {
                "manifest_verified": False,
                "last_loaded_at": self.last_loaded_at,
                "models": {},
            }
        art_root = pathlib.Path(self.artifacts_dir)
        health_map = self._safe_monitoring_health_map()
        payload: Dict[str, Any] = {
            "manifest_version": self.manifest.manifest_version,
            "manifest_verified": self.manifest_verified,
            "generated_at_utc": self.manifest.generated_at_utc,
            "last_loaded_at": self.last_loaded_at,
            "models": {
                model_id: sanitize_model_metadata_entry(
                    entry,
                    self.manifest,
                    include_internal=include_internal,
                    artifact_root=art_root,
                    last_loaded_at=self.last_loaded_at,
                    manifest_verified=self.manifest_verified,
                    health_status=health_map.get(entry.monitoring_key),
                )
                for model_id, entry in self.manifest.models.items()
            },
        }
        if include_internal:
            payload["runtime_requirements"] = dict(self.manifest.runtime_requirements)
        return payload

    def _safe_monitoring_health_map(self) -> Dict[str, str]:
        try:
            from .monitoring_service import monitoring_service

            return {
                k: v.get("health_status", "UNKNOWN")
                for k, v in monitoring_service.get_monitoring_report().items()
            }
        except Exception:
            return {}

    def load_all(self):
        """Load and verify all model artifacts into memory (thread-safe single initialization)."""
        if self.is_loaded:
            return

        with self._load_lock:
            if self.is_loaded:
                return
            self._load_all_unlocked()

    def _clear_partial_state_unlocked(self) -> None:
        self.xgb_classifier = None
        self.xgb_regressor = None
        self.supervised_preprocessor = None
        self.label_encoder = None
        self.kmeans_model = None
        self.unsupervised_scaler = None
        self.pca_model = None
        self.cluster_profiles = {}
        self.dbscan_params = {}
        self.ridge_forecaster = None
        self.lstm_model = None
        self.lstm_feature_scaler = None
        self.lstm_target_scaler = None
        self.lstm_config = {}
        self.dataset_df = None
        self.manifest = None
        self.manifest_verified = False
        self.is_loaded = False
        self.last_loaded_at = None

    def _load_all_unlocked(self):
        """Internal un-locked loader verifying manifest, checksums, and compatibility strictly."""
        art_root = pathlib.Path(self.artifacts_dir)
        logger.info("Verifying model artifact manifest and SHA-256 checksums...")

        # 0. Strict Pre-Load Manifest, Runtime, and SHA-256 Integrity Check
        try:
            manifest = load_and_validate_manifest(art_root, check_checksums=True, check_runtime=True)
        except Exception as e:
            self._clear_partial_state_unlocked()
            self.last_load_error = f"manifest_validation_failed:{type(e).__name__}"
            logger.error("Model manifest/integrity verification failed: %s", e)
            raise

        # 1. Supervised Learning Artifacts (exact paths from verified manifest)
        try:
            reg_path = art_root / manifest.models["waiting_time_regressor"].artifact_path
            clf_path = art_root / manifest.models["crowding_classifier"].artifact_path
            prep_path = art_root / manifest.preprocessing_components["supervised_preprocessor"].artifact_path
            enc_path = art_root / manifest.preprocessing_components["crowding_label_encoder"].artifact_path

            self.xgb_classifier = joblib.load(clf_path)
            self.xgb_regressor = joblib.load(reg_path)
            self.supervised_preprocessor = joblib.load(prep_path)
            self.label_encoder = joblib.load(enc_path)
            logger.info("Supervised learning artifacts loaded successfully.")
        except Exception as e:
            self._clear_partial_state_unlocked()
            logger.error(f"Failed to load supervised artifacts: {e}", exc_info=True)
            raise

        # 2. Unsupervised Learning Artifacts
        try:
            km_path = art_root / manifest.models["flow_pattern_clusterer"].artifact_path
            scaler_path = art_root / manifest.preprocessing_components["unsupervised_scaler"].artifact_path
            pca_path = art_root / manifest.preprocessing_components["unsupervised_pca"].artifact_path
            prof_path = art_root / manifest.preprocessing_components["unsupervised_cluster_profiles"].artifact_path

            self.kmeans_model = joblib.load(km_path)
            self.unsupervised_scaler = joblib.load(scaler_path)
            self.pca_model = joblib.load(pca_path)

            with open(prof_path, "r", encoding="utf-8") as fp:
                self.cluster_profiles = json.load(fp)

            dbscan_meta_path = art_root / "unsupervised" / "dbscan_params.json"
            if dbscan_meta_path.exists():
                with open(dbscan_meta_path, "r", encoding="utf-8") as fp:
                    self.dbscan_params = json.load(fp)
            logger.info("Unsupervised learning artifacts loaded successfully.")
        except Exception as e:
            self._clear_partial_state_unlocked()
            logger.error(f"Failed to load unsupervised artifacts: {e}", exc_info=True)
            raise

        # 3. Arrival Forecasting Artifacts (Statistical Direct Ridge + Legacy LSTM Comparison)
        try:
            ridge_path = art_root / manifest.models["patient_volume_ridge"].artifact_path
            self.ridge_forecaster = joblib.load(ridge_path)

            keras_path = art_root / manifest.models["patient_volume_lstm"].artifact_path
            fs_path = art_root / manifest.preprocessing_components["lstm_feature_scaler"].artifact_path
            ts_path = art_root / manifest.preprocessing_components["lstm_target_scaler"].artifact_path
            cfg_path = art_root / manifest.preprocessing_components["lstm_config"].artifact_path

            self.lstm_feature_scaler = joblib.load(fs_path)
            self.lstm_target_scaler = joblib.load(ts_path)

            with open(cfg_path, "r", encoding="utf-8") as fp:
                self.lstm_config = json.load(fp)

            # Extract weights directly from verified .keras archive for pure-NumPy execution
            with tempfile.TemporaryDirectory() as tmp:
                with zipfile.ZipFile(keras_path, "r") as z:
                    z.extractall(tmp)
                h5_path = os.path.join(tmp, "model.weights.h5")
                with h5py.File(h5_path, "r") as h5:
                    self.lstm_model = LSTMWeights(
                        k1=h5["layers/lstm/cell/vars/0"][:],
                        rk1=h5["layers/lstm/cell/vars/1"][:],
                        b1=h5["layers/lstm/cell/vars/2"][:],
                        k2=h5["layers/lstm_1/cell/vars/0"][:],
                        rk2=h5["layers/lstm_1/cell/vars/1"][:],
                        b2=h5["layers/lstm_1/cell/vars/2"][:],
                        kd1=h5["layers/dense/vars/0"][:],
                        bd1=h5["layers/dense/vars/1"][:],
                        kd2=h5["layers/dense_1/vars/0"][:],
                        bd2=h5["layers/dense_1/vars/1"][:],
                    )

            logger.info("Deep learning LSTM model and scalers loaded successfully.")
        except Exception as e:
            self._clear_partial_state_unlocked()
            logger.error(f"Failed to load deep learning artifacts: {e}", exc_info=True)
            raise

        # 4. Strict Post-Load Compatibility Verification (models <-> preprocessors <-> feature schemas)
        try:
            verify_loaded_model_compatibility(
                manifest,
                xgb_classifier=self.xgb_classifier,
                xgb_regressor=self.xgb_regressor,
                supervised_preprocessor=self.supervised_preprocessor,
                label_encoder=self.label_encoder,
                kmeans_model=self.kmeans_model,
                unsupervised_scaler=self.unsupervised_scaler,
                pca_model=self.pca_model,
                lstm_model=self.lstm_model,
                lstm_feature_scaler=self.lstm_feature_scaler,
                lstm_target_scaler=self.lstm_target_scaler,
                lstm_config=self.lstm_config,
                ridge_forecaster=self.ridge_forecaster,
            )
        except Exception as e:
            self._clear_partial_state_unlocked()
            self.last_load_error = f"compatibility_verification_failed:{type(e).__name__}"
            logger.error("Loaded model compatibility verification failed: %s", e)
            raise

        # 5. Reference Historical Dataset
        data_path = os.path.join(self.artifacts_dir, "data", "ER_dataset.csv")
        if os.path.exists(data_path):
            try:
                self.dataset_df = pd.read_csv(data_path)
                logger.info(f"Loaded reference dataset with {len(self.dataset_df)} records.")
            except Exception as e:
                logger.warning(f"Could not load reference dataset: {e}")

        self.manifest = manifest
        self.manifest_verified = True
        self.is_loaded = True
        self.last_loaded_at = datetime.now(timezone.utc).isoformat()
        self.last_load_error = None


# Global Singleton Instance
artifact_loader = ArtifactLoader()
