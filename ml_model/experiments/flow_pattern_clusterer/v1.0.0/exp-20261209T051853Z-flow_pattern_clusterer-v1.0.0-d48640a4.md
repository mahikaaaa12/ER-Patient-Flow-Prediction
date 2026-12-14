# Model Evaluation Report — `flow_pattern_clusterer` (`v1.0.0`)

- **Experiment ID**: `exp-20261209T051853Z-flow_pattern_clusterer-v1.0.0-d48640a4`
- **Lifecycle Stage**: **`PRODUCTION`**
- **Model Algorithm**: K-Means (K=3) + PCA (2D) + StandardScaler
- **Evaluation Timestamp**: `2026-12-09T05:18:53.874561+00:00`
- **Feature Schema Version**: `unsupervised-v1.0`
- **Random Seed**: `NOT RECORDED`

## 1. Dataset Provenance & Evaluation Nature
- **Training Dataset Version**: `ER_dataset.csv (origin UNKNOWN; synthetic 8,760 hourly rows)`
- **Dataset Provenance Status**: `UNKNOWN (synthetic 8,760 hourly rows; in-sample fit)`
- **Synthetic-Data Evaluation**: `True`
- **Unknown-Provenance Evaluation**: `True`
- **Real-World Validation**: `False`
- **Clinical Validation**: `False`

## 2. Chronological Evaluation Windows
- **Dataset SHA-256**: `ab148dc24573e40b01513eb9adac50ac45ec189933404fe06bfc5f2883d34fbc`
- **Training Period**: `2024-01-01 00:00:00 -> 2024-12-30 23:00:00 (All 8,760 rows - in-sample)`
- **Validation Period**: `NOT RECORDED`
- **Calibration Period**: `N/A`
- **Final Test Period**: `2024-10-19 00:00:00 -> 2024-12-30 23:00:00`
- **Sample Counts**: `{"in_sample_fit": 8760, "test_slice": 1752}`

## 3. Configuration, Hyperparameters & Dependencies
```json
{
  "training_configuration": {
    "in_sample_full_dataset_fit": true,
    "unused_csv_label": "flow_pattern_type"
  },
  "hyperparameters": {
    "n_clusters": 3,
    "pca_components": 2,
    "notes": "Exact random_state NOT RECORDED"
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
    "artifact_path": "unsupervised/kmeans_model.joblib",
    "artifact_sha256": "18b2b94a170d956314bc6995a71206efcceae2417b2719fce0a9fab4b07fcaa1",
    "checksum_verified": true,
    "evaluation_report_ref": "ml_model/ML_VALIDATION_REPORT.md"
  }
}
```

## 4. Evaluation Metrics
```json
{
  "silhouette_score": 0.2895,
  "davies_bouldin_index": 1.1489
}
```

## 5. Baseline & Version Comparisons (Identical Dataset & Test Window)

| Role | Model Name | Version | Evaluation Window | Key Metrics |
| :--- | :--- | :---: | :--- | :--- |
| `current_production` | K-Means (K=3) Test Slice (In-Sample Fitted) | `1.0.0` | `2024-10-19 00:00:00 -> 2024-12-30 23:00:00` | `{"silhouette_score": 0.2895, "davies_bouldin_index": 1.1489}` |

## 6. Selection Decision & Governance
- **Decision**: `RETAIN_WITH_LIMITATIONS`
- **Leakage Audit Passed**: `True`
- **Supersedes Version**: `None`
- **Approved By**: `Phase 3 ML Architecture Audit`
- **Reasoning**: Retained as operational demand-regime descriptor (geometric distance / inverse similarity index, non-probabilistic) with in-sample fit and synthetic caveats clearly documented.

## 7. Known Limitations
- Fitted across 100% of all 8,760 rows (in-sample Silhouette 0.2895, not out-of-sample generalization).
- When waiting_time_minutes is omitted at inference, consumes waiting_time_model prediction (cascaded dependency).
