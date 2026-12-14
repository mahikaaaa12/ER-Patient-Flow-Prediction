# Model Evaluation Report — `crowding_classifier` (`v1.0.0`)

- **Experiment ID**: `exp-20261209T051853Z-crowding_classifier-v1.0.0-23251aec`
- **Lifecycle Stage**: **`PRODUCTION`**
- **Model Algorithm**: XGBoost Classifier (Persisted Artifact + Leak-Free Chronological Baseline Comparison)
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
    "persisted_artifact_random80_overlap_pct": 80.99,
    "leak_free_benchmark_split": "chronological 60/20/20"
  },
  "hyperparameters": {
    "max_depth": 4,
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
    "artifact_path": "supervised/final_xgb_classifier.pkl",
    "artifact_sha256": "d5f4a42741b66b012f2202942dd88227520cbeb26cad4ece4f3863755b4f57fa",
    "checksum_verified": true,
    "evaluation_report_ref": "ml_model/XGBOOST_CROWDING_EVALUATION.md"
  }
}
```

## 4. Evaluation Metrics
```json
{
  "xgb_chronological_tuned_leak_free": {
    "accuracy": 0.9463,
    "balanced_accuracy": 0.9419,
    "macro_precision": 0.9393,
    "macro_recall": 0.9419,
    "macro_f1": 0.9405,
    "weighted_precision": 0.9466,
    "weighted_recall": 0.9463,
    "weighted_f1": 0.9464,
    "roc_auc_ovr_macro": 0.9966,
    "roc_auc_ovr_weighted": 0.9969,
    "pr_auc_macro": 0.988,
    "pr_auc_weighted": 0.9899,
    "log_loss": 0.1174,
    "multiclass_brier_score": 0.0722,
    "ece_10bin": 0.0053,
    "confusion_matrix": [
      [
        655,
        21,
        0,
        0
      ],
      [
        11,
        442,
        0,
        17
      ],
      [
        0,
        0,
        252,
        12
      ],
      [
        0,
        16,
        17,
        309
      ]
    ],
    "per_class": {
      "Critical": {
        "precision": 0.9835,
        "recall": 0.9689,
        "f1": 0.9762,
        "support": 676
      },
      "High": {
        "precision": 0.9228,
        "recall": 0.9404,
        "f1": 0.9315,
        "support": 470
      },
      "Low": {
        "precision": 0.9368,
        "recall": 0.9545,
        "f1": 0.9456,
        "support": 264
      },
      "Moderate": {
        "precision": 0.9142,
        "recall": 0.9035,
        "f1": 0.9088,
        "support": 342
      }
    }
  },
  "xgb_persisted_artifact_audited_contaminated": {
    "accuracy": 0.9669,
    "balanced_accuracy": 0.9634,
    "macro_precision": 0.9627,
    "macro_recall": 0.9634,
    "macro_f1": 0.963,
    "weighted_precision": 0.9669,
    "weighted_recall": 0.9669,
    "weighted_f1": 0.9669,
    "roc_auc_ovr_macro": 0.9985,
    "roc_auc_ovr_weighted": 0.9987,
    "pr_auc_macro": 0.9948,
    "pr_auc_weighted": 0.9956,
    "log_loss": 0.0824,
    "multiclass_brier_score": 0.0481,
    "ece_10bin": 0.0147,
    "confusion_matrix": [
      [
        665,
        11,
        0,
        0
      ],
      [
        8,
        453,
        0,
        9
      ],
      [
        0,
        0,
        257,
        7
      ],
      [
        0,
        12,
        11,
        319
      ]
    ],
    "per_class": {
      "Critical": {
        "precision": 0.9881,
        "recall": 0.9837,
        "f1": 0.9859,
        "support": 676
      },
      "High": {
        "precision": 0.9517,
        "recall": 0.9638,
        "f1": 0.9577,
        "support": 470
      },
      "Low": {
        "precision": 0.959,
        "recall": 0.9735,
        "f1": 0.9662,
        "support": 264
      },
      "Moderate": {
        "precision": 0.9522,
        "recall": 0.9327,
        "f1": 0.9424,
        "support": 342
      }
    }
  }
}
```

## 5. Baseline & Version Comparisons (Identical Dataset & Test Window)

| Role | Model Name | Version | Evaluation Window | Key Metrics |
| :--- | :--- | :---: | :--- | :--- |
| `baseline` | Majority Class Dummy | `baseline` | `2024-10-19 00:00:00 -> 2024-12-30 23:00:00` | `{"accuracy": 0.3858, "balanced_accuracy": 0.25, "macro_precision": 0.0965, "macro_recall": 0.25, "macro_f1": 0.1392, "weighted_precision": 0.1489, "weighted_recall": 0.3858, "weighted_f1": 0.2149, "roc_auc_ovr_macro": 0.5, "roc_auc_ovr_weighted": 0.5, "pr_auc_macro": 0.25, "pr_auc_weighted": 0.2817, "log_loss": 16.9697, "multiclass_brier_score": 1.2283, "ece_10bin": 0.6142, "confusion_matrix": [[676, 0, 0, 0], [470, 0, 0, 0], [264, 0, 0, 0], [342, 0, 0, 0]], "per_class": {"Critical": {"precision": 0.3858, "recall": 1.0, "f1": 0.5568, "support": 676}, "High": {"precision": 0.0, "recall": 0.0, "f1": 0.0, "support": 470}, "Low": {"precision": 0.0, "recall": 0.0, "f1": 0.0, "support": 264}, "Moderate": {"precision": 0.0, "recall": 0.0, "f1": 0.0, "support": 342}}}` |
| `baseline` | Rule-Based Quantile Baseline | `baseline` | `2024-10-19 00:00:00 -> 2024-12-30 23:00:00` | `{"accuracy": 0.8961, "balanced_accuracy": 0.8974, "macro_precision": 0.8886, "macro_recall": 0.8974, "macro_f1": 0.892, "weighted_precision": 0.901, "weighted_recall": 0.8961, "weighted_f1": 0.8975, "roc_auc_ovr_macro": 0.9855, "roc_auc_ovr_weighted": 0.9858, "pr_auc_macro": 0.9492, "pr_auc_weighted": 0.9528, "log_loss": 0.3159, "multiclass_brier_score": 0.1705, "ece_10bin": 0.079, "confusion_matrix": [[610, 66, 0, 0], [12, 412, 0, 46], [0, 0, 241, 23], [0, 14, 21, 307]], "per_class": {"Critical": {"precision": 0.9807, "recall": 0.9024, "f1": 0.9399, "support": 676}, "High": {"precision": 0.8374, "recall": 0.8766, "f1": 0.8565, "support": 470}, "Low": {"precision": 0.9198, "recall": 0.9129, "f1": 0.9163, "support": 264}, "Moderate": {"precision": 0.8165, "recall": 0.8977, "f1": 0.8552, "support": 342}}}` |
| `candidate` | Logistic Regression (C=5.0) | `0.1.0-cand` | `2024-10-19 00:00:00 -> 2024-12-30 23:00:00` | `{"accuracy": 0.9509, "balanced_accuracy": 0.9462, "macro_precision": 0.9449, "macro_recall": 0.9462, "macro_f1": 0.9451, "weighted_precision": 0.9521, "weighted_recall": 0.9509, "weighted_f1": 0.9512, "roc_auc_ovr_macro": 0.997, "roc_auc_ovr_weighted": 0.9974, "pr_auc_macro": 0.9889, "pr_auc_weighted": 0.991, "log_loss": 0.1125, "multiclass_brier_score": 0.0701, "ece_10bin": 0.0096, "confusion_matrix": [[660, 16, 0, 0], [11, 434, 0, 25], [0, 0, 246, 18], [0, 6, 10, 326]], "per_class": {"Critical": {"precision": 0.9836, "recall": 0.9763, "f1": 0.98, "support": 676}, "High": {"precision": 0.9518, "recall": 0.9234, "f1": 0.9374, "support": 470}, "Low": {"precision": 0.9609, "recall": 0.9318, "f1": 0.9462, "support": 264}, "Moderate": {"precision": 0.8835, "recall": 0.9532, "f1": 0.917, "support": 342}}}` |

## 6. Selection Decision & Governance
- **Decision**: `RETAIN_WITH_LIMITATIONS`
- **Leakage Audit Passed**: `True`
- **Supersedes Version**: `None`
- **Approved By**: `Phase 3 ML Architecture Audit`
- **Reasoning**: Retain v1.0.0 temporarily to preserve TreeSHAP explainability & signed manifest hashes while documenting leak-free accuracy (94.63%, ECE 0.0053) vs contaminated random80 (96.69%). Candidate Logistic Regression (95.09% acc, 0.9451 macro F1) is noted as simpler alternative for next signed release.

## 7. Known Limitations
- crowding_level is 100.0% deterministic rule over occupancy_percent (input feature, 60% weight) + waiting_time_minutes (40%).
- Proxy ablation drops Macro F1 from 0.9405 to 0.6102 when queue and arrival proxies are omitted.
- Persisted artifact trained on random_state=42 split (80.99% overlap with holdout).
