# ERFlow Model Evaluation Lifecycle & Experiment Tracking Specification

**Governance Module**: [`backend/utils/experiment_tracking.py`](file:///d:/Downloads/erflow_project/backend/utils/experiment_tracking.py)  
**Experiment Registry Directory**: [`ml_model/experiments/`](file:///d:/Downloads/erflow_project/ml_model/experiments/index.json)  
**Central Model Manifest**: [`ml_model/ARTIFACT_MANIFEST.json`](file:///d:/Downloads/erflow_project/ml_model/ARTIFACT_MANIFEST.json) & [`backend/services/model_manifest.py`](file:///d:/Downloads/erflow_project/backend/services/model_manifest.py)

---

## 1. Core Principles

1. **Immutability & Historical Preservation**: Every evaluation run receives a unique `experiment_id` (`exp-<UTC>-<model_id>-v<version>-<8hex>`) and writes both machine-readable `.json` and human-readable `.md` artifacts under `ml_model/experiments/<model_id>/<version>/`. Existing experiment files and index entries are **never** overwritten (`DuplicateExperimentError`).
2. **No Metadata Fabrication**: Legacy notebook metadata unavailable in the repository (`trained_at`, original notebook seeds/epochs, prior Python versions) must be recorded verbatim as **`UNKNOWN`** or **`NOT RECORDED`**.
3. **Explicit Evidence Scope**: Every report separates `synthetic_data_evaluation`, `unknown_provenance_evaluation`, `real_world_validation`, and `clinical_validation`. Synthetic test scores must never be presented as real-world clinical validation.
4. **No Metric-Only Auto-Deployment**: Winning on a single chronological test split does **not** automatically promote a candidate to `PRODUCTION`. Promotion requires human governance approval (`approved_by`), leakage-audit clearance (`leakage_audit_passed = True`), documented limitations, and manifest SHA-256 verification.

---

## 2. Standardized Evaluation Report Schema

Every report (`ModelEvaluationReport`) is validated with Pydantic before disk persistence and contains:

| Field Group | Required Fields |
| :--- | :--- |
| **Identity & Lifecycle** | `model_id`, `model_version`, `experiment_id`, `model_algorithm`, `lifecycle_stage` |
| **Provenance & Scope** | `training_dataset_version`, `dataset_provenance_status`, `evaluation_nature` (`synthetic_data_evaluation`, `unknown_provenance_evaluation`, `real_world_validation`, `clinical_validation`), `feature_schema_version` |
| **Evaluation Windows** | `training_period`, `validation_period`, `calibration_period`, `final_test_period`, `dataset_sha256`, `sample_counts` |
| **Reproducibility** | `training_configuration`, `hyperparameters`, `dependency_versions`, `evaluation_timestamp`, `random_seed` |
| **Evidence & Decisions** | `evaluation_metrics`, `baseline_comparisons` (`role`, `model_name`, `model_version`, `dataset_sha256`, `evaluation_window`, `metrics`), `selection_decision` (`decision`, `reasoning`, `supersedes_version`, `approved_by`, `approval_timestamp`, `leakage_audit_passed`), `known_limitations` |
| **Manifest Traceability** | `manifest_linkage` (`manifest_version`, `artifact_path`, `artifact_sha256`, `checksum_verified`, `evaluation_report_ref`) |

### Compatible Baseline Comparison Invariant
Every entry inside `baseline_comparisons` (`current_production`, `previous_version`, `candidate`, `baseline`) must share the exact `dataset_sha256` and `final_test_period` evaluation window of the report; any mismatch raises `BaselineComparisonMismatchError`.

---

## 3. Model Lifecycle Stages & Promotion Gates

```text
EXPERIMENTAL  ──(leakage_audit + known_limitations)──▶  VALIDATED
                                                             │
                                              (approved_by + rationale)
                                                             ▼
DEPRECATED  ◀──(any superseded/retired stage)──────     APPROVED
     ▲                                                       │
     │                                        (manifest + checksum verified)
     └─────────────────────────────────────────        PRODUCTION
```

| Stage | Entry Requirements & Allowed Transitions |
| :--- | :--- |
| **`EXPERIMENTAL`** | Initial candidate exploration or unverified training run. Cannot jump directly to `APPROVED` or `PRODUCTION`. |
| **`VALIDATED`** | Reproducible chronological holdout metrics recorded, `leakage_audit_passed = True`, and `known_limitations` populated. |
| **`APPROVED`** | Requires explicit `selection_decision.approved_by` sign-off and comparative baseline summary on identical dataset/window. |
| **`PRODUCTION`** | Active deployed artifact linked in `ARTIFACT_MANIFEST.json` via `latest_experiment_id`, matching SHA-256 and runtime library constraints. |
| **`DEPRECATED`** | Retired model preserved historically with superseded decision record (e.g., `patient_volume_lstm v1.0.0`, `surge_detector v0.1.0-legacy`). |

---

## 4. Current Registered Model Inventory

| `model_id` | Current Manifest Version | Lifecycle Stage | Notes |
| :--- | :---: | :---: | :--- |
| `patient_volume_ridge` | `2.0.0` | **`PRODUCTION`** | Active arrival forecaster + split-conformal intervals (synthetic benchmark only). |
| `surge_detector` | `1.0.0` | **`PRODUCTION`** | 4-state hysteresis detector (`57.14%` Test prec vs `1.82%` legacy `0.1.0-legacy`). |
| `crowding_classifier` | `1.0.0` | **`PRODUCTION`** | Retained with documented proxy & `random_state=42` caveats (`XGBOOST_CROWDING_EVALUATION.md`). |
| `waiting_time_regressor` | `1.0.0` | **`PRODUCTION`** | Active with `REPLACE_RECOMMENDED` by clipped OLS/Ridge (`XGBOOST_WAITING_TIME_EVALUATION.md`). |
| `flow_pattern_clusterer` | `1.0.0` | **`PRODUCTION`** | K-Means + PCA prototype (`Sil=0.2895`, in-sample 8,760 fit caveat documented). |
| `patient_volume_lstm` | `1.0.0` | **`DEPRECATED`** | Superseded by `patient_volume_ridge v2.0.0` due to `end_offset=0` mismatch. |

---

## 5. Automated Report Generation & Verification Commands

```powershell
# Generate baseline experiment archive across all registered & superseded models
python -m backend.utils.experiment_tracking --sync-existing

# Evaluation scripts automatically append new immutable experiment reports upon CLI completion:
python -m backend.utils.supervised_evaluation
python -m backend.utils.surge_evaluation
python -m backend.utils.forecast_model_comparison --no-save-model

# Sync manifest lifecycle & experiment references, verify checksums, and run regression tests
python scripts/generate_model_manifest.py
python scripts/validate_manifest.py
pytest backend/tests/test_experiment_tracking.py backend/tests/test_model_manifest_and_traceability.py -v
```
