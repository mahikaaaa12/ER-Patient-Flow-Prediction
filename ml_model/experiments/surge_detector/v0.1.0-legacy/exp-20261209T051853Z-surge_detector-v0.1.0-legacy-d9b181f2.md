# Model Evaluation Report — `surge_detector` (`v0.1.0-legacy`)

- **Experiment ID**: `exp-20261209T051853Z-surge_detector-v0.1.0-legacy-d9b181f2`
- **Lifecycle Stage**: **`DEPRECATED`**
- **Model Algorithm**: Legacy OR Hybrid Detector (Cluster >1.4 | Flat 1.3x | Occ >88%)
- **Evaluation Timestamp**: `2026-12-09T05:18:53.874561+00:00`
- **Feature Schema Version**: `unsupervised-v1.0`
- **Random Seed**: `N/A`

## 1. Dataset Provenance & Evaluation Nature
- **Training Dataset Version**: `ER_dataset.csv (origin UNKNOWN; synthetic 8,760 hourly rows)`
- **Dataset Provenance Status**: `UNKNOWN (synthetic 8,760 hourly rows; is_surge target)`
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
- **Sample Counts**: `{"test": 1752, "test_positives": 20}`

## 3. Configuration, Hyperparameters & Dependencies
```json
{
  "training_configuration": {
    "rule": "cluster_dist > 1.4 OR arrival > 1.3 * flat_max OR occupancy > 88.0"
  },
  "hyperparameters": {
    "cluster_dist_threshold": 1.4,
    "arrival_multiplier": 1.3,
    "occupancy_threshold": 88.0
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
    "artifact_path": null,
    "artifact_sha256": null,
    "checksum_verified": true,
    "evaluation_report_ref": "ml_model/SURGE_DETECTION_EVALUATION.md"
  }
}
```

## 4. Evaluation Metrics
```json
{
  "total_samples": 1752,
  "actual_positives": 20,
  "tp": 20,
  "fp": 1080,
  "fn": 0,
  "tn": 652,
  "confusion_matrix": [
    [
      652,
      1080
    ],
    [
      0,
      20
    ]
  ],
  "precision": 0.0182,
  "recall": 1.0,
  "f1": 0.0357,
  "specificity": 0.3764,
  "fpr": 0.6236,
  "fnr": 0.0,
  "balanced_accuracy": 0.6882,
  "pr_auc": 0.8294,
  "roc_auc": 0.9852,
  "episodes_total": 5,
  "episodes_detected": 5,
  "episode_recall": 1.0,
  "mean_detection_delay_hours": 0.0,
  "max_detection_delay_hours": 0,
  "state_transitions": 720,
  "alert_state_counts": {}
}
```

## 5. Baseline & Version Comparisons (Identical Dataset & Test Window)

| Role | Model Name | Version | Evaluation Window | Key Metrics |
| :--- | :--- | :---: | :--- | :--- |
| `candidate` | Calibrated 4-State Hysteresis Surge Detector | `1.0.0` | `2024-10-19 00:00:00 -> 2024-12-30 23:00:00` | `{"total_samples": 1752, "actual_positives": 20, "tp": 20, "fp": 15, "fn": 0, "tn": 1717, "confusion_matrix": [[1717, 15], [0, 20]], "precision": 0.5714, "recall": 1.0, "f1": 0.7273, "specificity": 0.9913, "fpr": 0.0087, "fnr": 0.0, "balanced_accuracy": 0.9957, "pr_auc": 0.9951, "roc_auc": 0.9999, "episodes_total": 5, "episodes_detected": 5, "episode_recall": 1.0, "mean_detection_delay_hours": 0.0, "max_detection_delay_hours": 0, "state_transitions": 281, "alert_state_counts": {"NORMAL": 947, "ELEVATED_RISK": 685, "SURGE_DETECTED": 35, "RECOVERY": 85}}` |

## 6. Selection Decision & Governance
- **Decision**: `DEPRECATED`
- **Leakage Audit Passed**: `True`
- **Supersedes Version**: `None`
- **Approved By**: `Phase 3 ML Architecture Audit`
- **Reasoning**: Legacy OR detector achieved only 1.82% precision (1,080 FP / 1,100 alerts on Test) because dist=1.4 fell below Train median (1.471) and occupancy>88% fired on normal evening shifts.

## 7. Known Limitations
- Extreme false-positive fatigue (62.36% FPR).
- Evaluated on synthetic is_surge target.
