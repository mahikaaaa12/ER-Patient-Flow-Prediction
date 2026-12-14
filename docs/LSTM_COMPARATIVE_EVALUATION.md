# LSTM Patient-Arrival Forecasting: Comparative Evaluation & Audit

**Evaluation Script:** [`backend/utils/lstm_evaluation.py`](file:///d:/Downloads/erflow_project/backend/utils/lstm_evaluation.py)  
**Machine-Readable Results:** [`ml_model/deep_learning/lstm_comparative_evaluation.json`](file:///d:/Downloads/erflow_project/ml_model/deep_learning/lstm_comparative_evaluation.json)  
**Dataset Scope:** `ml_model/data/ER_dataset.csv` (`8,760` hourly rows; synthetic / undocumented origin — not real-world clinical validation)

---

## 1. Chronological Split Design (Zero Overlap / Untouched Final Test Set)

Using valid causal rows `168..8735` (`8,568` observations leaving 168h history at the start and 24h target at the end):

- **Training Split:** indices `168..6164` (`N = 5,997`, `2024-01-08 00:00` to `2024-09-13 20:00`)
- **Validation Split (Model/Alpha Selection Only):** indices `6165..7449` (`N = 1,285`, `2024-09-13 21:00` to `2024-11-06 09:00`)
- **Final Holdout Test Split (Untouched During Tuning):** indices `7450..8735` (`N = 1,286`, `2024-11-06 10:00` to `2024-12-29 23:00` — exact same windows as `lstm_test_results.csv`)
- **Non-Overlapping 24h Sensitivity Check:** `step = 24` across the final test split (`54` disjoint 24h windows)

---

## 2. Pipeline & Preprocessing Audit Findings

1. **Sequence-to-Target Offset & Rolling-Shift Bug (`end_offset = -1` + `shift(1)`):**
   - Inspecting [`er_feature_scaler.pkl`](file:///d:/Downloads/erflow_project/ml_model/deep_learning/er_feature_scaler.pkl) confirms it was fitted on rows `0..6131` (70% train split, no global test leakage).
   - Reconstructing predictions against [`lstm_test_results.csv`](file:///d:/Downloads/erflow_project/ml_model/deep_learning/lstm_test_results.csv) shows `0.0` maximum integer rounding difference across all 60 test cells (`15` rows × `4` horizons) **only** when rolling statistics (`arrival_rolling_mean_*`, `arrival_rolling_std_24h`) use `.shift(1)` AND the 168-step input sequence ends at **`t - 1` (`end_offset = -1`)**, dropping observation `t` while predicting `[t+1 .. t+24]`.
   - Production inference ([`deep_learning_service.py`](file:///d:/Downloads/erflow_project/backend/services/deep_learning_service.py) + [`build_lstm_feature_matrix()`](file:///d:/Downloads/erflow_project/backend/utils/feature_engineering.py)) uses **unshifted** causal rolling features ending at **`t` (`end_offset = 0`)**, introducing a 1-step phase mismatch that degrades live runtime MAE by `+1.00` (1h), `+3.00` (3h), `+4.49` (6h), and `+0.51` (24h).
2. **Direct Multi-Horizon vs. Recursive 1-Step Strategy:**
   - The `.keras` network (`LSTM(128) -> LSTM(64) -> Dense(32) -> Dense(4)`) directly predicts 4 cumulative targets `[1h, 3h, 6h, 24h]`.
   - Recursive 1-step rollout (`_run_recursive_forecasting`, also used heuristically for `7d` and `30d`) performs worse than direct outputs at `3h` (`9.66` vs `9.42` MAE) and `6h` (`15.55` vs `15.07` MAE). `7d` and `30d` remain unsupported by the 4-output model architecture.
3. **Historical Backup Report Metrics:**
   - Previously cited historical numbers (`LSTM MAE: 8.07 / 21.39 / 45.42 / 58.25` vs `Seasonal MAE: 4.56 / 8.59 / 12.94 / 40.96`) are not reproduced by either [`ml_model/deep_learning/`](file:///d:/Downloads/erflow_project/ml_model/deep_learning/er_patient_arrival_lstm.keras) or [`ml_model/deep_learning_backup/`](file:///d:/Downloads/erflow_project/ml_model/deep_learning_backup/er_patient_arrival_lstm.keras) (`3.37 / 6.26 / 9.91 / 29.90` train-aligned; `4.45 / 9.40 / 14.69 / 30.36` runtime-aligned).
   - [`lstm_test_results.csv`](file:///d:/Downloads/erflow_project/ml_model/deep_learning/lstm_test_results.csv) (`3.39 / 6.40 / 10.58 / 33.17`) is reproduced to within rounding (`3.39 / 6.42 / 10.58 / 33.17`).

---

## 3. Final Test Comparison (`N = 1,286` Identical Windows)

| Model / Strategy | 1h MAE | 1h RMSE | 1h MAPE | 1h sMAPE | 1h Bias | 3h MAE | 6h MAE | 24h MAE | 24h RMSE | 24h Bias | Non-Overlap 24h MAE |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **Statistical: Direct Multi-Horizon Ridge** | 3.49 | **4.85** | 21.87% | 19.99% | -0.25 | 6.69 | **9.87** | **29.87** | **45.79** | -9.07 | **27.90** |
| **LSTM Current (Train-Aligned: `shift(1)`, `off=-1`)** | **3.39** | 5.17 | **20.33%** | **19.26%** | -1.04 | **6.42** | 10.58 | 33.17 | 49.23 | -27.89 | 32.41 |
| **LSTM Current (Production Runtime: `off=0`)** | 4.39 | 6.86 | 25.63% | 24.11% | -1.05 | 9.42 | 15.07 | 33.68 | 49.51 | -28.19 | 32.81 |
| **LSTM Current (Recursive 1-Step Runtime)** | 4.39 | 6.86 | 25.63% | 24.11% | -1.05 | 9.66 | 15.55 | 33.53 | 49.18 | -25.53 | 33.14 |
| **Historical Hour × DayOfWeek Avg (`<7450`)** | 3.55 | 5.24 | 20.75% | 20.66% | -1.56 | 8.27 | 15.45 | 59.07 | 74.31 | -38.51 | 58.92 |
| **Historical Hourly Mean (`<7450`)** | 3.78 | 5.45 | 22.51% | 22.05% | -1.61 | 9.21 | 17.49 | 66.45 | 81.29 | -39.76 | 64.55 |
| **Seasonal Naive (24h Prior Day)** | 4.37 | 6.49 | 26.04% | 24.52% | -0.15 | 8.73 | 14.68 | 43.40 | 59.20 | **-2.99** | 41.61 |
| **Seasonal Naive (168h Prior Week)** | 4.44 | 7.01 | 25.72% | 24.89% | -0.44 | 8.71 | 13.95 | 39.55 | 65.46 | -10.63 | 39.89 |
| **Persistence (`h × r[t]`)** | 5.02 | 7.40 | 33.26% | 27.70% | **+0.00** | 16.82 | 41.86 | 172.04 | 217.47 | +0.02 | 74.30 |

### Model Comparison Chart (Final Test MAE across Horizons)

```mermaid
xychart-beta
    title "Final Test MAE by Forecast Horizon (Lower is Better, N=1286)"
    x-axis ["1h MAE", "3h MAE", "6h MAE", "24h MAE"]
    y-axis "MAE (Patients)" 0 --> 45
    bar [4.39, 9.42, 15.07, 33.68]
    bar [3.39, 6.42, 10.58, 33.17]
    bar [4.44, 8.71, 13.95, 39.55]
    bar [3.49, 6.69, 9.87, 29.87]
```

*(Series order left-to-right: Production Runtime LSTM, Train-Aligned LSTM, Seasonal Naive 168h, Statistical Direct Multi-Horizon Ridge.)*

---

## 4. Stratified Performance Slices (1h & High-Arrival Periods)

| Model | Peak 08:00–21:00 (`N=753`) 1h MAE / Bias | Off-Peak 22:00–07:00 (`N=533`) 1h MAE / Bias | High-Arrival `>= P90 (32.0 pts/hr)` (`N=149`) 1h MAE / RMSE / Bias | Normal `< P90` (`N=1,137`) 1h MAE |
|---|---:|---:|---:|---:|
| **Statistical Direct Ridge** | 3.64 / -0.44 | **3.29 / +0.03** | **6.64 / 9.58 / -5.94** | 3.08 |
| **LSTM (Train-Aligned)** | **3.47** / -1.26 | 3.29 / -0.74 | 8.03 / 11.96 / -8.02 | **2.78** |
| **LSTM (Production Runtime)** | 3.87 / -0.70 | 5.13 / -1.54 | 10.79 / 15.17 / -10.77 | 3.55 |
| **Hour × DoW Mean** | 3.70 / -1.63 | 3.34 / -1.47 | 7.25 / 11.39 / -7.22 | 3.07 |
| **Seasonal Naive (24h)** | 4.67 / -0.15 | 3.93 / -0.15 | 7.17 / 11.75 / -5.00 | 4.00 |
| **Seasonal Naive (168h)** | 4.80 / -0.40 | 3.95 / -0.50 | 8.06 / 12.18 / -5.71 | 3.97 |

Day-of-week `1h` MAE shows Tuesday peak errors across all models due to synthetic high-variance shifts (`Statistical Ridge`: `3.15–3.66` Mon/Wed–Sun, `4.66` Tue; `Production LSTM`: `3.95–4.80` Mon/Wed–Sun, `5.47` Tue).

---

## 5. Model-Selection Recommendation

**Recommendation: Replace the production 2-Layer LSTM with Statistical Direct Multi-Horizon Ridge (with causal seasonal anchors) as the primary forecasting baseline.**

Justification:
1. **Production LSTM Loses Across All Horizons:** Under actual runtime feature construction, the deployed LSTM (`4.39 / 9.42 / 15.07 / 33.68`) underperforms `Statistical Direct Ridge` (`3.49 / 6.69 / 9.87 / 29.87`) at all 4 horizons, underperforms `Seasonal Naive (24h/168h)` at `1h–6h`, and underperforms `Hour × DoW Average` at `1h–3h`.
2. **Even Train-Aligned LSTM Fails on RMSE, Bias, and High-Arrival Peaks:** Even if inference reproduced the `end_offset = -1` + `shift(1)` training quirk, the LSTM loses to simple linear Ridge on RMSE at every horizon (`5.17/11.16/18.08/49.23` vs `4.85/10.75/16.76/45.79`), has 3× worse 24h bias (`-27.89` vs `-9.07`), and loses during critical high-arrival surges (`8.03` vs `6.64` 1h MAE).
3. **Operational Simplicity:** Direct Multi-Horizon Ridge uses simple closed-form linear weights with zero neural-network runtime overhead and preserves interpretability across seasonal anchors and calendar harmonics. Revisit sequence deep learning only when genuine multi-year real-world EHR arrival logs exist and out-of-sample benchmarks beat statistical baselines on identical pipelines.
