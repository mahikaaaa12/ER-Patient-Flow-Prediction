# ERFlow Model Artifact Manifest & Lifecycle Guide

## Centralized Manifest Architecture

ERFlow enforces cryptographic integrity and feature-schema traceability across all production inference models through the central manifest stored at `backend/artifacts/ARTIFACT_MANIFEST.json` (mirrored in `ml_model/ARTIFACT_MANIFEST.json`) and validated by `backend/services/model_manifest.py` and `backend/services/artifact_loader.py`.

### Inventoried Production Models & Preprocessing Components

| Model ID | Monitoring Key | Preprocessing Dependencies | Feature Schema | Validation Status |
| --- | --- | --- | --- | --- |
| `waiting_time_regressor` | `waiting_time_model` | `supervised_preprocessor` | `supervised-v1.0` (16 cols) | `PASS (PROTOTYPE READY - SYNTHETIC ONLY)` |
| `crowding_classifier` | `crowding_model` | `supervised_preprocessor`, `crowding_label_encoder` | `supervised-v1.0` (16 cols) | `PASS (PROTOTYPE READY - SYNTHETIC ONLY)` |
| `flow_pattern_clusterer` | `flow_pattern_model` | `unsupervised_scaler`, `unsupervised_pca`, `unsupervised_cluster_profiles` | `unsupervised-v1.0` (6 cols) | `PASS (PROTOTYPE READY - SYNTHETIC ONLY)` |
| `surge_detector` | `high_demand_model` | `unsupervised_kmeans_model`, `unsupervised_scaler`, `unsupervised_cluster_profiles` | `unsupervised-v1.0` (6 cols) | `WARNING (HIGH FALSE POSITIVE RATE - SYNTHETIC ONLY)` |
| `patient_volume_lstm` | `patient_volume_model` | `lstm_feature_scaler`, `lstm_target_scaler`, `lstm_config` | `lstm-v1.0` (17 cols x 168 steps) | `DEGRADED (UNDERPERFORMS SEASONAL BASELINE ON 1h-24h)` |

Training timestamps use verbatim recorded values (`2026-08-28@16:21:38` for the Keras LSTM checkpoint) or `"NOT RECORDED"` where original training scripts did not emit a timestamp.

## Startup Verification Sequence (`artifact_loader.load_all()`)

1. **Manifest Parse & Schema Validation**: Validates `ARTIFACT_MANIFEST.json` against `CentralModelManifest`.
2. **Runtime Compatibility Check**: Compares active `python`, `numpy`, `pandas`, `scikit_learn`, `xgboost`, `joblib`, and `h5py` versions against `runtime_requirements`.
3. **Pre-Load SHA-256 Verification**: Computes SHA-256 digests of every model and preprocessing file **before** loading (`joblib.load`, `h5py.File`, `json.load`). Any missing file or checksum mismatch raises `ArtifactIntegrityError` and halts startup cleanly without falling back to unverified or backup models.
4. **Post-Load Feature & Shape Verification**: Validates `feature_names_in_` on preprocessors/scalers, XGBoost transformed feature widths, label encoder classes, K-Means cluster count/dimensions, PCA dimensions, and LSTM HDF5 weight tensor dimensions against `SUPERVISED_FEATURE_COLUMNS`, `UNSUPERVISED_FEATURE_COLUMNS`, and `LSTM_FEATURE_COLUMNS` (`ArtifactCompatibilityError` on mismatch).

## Authorized Metadata Endpoints & Access Control

- `GET /api/models/metadata` and `GET /api/models/{model_identifier}/metadata` require `monitoring:view` or `monitoring:admin_view`.
- Non-admin monitoring roles (`ANALYST`, `HOSPITAL_ADMINISTRATOR`) receive version, feature schema, dataset provenance, training timestamps, checksum prefix, and validation status **without** internal artifact paths (`artifact_key` or raw OS filesystem paths).
- Only `ADMINISTRATOR` (`monitoring:admin_view`) receives logical manifest `artifact_key`, full SHA-256 digests, and `runtime_requirements`; raw absolute server filesystem paths are never exposed.
- Every prediction response includes `model_name`, `model_version`, `generated_at`, and `validation_status`, which the frontend surfaces via `ModelBadge` and `ModelMonitoring`.

## Registering, Validating & Deploying a New Model Version

1. Export updated model weights and matching preprocessing artifacts into `backend/artifacts/` (and mirror cleanly into `ml_model/`) using the pinned versions in `requirements-train.txt` / `backend/requirements.txt`.
2. Regenerate the central manifest with exact version, timestamp, and validation status updates:
   ```bash
   python scripts/generate_model_manifest.py \
     --set-version waiting_time_regressor=1.1.0 \
     --set-trained-at waiting_time_regressor=2026-12-08T12:00:00Z \
     --set-status waiting_time_regressor="PASS (VERIFIED)"
   ```
3. Validate the manifest, checksums, and runtime environment:
   ```bash
   python scripts/validate_manifest.py
   python scripts/verify_environment.py --scope all
   ```
4. Execute full regression and evaluation suites (`pytest backend/tests`, `pytest chatbot/tests`, `python -m backend.utils.lstm_evaluation`, and `npm run build`) before deploying containers.
