# ERFlow Standardized Chronological & Walk-Forward Time-Series Validation Report

**Pipeline Version**: `1.0.0` (`ts-validation-v1.0`)  
**Generated Report Artifact**: [`time_series_validation_report.json`](file:///d:/Downloads/erflow_project/ml_model/deep_learning/time_series_validation_report.json)  
**Validation Module**: [`time_series_validation.py`](file:///d:/Downloads/erflow_project/backend/utils/time_series_validation.py)  
**Regression & Leakage Test Suite**: [`test_time_series_validation.py`](file:///d:/Downloads/erflow_project/backend/tests/test_time_series_validation.py)  
**Dataset**: `ml_model/data/ER_dataset.csv` (`8,760` contiguous hourly records, `2024-01-01 00:00:00` to `2024-12-30 23:00:00`)  
**Dataset SHA-256**: `ab148dc24573e40b01513eb9adac50ac45ec189933404fe06bfc5f2883d34fbc`  
**Deterministic Seed**: `42`

> **Clinical Validation Disclaimer:** `ER_dataset.csv` has **UNKNOWN / Empirically Synthetic** provenance. None of the metrics reported below constitute real-world hospital EHR or clinical validation. Furthermore, multi-day `7d` and `30d` recursive rollouts remain unvalidated outside the 4-output (`1h`, `3h`, `6h`, `24h`) benchmark.

---

## 1. Existing Pipeline Audit & Leakage Fixes

Auditing the prior forecasting evaluation code ([`lstm_evaluation.py`](file:///d:/Downloads/erflow_project/backend/utils/lstm_evaluation.py)) alongside [`feature_engineering.py`](file:///d:/Downloads/erflow_project/backend/utils/feature_engineering.py) identified the following methodological gaps resolved by [`time_series_validation.py`](file:///d:/Downloads/erflow_project/backend/utils/time_series_validation.py):

1. **Lack of Purge Gaps & Missing Calibration Split**: The original split (`168 / 6165 / 7450 / 8735`) had `purge_gap = 0`, allowing validation anchor `7449` to include 24-hour target sums spanning into test rows `[7450..7473]`, and omitted a dedicated empirical residual calibration split.
2. **Whole-Table `.bfill()` Hazard**: Calling `feature_table.ffill().bfill()` on an unsliced dataframe risks propagating future values backward across missing intervals. The new pipeline enforces `validate_and_align_series(..., strict_continuity=True)` (failing on gaps, duplicates, or non-monotonic timestamps) and physically slices dataframes at `<= max(eval_indices)` (`df_causal`) and `<= max(train_indices) + max_horizon` (`df_fit`) prior to feature generation and scaling.
3. **Training-Only Regimes & Feature Selection**: `StandardScaler`, optional correlation feature selection, validation alpha tuning (`tune_ridge_alphas_on_validation`), empirical conformal residual quantiles (`calibration_q90`), and `P10`/`P90` arrival regime cutoffs (`P10 = 7.0`, `P90 = 30.0` pts/hr) are fitted strictly on pre-target-bounded causal splits.
4. **Absence of Walk-Forward Evaluation**: Both expanding-window and rolling-window out-of-fold validation (bounded strictly prior to `final_test[0]`) were added alongside the untouched holdout benchmark.

---

## 2. Temporal Split Architecture (`purge_gap = 24h`)

With `history_length = 336` (168h lag warmup + 168h LSTM sequence context) and `max_horizon = 24h`, the pipeline partitions the dataset with zero target overlap across partitions (`max(prev_target) < min(next_anchor)`):

| Partition | Anchor Rows | Index Range | Anchor Timestamp Range | Max Target Timestamp | Purpose |
|---|---:|---|---|---|---|
| **Train** | 5,041 | `335 .. 5375` | `2024-01-14 23:00` – `2024-08-11 23:00` | `2024-08-12 23:00` | Fit scalers, Ridge regressors, `P10`/`P90` regime bounds |
| **Purge Gap 1** | 24 | `5376 .. 5399` | — | — | Prevents `24h` target leakage from Train into Validation |
| **Validation** | 1,236 | `5400 .. 6635` | `2024-08-13 00:00` – `2024-10-03 11:00` | `2024-10-04 11:00` | Tune Ridge regularization (`1h=50.0, 3h=10.0, 6h=1.0, 24h=1000.0`) |
| **Purge Gap 2** | 24 | `6636 .. 6659` | — | — | Prevents target leakage from Validation into Calibration |
| **Calibration** | 816 | `6660 .. 7475` | `2024-10-04 12:00` – `2024-11-07 11:00` | `2024-11-08 11:00` | Estimate 90% empirical abs residual intervals (`1h=6.99, 3h=15.55, 6h=23.93, 24h=101.48`) |
| **Purge Gap 3** | 24 | `7476 .. 7499` | — | — | Prevents target leakage into Final Untouched Test |
| **Final Test** | 1,236 | `7500 .. 8735` | `2024-11-08 12:00` – `2024-12-29 23:00` | `2024-12-30 23:00` | Final out-of-sample generalization benchmark (untouched during tuning/calibration) |

---

## 3. Untouched Final Holdout Test Benchmark (`N = 1,236`, `purge = 24h`)

All models evaluated on identical chronological windows (`2024-11-08 12:00:00` to `2024-12-29 23:00:00`):

| Model / Baseline | 1h MAE | 1h RMSE | 1h MAPE | 1h sMAPE | 1h Bias | 3h MAE | 6h MAE | 24h MAE | 24h RMSE | 24h Bias |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **Statistical Direct Ridge (Val-Tuned)** | 3.50 | **4.85** | 21.59% | 19.86% | -0.31 | 6.63 | **9.78** | **29.28** | **45.40** | -11.95 |
| **LSTM (`train_aligned`, `off=-1`, `shift1`)** | **3.41** | 5.22 | **20.07%** | **19.08%** | -1.08 | **6.51** | 10.79 | 34.16 | 50.18 | -28.90 |
| **LSTM (`prod_runtime`, `off=0`)** | 4.41 | 6.91 | 25.29% | 23.96% | -1.09 | 9.52 | 15.27 | 34.65 | 50.45 | -29.26 |
| **Baseline: Historical Hour × DoW Avg** | 3.57 | 5.30 | 20.44% | 20.56% | -1.68 | 8.39 | 15.75 | 60.37 | 75.62 | -41.26 |
| **Baseline: Seasonal Naive (168h Weekly)** | 4.34 | 6.56 | 25.06% | 24.63% | -0.66 | 8.34 | 13.19 | 36.25 | 59.12 | -15.42 |
| **Baseline: Seasonal Naive (24h Daily)** | 4.40 | 6.57 | 26.02% | 24.46% | **-0.16** | 8.86 | 14.98 | 44.44 | 60.21 | **-2.50** |
| **Baseline: Persistence (`h × r[t]`)** | 5.03 | 7.45 | 33.06% | 27.46% | 0.00 | 16.87 | 41.95 | 172.67 | 218.49 | +0.47 |

### Non-Overlapping `24h` Disjoint Windows (`N = 52`) & Operational Segments (Ridge)
- **Non-overlapping `24h` check (`N = 52`)**: Statistical Direct Ridge achieves `27.60` MAE / `43.72` RMSE / `-12.44` Bias vs. Production LSTM `32.04` MAE / `47.31` RMSE / `-26.21` Bias.
- **Peak (`08:00–21:00`, `N = 723`) vs. Off-Peak (`22:00–07:00`, `N = 513`)**: Ridge achieves `1h MAE = 3.63` (24h `29.02`) during peak hours and `1h MAE = 3.31` (24h `29.65`) off-peak.
- **Arrival Regimes (training quantiles `P10 = 7.0`, `P90 = 30.0` pts/hr)**:
  - High arrival (`>= 30.0`, `N = 193`): Ridge `1h MAE = 6.10` (`bias = -4.60`), `24h MAE = 35.11` (`bias = -19.74`).
  - Normal band (`N = 967`): Ridge `1h MAE = 2.95` (`bias = +0.23`), `24h MAE = 28.79` (`bias = -12.56`).
  - Low arrival (`<= 7.0`, `N = 76`): Ridge `1h MAE = 3.83` (`bias = +3.72`), `24h MAE = 20.82` (`bias = +15.51`).

---

## 4. Pre-Test Walk-Forward Validation (Bounded Strictly `< final_test[0] = 7500`)

Both walk-forward schemes advance across `30`-day (`720h`) evaluation windows with mandatory `24h` purge gaps before every evaluation fold and strict upper boundary `max_eval_end_idx = 7500`.

### A. Expanding-Window Walk-Forward (`5` Folds, `3,541` Out-of-Fold Windows, `2024-06-13` – `2024-11-08`)

| Model / Baseline | 1h MAE | 3h MAE | 6h MAE | 24h MAE | 24h RMSE | 24h Bias |
|---|---:|---:|---:|---:|---:|---:|
| **Statistical Direct Ridge** | 3.48 | 6.82 | 10.38 | 28.44 | 41.93 | +5.49 |
| **LSTM (`prod_runtime`)**\* | 4.28 | 8.74 | 13.61 | 18.98 | 36.16 | -8.29 |
| **LSTM (`train_aligned`)**\* | 3.27 | 5.76 | 8.69 | 18.89 | 36.09 | -8.10 |
| **Baseline: Historical Hour × DoW Avg** | **3.10** | 5.90 | 9.23 | 23.52 | 37.62 | +2.39 |
| **Baseline: Seasonal Naive (168h)** | 4.16 | 8.09 | 12.53 | 31.35 | 54.24 | +1.43 |
| **Baseline: Seasonal Naive (24h)** | 4.51 | 9.41 | 15.50 | 42.71 | 60.20 | +0.08 |
| **Baseline: Persistence** | 4.97 | 16.35 | 41.19 | 171.47 | 219.61 | -0.41 |

### B. Rolling-Window Walk-Forward (`6` Folds, `2,880h` Train Window, `4,261` OOF Windows, `2024-05-14` – `2024-11-08`)

| Model / Baseline | 1h MAE | 3h MAE | 6h MAE | 24h MAE | 24h RMSE | 24h Bias |
|---|---:|---:|---:|---:|---:|---:|
| **Statistical Direct Ridge** | 3.42 | 6.60 | 9.95 | 25.72 | 39.12 | -2.25 |
| **LSTM (`prod_runtime`)**\* | 4.24 | 8.61 | 13.36 | 18.05 | 33.76 | -6.27 |
| **LSTM (`train_aligned`)**\* | 3.22 | 5.55 | 8.29 | 17.99 | 33.73 | -6.10 |
| **Baseline: Historical Hour × DoW Avg** | **3.09** | 5.94 | 9.42 | 25.49 | 38.23 | +7.00 |
| **Baseline: Seasonal Naive (168h)** | 4.08 | 7.82 | 12.06 | 30.21 | 51.18 | -0.94 |
| **Baseline: Seasonal Naive (24h)** | 4.45 | 9.18 | 15.05 | 41.77 | 58.57 | -0.22 |
| **Baseline: Persistence** | 4.92 | 16.23 | 40.88 | 169.79 | 215.92 | -0.64 |

\* **Methodological Caveat on Pretrained LSTM Walk-Forward Folds**: Because the persisted `er_patient_arrival_lstm.keras` checkpoint was originally trained on the first ~70% of `ER_dataset.csv` (`indices 168 .. 6164`, up to `2024-09-13`), pre-test walk-forward folds through September 2024 overlap the frozen LSTM's original training set (`in-sample`), explaining its lower `24h` MAE (`18.0–19.0`) on intermediate folds and its sharp degradation on the untouched November–December `final_test` holdout (`34.16–34.65` MAE, `-29` bias). Even during in-sample walk-forward folds, `lstm_prod_runtime` (`4.24–4.28` MAE at `1h`, `8.61–8.74` at `3h`, `13.36–13.61` at `6h`) still underperforms `Statistical Direct Ridge` and `Historical Hour × DoW` across `1h–6h` horizons due to the `end_offset=0` sequence alignment bug.

---

## 5. Reproducible Execution

```bash
python -m backend.utils.time_series_validation --json-out ml_model/deep_learning/time_series_validation_report.json
pytest backend/tests/test_time_series_validation.py -v
```
