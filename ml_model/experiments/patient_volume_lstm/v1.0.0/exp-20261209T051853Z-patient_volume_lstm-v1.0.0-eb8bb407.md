# Model Evaluation Report — `patient_volume_lstm` (`v1.0.0`)

- **Experiment ID**: `exp-20261209T051853Z-patient_volume_lstm-v1.0.0-eb8bb407`
- **Lifecycle Stage**: **`DEPRECATED`**
- **Model Algorithm**: 2-Layer LSTM Neural Network (Deprecated Production Candidate)
- **Evaluation Timestamp**: `2026-12-09T05:18:53.874561+00:00`
- **Feature Schema Version**: `lstm-v1.0`
- **Random Seed**: `NOT RECORDED`

## 1. Dataset Provenance & Evaluation Nature
- **Training Dataset Version**: `ER_dataset.csv (origin UNKNOWN; synthetic 8,760 hourly rows)`
- **Dataset Provenance Status**: `UNKNOWN (synthetic 8,760 hourly rows; original notebook absent)`
- **Synthetic-Data Evaluation**: `True`
- **Unknown-Provenance Evaluation**: `True`
- **Real-World Validation**: `False`
- **Clinical Validation**: `False`

## 2. Chronological Evaluation Windows
- **Dataset SHA-256**: `ab148dc24573e40b01513eb9adac50ac45ec189933404fe06bfc5f2883d34fbc`
- **Training Period**: `NOT RECORDED (pre-2024-11-06 frozen scaler/weights)`
- **Validation Period**: `validation_rows=1236 (pre-calibration chronological split)`
- **Calibration Period**: `N/A`
- **Final Test Period**: `2024-11-08 12:00:00 -> 2024-12-29 23:00:00`
- **Sample Counts**: `{"test": 1236}`

## 3. Configuration, Hyperparameters & Dependencies
```json
{
  "training_configuration": {
    "window_alignment_runtime": "end_offset=0 (mismatched vs end_offset=-1 training)"
  },
  "hyperparameters": {
    "sequence_length": 168,
    "layers": "2-Layer LSTM + Dense",
    "notes": "Exact notebook epochs/lr NOT RECORDED"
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
    "artifact_path": "deep_learning/er_patient_arrival_lstm.keras",
    "artifact_sha256": "ee8890762a4594c84b96aa7723f4782bc8f3df9227effc92ada100b089a9097a",
    "checksum_verified": true,
    "evaluation_report_ref": "ml_model/FORECAST_MODEL_COMPARISON.md"
  }
}
```

## 4. Evaluation Metrics
```json
{
  "1h": {
    "mae": 4.41,
    "rmse": 6.91,
    "mape_pct": 25.29,
    "smape_pct": 23.96,
    "bias": -1.09,
    "sample_count": 1236
  },
  "3h": {
    "mae": 9.52,
    "rmse": 14.82,
    "mape_pct": 16.18,
    "smape_pct": 16.89,
    "bias": -3.53,
    "sample_count": 1236
  },
  "6h": {
    "mae": 15.27,
    "rmse": 22.87,
    "mape_pct": 12.86,
    "smape_pct": 13.48,
    "bias": -6.53,
    "sample_count": 1236
  },
  "24h": {
    "mae": 34.65,
    "rmse": 50.45,
    "mape_pct": 6.67,
    "smape_pct": 7.06,
    "bias": -29.26,
    "sample_count": 1236
  }
}
```

## 5. Baseline & Version Comparisons (Identical Dataset & Test Window)

| Role | Model Name | Version | Evaluation Window | Key Metrics |
| :--- | :--- | :---: | :--- | :--- |
| `current_production` | Statistical Direct Ridge Forecaster | `2.0.0` | `2024-11-08 12:00:00 -> 2024-12-29 23:00:00` | `{"1h": {"mae": 3.49, "rmse": 4.96, "mape_pct": 21.14, "smape_pct": 19.71, "bias": -0.45, "sample_count": 1236}, "3h": {"mae": 6.59, "rmse": 10.88, "mape_pct": 11.97, "smape_pct": 11.96, "bias": -1.48, "sample_count": 1236}, "6h": {"mae": 9.85, "rmse": 16.91, "mape_pct": 8.52, "smape_pct": 8.65, "bias": -2.83, "sample_count": 1236}, "24h": {"mae": 29.53, "rmse": 45.83, "mape_pct": 5.81, "smape_pct": 6.04, "bias": -13.31, "sample_count": 1236}}` |
| `baseline` | Seasonal Naive (168h) | `1.0.0` | `2024-11-08 12:00:00 -> 2024-12-29 23:00:00` | `{"1h": {"mae": 4.34, "rmse": 6.56, "mape_pct": 25.06, "smape_pct": 24.63, "bias": -0.66, "sample_count": 1236}, "3h": {"mae": 8.34, "rmse": 14.56, "mape_pct": 14.61, "smape_pct": 14.88, "bias": -1.98, "sample_count": 1236}, "6h": {"mae": 13.19, "rmse": 23.11, "mape_pct": 11.07, "smape_pct": 11.45, "bias": -3.96, "sample_count": 1236}, "24h": {"mae": 36.25, "rmse": 59.12, "mape_pct": 7.01, "smape_pct": 7.4, "bias": -15.42, "sample_count": 1236}}` |

## 6. Selection Decision & Governance
- **Decision**: `DEPRECATED`
- **Leakage Audit Passed**: `True`
- **Supersedes Version**: `None`
- **Approved By**: `Phase 3 ML Architecture Audit`
- **Reasoning**: Production LSTM (1h MAE 4.41, 24h bias -29.26) lost across every horizon (1h/3h/6h/24h) to Statistical Direct Ridge v2.0.0 due to end_offset=0 misalignment and poor extrapolation.

## 7. Known Limitations
- Evaluated exclusively on synthetic/unknown-provenance ER_dataset.csv.
- Production runtime end_offset=0 alignment mismatch against end_offset=-1 training.
- Severe negative bias (-29.26 arrivals) at 24h cumulative horizon.
