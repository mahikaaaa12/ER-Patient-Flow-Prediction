# Model Evaluation Report — `patient_volume_ridge` (`v2.0.0`)

- **Experiment ID**: `exp-20261209T051853Z-patient_volume_ridge-v2.0.0-b376aac5`
- **Lifecycle Stage**: **`PRODUCTION`**
- **Model Algorithm**: Statistical Direct Multi-Horizon Ridge Forecaster + Split-Conformal Intervals
- **Evaluation Timestamp**: `2026-12-09T05:18:53.874561+00:00`
- **Feature Schema Version**: `ridge-forecast-v2.0`
- **Random Seed**: `42`

## 1. Dataset Provenance & Evaluation Nature
- **Training Dataset Version**: `ER_dataset.csv (origin UNKNOWN; synthetic 8,760 hourly rows; pre-test split)`
- **Dataset Provenance Status**: `UNKNOWN (synthetic 8,760 hourly rows; pre-test chronological fit)`
- **Synthetic-Data Evaluation**: `True`
- **Unknown-Provenance Evaluation**: `True`
- **Real-World Validation**: `False`
- **Clinical Validation**: `False`

## 2. Chronological Evaluation Windows
- **Dataset SHA-256**: `ab148dc24573e40b01513eb9adac50ac45ec189933404fe06bfc5f2883d34fbc`
- **Training Period**: `train_rows=5041 (pre-test chronological fit)`
- **Validation Period**: `validation_rows=1236 (pre-calibration chronological split)`
- **Calibration Period**: `2024-10-04 12:00:00 -> 2024-11-07 11:00:00 (N=816)`
- **Final Test Period**: `2024-11-08 12:00:00 -> 2024-12-29 23:00:00`
- **Sample Counts**: `{"calibration": 816, "test": 1236}`

## 3. Configuration, Hyperparameters & Dependencies
```json
{
  "training_configuration": {
    "purge_gap_hours": 24,
    "causal_alignment": "end_offset=0",
    "interval_method": "normalized_split_conformal"
  },
  "hyperparameters": {
    "feature_count": 25,
    "alphas": {
      "1h": 50.0,
      "3h": 10.0,
      "6h": 1.0,
      "24h": 1000.0
    }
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
    "artifact_path": "deep_learning/statistical_direct_ridge.joblib",
    "artifact_sha256": "d0209863621b762f7b781c3cc04841bef63833e0bc579a82ad77f22e3056f32a",
    "checksum_verified": true,
    "evaluation_report_ref": "ml_model/FORECAST_MODEL_COMPARISON.md"
  }
}
```

## 4. Evaluation Metrics
```json
{
  "point_forecast": {
    "1h": {
      "mae": 3.49,
      "rmse": 4.96,
      "mape_pct": 21.14,
      "smape_pct": 19.71,
      "bias": -0.45,
      "sample_count": 1236
    },
    "3h": {
      "mae": 6.59,
      "rmse": 10.88,
      "mape_pct": 11.97,
      "smape_pct": 11.96,
      "bias": -1.48,
      "sample_count": 1236
    },
    "6h": {
      "mae": 9.85,
      "rmse": 16.91,
      "mape_pct": 8.52,
      "smape_pct": 8.65,
      "bias": -2.83,
      "sample_count": 1236
    },
    "24h": {
      "mae": 29.53,
      "rmse": 45.83,
      "mape_pct": 5.81,
      "smape_pct": 6.04,
      "bias": -13.31,
      "sample_count": 1236
    }
  },
  "uncertainty_90pct_1h": {
    "sample_count": 1236,
    "nominal_coverage": 0.9,
    "empirical_coverage": 0.9515,
    "coverage_gap": 0.0515,
    "average_interval_width": 15.66,
    "relative_width_to_mean": 0.7875,
    "interval_score": 20.11,
    "negative_raw_lower_pct": 0.0
  }
}
```

## 5. Baseline & Version Comparisons (Identical Dataset & Test Window)

| Role | Model Name | Version | Evaluation Window | Key Metrics |
| :--- | :--- | :---: | :--- | :--- |
| `previous_version` | 2-Layer LSTM (Prod Runtime) | `1.0.0` | `2024-11-08 12:00:00 -> 2024-12-29 23:00:00` | `{"1h": {"mae": 4.41, "rmse": 6.91, "mape_pct": 25.29, "smape_pct": 23.96, "bias": -1.09, "sample_count": 1236}, "3h": {"mae": 9.52, "rmse": 14.82, "mape_pct": 16.18, "smape_pct": 16.89, "bias": -3.53, "sample_count": 1236}, "6h": {"mae": 15.27, "rmse": 22.87, "mape_pct": 12.86, "smape_pct": 13.48, "bias": -6.53, "sample_count": 1236}, "24h": {"mae": 34.65, "rmse": 50.45, "mape_pct": 6.67, "smape_pct": 7.06, "bias": -29.26, "sample_count": 1236}}` |
| `baseline` | Seasonal Naive (168h) | `1.0.0` | `2024-11-08 12:00:00 -> 2024-12-29 23:00:00` | `{"1h": {"mae": 4.34, "rmse": 6.56, "mape_pct": 25.06, "smape_pct": 24.63, "bias": -0.66, "sample_count": 1236}, "3h": {"mae": 8.34, "rmse": 14.56, "mape_pct": 14.61, "smape_pct": 14.88, "bias": -1.98, "sample_count": 1236}, "6h": {"mae": 13.19, "rmse": 23.11, "mape_pct": 11.07, "smape_pct": 11.45, "bias": -3.96, "sample_count": 1236}, "24h": {"mae": 36.25, "rmse": 59.12, "mape_pct": 7.01, "smape_pct": 7.4, "bias": -15.42, "sample_count": 1236}}` |

## 6. Selection Decision & Governance
- **Decision**: `PROMOTE_CANDIDATE`
- **Leakage Audit Passed**: `True`
- **Supersedes Version**: `patient_volume_lstm:1.0.0`
- **Approved By**: `Phase 3 ML Architecture Audit`
- **Reasoning**: Direct Ridge v2.0.0 beat production LSTM on all 4 horizons (1h/3h/6h/24h MAE 3.49/6.59/9.85/29.53 vs 4.41/9.52/15.27/34.65) and High-Arrival periods (6.28 vs 9.94) with calibrated split-conformal intervals.

## 7. Known Limitations
- Evaluated only on synthetic/unknown-provenance data; no clinical EHR validation.
- 7d and 30d extrapolated rollouts lack empirical holdout verification.
