# ERFlow Forecasting Model Comparative Evaluation & Production Selection Report

**Report Date**: 2026-12-09  
**Validation Framework**: Phase 3 Leak-Free Chronological Pipeline ([`time_series_validation.py`](file:///d:/Downloads/erflow_project/backend/utils/time_series_validation.py))  
**Benchmark Script & Charts**: [`forecast_model_comparison.py`](file:///d:/Downloads/erflow_project/backend/utils/forecast_model_comparison.py)  
**Machine-Readable Results**: [`forecast_comparison_report.json`](file:///d:/Downloads/erflow_project/ml_model/deep_learning/forecast_comparison_report.json)  
**Dataset**: `ml_model/data/ER_dataset.csv` (`8,760` contiguous hourly observations, SHA-256 `ab148dc24573e40b01513eb9adac50ac45ec189933404fe06bfc5f2883d34fbc`)  
**Dataset Provenance Notice**: `UNKNOWN / Empirically Synthetic (not real-world EHR data)`. None of the metrics below constitute clinical validation without hospital EHR testing.

---

## Executive Summary & Production Decision

Prior to this audit, production arrival forecasting inside [`DeepLearningService`](file:///d:/Downloads/erflow_project/backend/services/deep_learning_service.py) still executed the persisted **2-Layer LSTM Neural Network** (`er_patient_arrival_lstm.keras`). Reproducing the comparative evaluation on the strictly untouched Phase 3 chronological holdout (`N = 1,236` windows, `2024-11-08 12:00` to `2024-12-29 23:00`, `purge_gap = 24h`) confirmed and quantified every historical deficiency:

1. **Production Runtime LSTM Underperforms Across Every Horizon**: With production `end_offset = 0` preprocessing (`[t-167 .. t]`, unshifted causal rolling), the LSTM yields **`1h MAE = 4.41`**, **`3h MAE = 9.52`**, **`6h MAE = 15.27`**, **`24h MAE = 34.65`** with severe **`-29.26`** underprediction bias and **`9.94` MAE** during High-Arrival (`>= P90 = 30.0 pts/hr`) surges.
2. **Even Fixing `end_offset=-1` Does Not Justify Retaining LSTM**: When fed its off-by-one training alignment (`end_offset = -1`, `shift(1).rolling()`), `lstm_train_aligned` still loses to **Statistical Direct Ridge** at `6h` (`10.79` vs `9.85`), `24h` (`34.16` vs `29.53`), carries `2.2x` worse 24h bias (`-28.90` vs `-13.31`), and underperforms during High-Arrival surges (`6.89` vs `6.28` at `1h`; `42.12` vs `36.36` at `24h`).
3. **Even Parameter-Free Seasonal Naive Beats Production LSTM**: A weekly+daily multi-period seasonal naive blend (`24h + 168h`) beats `lstm_prod_runtime` at every horizon (`3.82 / 7.43 / 11.99 / 32.59` MAE; High-Arrival `1h MAE = 6.60`).
4. **Production Replacement Executed**: The LSTM has been **replaced in production** behind `DeepLearningService`, `/api/predict/deep-learning`, `/api/forecast/arrivals`, `/api/dashboard/overview`, `OrchestratorService`, `RecommendationEngine`, `PatientVolumeModelAdapter` (Chatbot), and the React UI (`PatientForecast.jsx`, `ModelMonitoring.jsx`) by the **`Statistical Direct Ridge Forecaster` (`v2.0.0`)** using strict pre-test causal 168-hour features (`end_offset = 0`, `~3.7x` faster single-request inference latency: `4.86 ms` vs `17.94 ms`).

---

## 1. Empirical Data Periodicity & Seasonal Period Selection

Rather than assuming periodicity a priori, autocorrelation (`ACF`) and variance decomposition were computed strictly on the chronological **Training split** (`5,041` anchors), and seasonal naive candidate periods were compared strictly on the chronological **Validation split** (`N = 1,236`, `2024-08-13` – `2024-10-03`):

| Metric / Period | Lag `1h` | Lag `12h` | Lag `24h` (Daily) | Lag `48h` (2-Day) | Lag `168h` (Weekly) | Lag `336h` (Biweekly) |
|---|---:|---:|---:|---:|---:|---:|
| **Training Split ACF** | `0.6773` | `-0.1789` | `0.8145` | `0.7930` | **`0.8352`** | `0.8240` |
| **Validation 1h MAE** | `4.90` (persist) | `11.76` | `4.45` | `4.60` | **`4.19`** | — |
| **Validation 24h MAE** | `168.35` (persist) | `85.61` | `41.10` | `55.43` | **`31.24`** | — |

- **Variance Breakdown (Training)**: Hourly diurnal cycle accounts for **`79.03%`** (`Between-Hour Var / Total Var`) of total variance, while day-of-week accounts for **`3.62%`**.
- **Selected Periodicity**: Weekly (`168h`) seasonality captures both same-hour diurnal structure and same-day-of-week pattern (`ACF = 0.8352`), outperforming `24h` (`0.8145`, Val `1h MAE = 4.45` vs `4.19`) and `48h` on every horizon. Accordingly, `SeasonalNaiveForecaster.select_period_from_data()` selects **`168h`** from empirical validation data, and `Statistical Direct Ridge` embeds both `24h` and `168h` causal seasonal anchors within the `168`-hour buffer.

---

## 2. Investigation of the `end_offset=0` Alignment Mismatch

Inspection of `ml_model/deep_learning/lstm_test_results.csv` against `ml_model/data/ER_dataset.csv` verified every timestamp and indexing convention:

| Inspection Field | Anchor Index `i = 7450` (`csv` Row `0`) |
|---|---|
| **Forecast Generation Timestamp ($t$)** | `2024-11-06 10:00:00` (`arrival_rate[7450] = 14.0`) |
| **1h Target Timestamp ($t + 1$)** | `2024-11-06 11:00:00` (`arrival_rate[7451] = 16.0`, matches `actual_1h = 16`) |
| **Multi-Horizon Target Definition** | Cumulative future sum $\sum_{k=1}^{h} r_{t+k}$ for $h \in \{1, 3, 6, 24\}$ (`actual_3h=54`, `actual_6h=99`, `actual_24h=385`) |
| **Original Training Historical Endpoint** | `t - 1` (`09:00:00`, `end_offset = -1` with `shift(1).rolling()`) — excluded `r[t] = 14.0`! |
| **Production Runtime Historical Endpoint** | `t` (`10:00:00`, `end_offset = 0` with unshifted causal rolling) — includes `r[t] = 14.0` |
| **Max \|rounded pred - CSV pred\| (First 15 Rows)** | **`0.0` patients** with `end_offset=-1, shift_rolling=True` vs **`14.0` patients** with `end_offset=0` |
| **Production Phase-Shift Penalty (MAE Delta)** | **`+1.00`** (`1h`), **`+3.01`** (`3h`), **`+4.48`** (`6h`), **`+0.49`** (`24h`) |

The replacement **Statistical Direct Ridge Forecaster (`v2.0.0`)** uses exact causal **`end_offset = 0`** features `[t - 167 .. t]` at **both training time and production inference** via shared [`build_168h_ridge_features()`](file:///d:/Downloads/erflow_project/backend/utils/forecasting_models.py), eliminating train/serving sequence-offset skew permanently.

---

## 3. Identical-Window Chronological Holdout Comparison (`N = 1,236`, `purge = 24h`)

Evaluated strictly on untouched chronological test anchors (`7500 .. 8735`, `2024-11-08 12:00` to `2024-12-29 23:00`):

### A. Overall Accuracy & Error Metrics by Horizon

| Model / Strategy | 1h MAE | 1h RMSE | 1h MAPE | 1h sMAPE | 1h Bias | 3h MAE | 6h MAE | 24h MAE | 24h RMSE | 24h Bias | Non-Overlap 24h MAE (`N=52`) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **Statistical Direct Ridge (`v2.0.0`, Train+Val Fit)** | **3.49**\* | **4.96** | 21.14% | 19.71% | -0.45 | **6.59**\* | **9.85** | **29.53** | **45.83** | -13.31 | — |
| **LSTM (`train_aligned`, `off=-1`, `shift1`)** | **3.41** | 5.22 | **20.07%** | **19.08%** | -1.08 | **6.51** | 10.79 | 34.16 | 50.18 | -28.90 | 31.87 |
| **LSTM (`prod_runtime`, `off=0` deployed)** | 4.41 | 6.91 | 25.29% | 23.96% | -1.09 | 9.52 | 15.27 | 34.65 | 50.45 | -29.26 | 32.04 |
| **LSTM (`recursive_prod`, 24-step)** | 4.41 | 6.91 | 25.29% | 23.95% | -1.09 | 9.74 | 15.73 | 34.51 | 50.10 | -26.56 | 33.27 |
| **Baseline: Seasonal Naive Blend (`24h+168h`)** | 3.82 | 5.62 | 22.29% | 21.34% | -0.41 | 7.43 | 11.99 | 32.59 | 47.92 | -8.96 | 31.81 |
| **Baseline: Seasonal Naive (`168h` Weekly)** | 4.34 | 6.56 | 25.06% | 24.63% | -0.66 | 8.34 | 13.19 | 36.25 | 59.12 | -15.42 | 35.81 |
| **Baseline: Seasonal Naive (`24h` Daily)** | 4.40 | 6.57 | 26.02% | 24.46% | **-0.16** | 8.86 | 14.98 | 44.44 | 60.21 | **-2.50** | 43.19 |
| **Baseline: Historical Hour × DoW Avg** | 3.57 | 5.30 | 20.44% | 20.56% | -1.68 | 8.39 | 15.75 | 60.37 | 75.62 | -41.26 | 59.78 |
| **Baseline: Historical Hourly Avg** | 3.80 | 5.50 | 22.13% | 21.97% | -1.78 | 9.30 | 17.70 | 67.48 | 82.50 | -43.25 | 64.64 |
| **Baseline: Persistence (`h × r[t]`)** | 5.03 | 7.45 | 33.06% | 27.46% | 0.00 | 16.87 | 41.95 | 172.67 | 218.49 | +0.47 | 64.29 |

\* *On active production preprocessing (`end_offset=0`), Statistical Direct Ridge ranks #1 across every single horizon (`1h, 3h, 6h, 24h`) and achieves the lowest `1h` RMSE (`4.96`), `6h` MAE (`9.85`), `24h` MAE (`29.53`), and `24h` RMSE (`45.83`) among all models tested — while keeping `splits.calibration` (`N=816`) 100% out-of-sample for conformal uncertainty intervals.*

### B. High-Arrival Surge Period Performance (`arrival_rate >= P90 = 30.0 pts/hr`, `N = 193`)

| Model / Strategy | High-Arrival 1h MAE | High-Arrival 1h RMSE | High-Arrival 1h Bias | High-Arrival 24h MAE | High-Arrival 24h RMSE | High-Arrival 24h Bias |
|---|---:|---:|---:|---:|---:|---:|
| **Statistical Direct Ridge (`v2.0.0`)** | **6.28** | **9.03** | -4.87 | **36.36** | — | -21.25 |
| **LSTM (`train_aligned`, `off=-1`)** | 6.89 | 10.68 | -6.70 | 42.12 | 59.16 | -38.58 |
| **LSTM (`prod_runtime`, `off=0`)** | 9.94 | 14.21 | -9.72 | 42.82 | 59.68 | -39.40 |
| **Baseline: Seasonal Naive Blend (`24h+168h`)** | 6.60 | 10.38 | -3.87 | 39.36 | 53.74 | -13.04 |
| **Baseline: Seasonal Naive (`168h`)** | 7.44 | 11.67 | -4.30 | 42.83 | 67.58 | -21.42 |
| **Baseline: Seasonal Naive (`24h`)** | 6.98 | 11.34 | **-3.44** | 51.13 | 66.73 | **-4.66** |
| **Baseline: Historical Hour × DoW Avg** | **6.15** | 10.15 | -5.87 | 71.15 | 86.49 | -59.74 |

During surge conditions (`>= P90`), **Statistical Direct Ridge reduces `1h` MAE by `36.8%` (`6.28` vs `9.94`) and cuts systematic underprediction bias in half (`-4.87` vs `-9.72`)** relative to the prior production LSTM.

---

## 4. Reproducible Visual Comparisons

![Multi-Horizon Holdout MAE Comparison](file:///d:/Downloads/erflow_project/ml_model/charts/forecast_horizon_mae_comparison.png)

![24h Forecast Bias and High-Arrival Surge Error](file:///d:/Downloads/erflow_project/ml_model/charts/forecast_bias_and_high_arrival.png)

![Dataset Seasonality ACF and Holdout Tracking Trajectory](file:///d:/Downloads/erflow_project/ml_model/charts/seasonality_acf_and_alignment_effect.png)

---

## 5. Production Integration & Metadata Updates

- **Replaced Engine**: [`DeepLearningService.forecast_arrivals()`](file:///d:/Downloads/erflow_project/backend/services/deep_learning_service.py) now loads verified [`statistical_direct_ridge.joblib`](file:///d:/Downloads/erflow_project/backend/artifacts/deep_learning/statistical_direct_ridge.joblib) via [`ArtifactLoader`](file:///d:/Downloads/erflow_project/backend/services/artifact_loader.py) (`patient_volume_ridge`, version `2.0.0`), preserving `ArrivalForecastResponse`, `HistoryProvider` `REAL`/`DEMO` isolation, and all API routes (`/api/predict/deep-learning`, `/api/forecast/arrivals`, `/api/dashboard/overview`).
- **Centralized Manifest**: [`ARTIFACT_MANIFEST.json`](file:///d:/Downloads/erflow_project/backend/artifacts/ARTIFACT_MANIFEST.json) & [`model_manifest.py`](file:///d:/Downloads/erflow_project/backend/services/model_manifest.py) register `"patient_volume_ridge"` (`PASS (PRIMARY PRODUCTION FORECASTER - SYNTHETIC ONLY)`) for `monitoring_key = "patient_volume_model"` and mark `"patient_volume_lstm"` as `DEPRECATED (REPLACED BY STATISTICAL DIRECT RIDGE - UNDERPERFORMS ON 1h-24h)`.
- **Chatbot & Frontend Consistency**: [`PatientVolumeModelAdapter`](file:///d:/Downloads/erflow_project/chatbot/app/ml_service/model_adapters.py), [`OrchestratorService`](file:///d:/Downloads/erflow_project/backend/services/orchestrator_service.py), [`RecommendationEngine`](file:///d:/Downloads/erflow_project/backend/services/recommendation_engine.py), [`PatientForecast.jsx`](file:///d:/Downloads/erflow_project/src/dashboard/pages/PatientForecast.jsx), and [`ModelMonitoring.jsx`](file:///d:/Downloads/erflow_project/src/dashboard/pages/ModelMonitoring.jsx) surface the updated `"Statistical Direct Ridge Forecaster"` (`v2.0.0`) metadata and benchmark `validation_metrics` while maintaining full schema compatibility.

### Reproducibility Commands

```bash
python -m backend.utils.forecast_model_comparison
python scripts/generate_model_manifest.py
pytest backend/tests/test_forecast_model_comparison.py backend/tests/test_time_series_validation.py backend/tests/test_lstm_forecasting.py -v
```
