# ERFlow LSTM Historical Input Pipeline

## 1. Overview & Problem Fixed

Previously, [`DeepLearningService._get_historical_buffers()`](file:///d:/Downloads/erflow_project/backend/services/deep_learning_service.py) silently fell back to `artifact_loader.dataset_df.iloc[-168:]` (the final 168 records of the bundled synthetic `ER_dataset.csv` training dataset) or a synthetic sine wave whenever the incoming `HospitalState` lacked `recent_arrival_history`.

That behavior mixed static training records into live hospital forecasts and obscured missing historical telemetry.

---

## 2. Verified LSTM Model Input Contract

Verified against [`er_patient_arrival_lstm.keras`](file:///d:/Downloads/erflow_project/ml_model/deep_learning/er_patient_arrival_lstm.keras), [`er_lstm_config.json`](file:///d:/Downloads/erflow_project/ml_model/deep_learning/er_lstm_config.json), and [`er_feature_scaler.pkl`](file:///d:/Downloads/erflow_project/ml_model/deep_learning/er_feature_scaler.pkl):

- **Input tensor shape:** `(batch, 168, 17)` (`sequence_length = 168`, `number_of_features = 17`)
- **Output horizons:** `(batch, 4)` corresponding to cumulative arrivals at `1h`, `3h`, `6h`, `24h` (via `er_target_scaler.pkl` `RobustScaler`).
- **Exact 17-feature ordering (`LSTM_FEATURE_COLUMNS` in [`feature_engineering.py`](file:///d:/Downloads/erflow_project/backend/utils/feature_engineering.py)):**
  1. `arrival_rate`
  2. `arrival_lag_1`
  3. `arrival_lag_3`
  4. `arrival_lag_6`
  5. `arrival_lag_12`
  6. `arrival_lag_24`
  7. `arrival_lag_168`
  8. `arrival_rolling_mean_3h`
  9. `arrival_rolling_mean_6h`
  10. `arrival_rolling_mean_24h`
  11. `arrival_rolling_std_24h`
  12. `hour_sin`
  13. `hour_cos`
  14. `day_sin`
  15. `day_cos`
  16. `month_sin`
  17. `month_cos`

[`build_lstm_feature_matrix()`](file:///d:/Downloads/erflow_project/backend/utils/feature_engineering.py) constructs a `pandas.DataFrame` using causal rolling statistics and lags in this exact training-time column order before calling `feature_scaler.transform(feature_df)` and checking `np.isfinite`.

---

## 3. History Provider & Mode Semantics ([`history_provider.py`](file:///d:/Downloads/erflow_project/backend/services/history_provider.py))

### REAL Mode (`mode="real"`, default)
1. **Explicit Timestamped Observations (`HospitalState.arrival_observations`)**:
   - List of `{timestamp, arrival_rate}` objects (`>= 168` entries).
   - Validated for finite non-negative rates, valid timestamps, no duplicate timestamps, strict chronological ordering, and exact 1-hour consecutive spacing.
2. **Explicit Hourly Sequence (`HospitalState.recent_arrival_history`)**:
   - Ordered list of `>= 168` finite non-negative arrival counts, anchored to `observation_timestamp` or `(hour_of_day, day_of_week, month)`.
3. **Persisted Hospital History Store (`HospitalHistoryProvider.set_persisted_history`)**:
   - In-memory/persisted hospital observation store (empty by default; **never** populated from `ER_dataset.csv`).
4. **Missing / Invalid History**:
   - Returns an explicit unavailable [`ArrivalForecastResponse`](file:///d:/Downloads/erflow_project/backend/schemas/deep_learning.py) with `is_available=False`, `status="unavailable"`, `forecast_source="UNAVAILABLE"`, `fallback_used=False`, and `error_code` (`MISSING_HISTORY`, `INSUFFICIENT_HISTORY`, `OUT_OF_ORDER_TIMESTAMPS`, `DUPLICATE_TIMESTAMPS`, `MISSING_TIMESTAMPS`, `NON_FINITE_INPUT`, `INVALID_FEATURE_VALUE`, or `MISSING_FEATURES`).
   - [`OverviewService`](file:///d:/Downloads/erflow_project/backend/services/overview_service.py) preserves `engine_status["forecast"] = "unavailable"` without substituting hardcoded numbers.

### DEMO Mode (`mode="demo"`)
- Uses explicitly configured demonstration history (`EXPLICIT_DEMO_HOURLY_PATTERN_24H` or explicitly supplied demo observations), marked with `status="demo"`, `forecast_source="DEMO_CONFIGURED_HISTORY"`, `fallback_used=True`, and `"DEMO MODE"` `data_source`.
- Demo history is never returned in REAL mode.

---

## 4. Response Metadata & Frontend Handling

Every `ArrivalForecastResponse` now includes:
- `is_available`, `status`, `error`, `error_code`
- `forecast_source`, `history_window`, `generated_at`, `model_version`, `horizon`, `fallback_used`

In the React dashboard ([`PatientForecast.jsx`](file:///d:/Downloads/erflow_project/src/dashboard/pages/PatientForecast.jsx) and [`Overview.jsx`](file:///d:/Downloads/erflow_project/src/dashboard/pages/Overview.jsx)):
- **REAL ML MODE** renders an explicit insufficient-history / unavailable state when `< 168` hours of hospital observations are available and lets operators submit `>= 168` hourly values or timestamped JSON observations.
- **DEMO MODE** remains explicitly labeled with demo presets.
