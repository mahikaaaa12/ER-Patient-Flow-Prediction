# Model Evaluation Report — `waiting_time_regressor` (`v1.0.0`)

- **Experiment ID**: `exp-20261209T051853Z-waiting_time_regressor-v1.0.0-0ef7aba3`
- **Lifecycle Stage**: **`PRODUCTION`**
- **Model Algorithm**: XGBoost Regressor (Persisted Mean-Centered Artifact + Leak-Free Baseline Benchmark)
- **Evaluation Timestamp**: `2026-12-09T05:18:53.874561+00:00`
- **Feature Schema Version**: `supervised-v1.0`
- **Random Seed**: `42`

## 1. Dataset Provenance & Evaluation Nature
- **Training Dataset Version**: `ER_dataset.csv (origin UNKNOWN; synthetic 8,760 hourly rows)`
- **Dataset Provenance Status**: `UNKNOWN (synthetic 8,760 hourly rows)`
- **Synthetic-Data Evaluation**: `True`
- **Unknown-Provenance Evaluation**: `True`
- **Real-World Validation**: `False`
- **Clinical Validation**: `False`

## 2. Chronological Evaluation Windows
- **Dataset SHA-256**: `ab148dc24573e40b01513eb9adac50ac45ec189933404fe06bfc5f2883d34fbc`
- **Training Period**: `2024-01-01 00:00:00 -> 2024-08-06 23:00:00`
- **Validation Period**: `2024-08-07 00:00:00 -> 2024-10-18 23:00:00`
- **Calibration Period**: `N/A`
- **Final Test Period**: `2024-10-19 00:00:00 -> 2024-12-30 23:00:00`
- **Sample Counts**: `{"train": 5256, "validation": 1752, "test": 1752}`

## 3. Configuration, Hyperparameters & Dependencies
```json
{
  "training_configuration": {
    "target_mean_offset": 43.35,
    "persisted_artifact_random80_overlap_pct": 80.99,
    "leak_free_benchmark_split": "chronological 60/20/20"
  },
  "hyperparameters": {
    "max_depth": 3,
    "learning_rate": 0.05,
    "n_estimators": 200
  },
  "dependency_versions": {
    "python": "3.11.9",
    "numpy": "2.4.6",
    "pandas": "3.0.5",
    "scikit_learn": "1.6.1",
    "xgboost": "2.1.4",
    "joblib": "1.4.2"
  },
  "manifest_linkage": {
    "manifest_version": "2.0.0",
    "artifact_path": "supervised/final_xgb_regressor.pkl",
    "artifact_sha256": "edbc3ace67b849b89035d7982d4547a584dfd652e90cf1fd7e89c1a7a0e9bde9",
    "checksum_verified": true,
    "evaluation_report_ref": "ml_model/XGBOOST_WAITING_TIME_EVALUATION.md"
  }
}
```

## 4. Evaluation Metrics
```json
{
  "xgb_chronological_tuned_leak_free": {
    "mae": 4.161,
    "rmse": 5.338,
    "r2": 0.9741,
    "median_ae": 3.5,
    "bias": 0.082,
    "max_error": 34.9,
    "within_5_min_pct": 66.15,
    "within_10_min_pct": 93.78
  },
  "xgb_persisted_artifact_audited_contaminated": {
    "mae": 3.822,
    "rmse": 4.829,
    "r2": 0.9788,
    "median_ae": 3.126,
    "bias": 0.491,
    "max_error": 19.92,
    "within_5_min_pct": 70.49,
    "within_10_min_pct": 95.83
  }
}
```

## 5. Baseline & Version Comparisons (Identical Dataset & Test Window)

| Role | Model Name | Version | Evaluation Window | Key Metrics |
| :--- | :--- | :---: | :--- | :--- |
| `baseline` | Mean Predictor | `baseline` | `2024-10-19 00:00:00 -> 2024-12-30 23:00:00` | `{"mae": 24.427, "rmse": 33.443, "r2": -0.0166, "median_ae": 19.491, "bias": -4.278, "max_error": 197.51, "within_5_min_pct": 14.5, "within_10_min_pct": 27.17}` |
| `candidate` | Linear Regression (Clipped [5,240]) | `0.1.0-cand` | `2024-10-19 00:00:00 -> 2024-12-30 23:00:00` | `{"mae": 4.006, "rmse": 5.144, "r2": 0.976, "median_ae": 3.346, "bias": -0.255, "max_error": 22.01, "within_5_min_pct": 67.29, "within_10_min_pct": 94.52}` |
| `candidate` | Ridge Regression (alpha=5.0, Clipped [5,240]) | `0.1.0-cand` | `2024-10-19 00:00:00 -> 2024-12-30 23:00:00` | `{"mae": 4.01, "rmse": 5.153, "r2": 0.9759, "median_ae": 3.357, "bias": -0.247, "max_error": 23.17, "within_5_min_pct": 67.52, "within_10_min_pct": 94.46}` |

## 6. Selection Decision & Governance
- **Decision**: `REPLACE_RECOMMENDED`
- **Leakage Audit Passed**: `True`
- **Supersedes Version**: `None`
- **Approved By**: `Phase 3 ML Architecture Audit`
- **Reasoning**: Persisted v1.0.0 artifact used random_state=42 split (80.99% overlap with test rows) and hardcoded +43.35 offset. Leak-free Clipped Linear/Ridge (MAE 4.006, R2 0.9760) beats leak-free XGBoost (MAE 4.161, R2 0.9741) and is recommended after TreeSHAP/LinearExplainer sign-off.

## 7. Known Limitations
- Persisted v1.0.0 artifact trained on random_state=42 split overlapping 80.99% of chronological holdout.
- Target generated via 5-variable linear equation + N(0,5) noise clipped [5,240]; ablation proves MAE triples (4.16 -> 12.23) without concurrent queue proxies.
- Synthetic/unknown provenance only; no clinical EHR validation.
