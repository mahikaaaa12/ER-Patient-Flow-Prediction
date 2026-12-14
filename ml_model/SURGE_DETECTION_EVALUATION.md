# ERFlow Hybrid Surge Detection Reassessment & Evaluation Report

**Evaluation Pipeline**: [`backend/utils/surge_evaluation.py`](file:///d:/Downloads/erflow_project/backend/utils/surge_evaluation.py)  
**Machine-Readable Results**: [`ml_model/unsupervised/surge_comparative_evaluation.json`](file:///d:/Downloads/erflow_project/ml_model/unsupervised/surge_comparative_evaluation.json)  
**Dataset & Target Evaluated**: [`ml_model/data/ER_dataset.csv`](file:///d:/Downloads/erflow_project/ml_model/data/ER_dataset.csv) (`N = 8,760` hourly rows; `sha256: ab148dc24573e40b01513eb9adac50ac45ec189933404fe06bfc5f2883d34fbc`; target column: `is_surge`)  
**Provenance Disclaimer**: `UNKNOWN / Empirically Synthetic (Not real-world EHR data — synthetic evaluation metrics do NOT establish clinical validation)`

---

## 1. Executive Summary

Re-auditing ERFlow's surge detection pipeline confirmed the Phase 1 finding (**`1.82%` precision**, `1,080` false positives out of `1,100` alerts on Test `7008..8759`) and isolated three root causes in the legacy detector:

1. **Below-Median K-Means Distance Cutoff (`1.4`)**: On chronological training data (`0..5255`), the median distance to the nearest K-Means centroid (`P50`) is **`1.4707`**. Setting `SURGE_CLUSTER_DIST_THRESHOLD = 1.4` flagged over half of normal hospital hours (`54.97%` FPR on Test; `4,819` false positives across the full dataset).
2. **Flat Diurnal Arrival Upper Bound (`14–22 × 1.3 = 28.6`)**: During normal evening shifts (`18:00–22:00`), baseline `arrival_rate` averages `~29–33` pts/hr. Comparing evening arrivals against a flat `28.6` cutoff produced `284` Test false positives (`16.40%` FPR).
3. **Unstratified Logical OR with Bed Occupancy (`occupancy_percent > 88%`)**: Occupancy alone carries near-random surge discrimination (`PR-AUC = 0.0618` Validation / `0.0421` Test) because busy shifts regularly operate above `88%` without an exogenous arrival shock (`506` Test FPs).

By calibrating **Train-only (`0..5255`) `(hour_of_day, is_weekend)` arrival Z-scores** (`Z >= 2.5`), raising the K-Means cluster cutoff to the **Train `P99.5` tail (`3.67`)**, and stratifying `occupancy > 88%` into an **`ELEVATED_RISK`** capacity watch inside a **4-state hysteresis lifecycle (`NORMAL`, `ELEVATED_RISK`, `SURGE_DETECTED`, `RECOVERY`)**:

- **Holdout Test Precision (`7008..8759`, `N = 1,752`)**: **`1.82%` → `57.14%`** (**`31.4×`** gain; false positives cut by **`98.6%`**, from **`1,080` → `15`**)
- **Holdout Recall & Episode Detection**: **`100.0%` (`20 / 20` surge hours; `5 / 5` episodes)** with **`0.0` hours** mean detection delay
- **Specificity / FPR**: **`99.13%` / `0.87%`** (vs `37.64%` / `62.36%` legacy)
- **State Transition Stability**: **`720` → `281`** transitions (`61%` reduction in boundary chattering)

![Surge Detection Precision Recall Comparison](charts/surge_signal_pr_comparison.png)

---

## 2. Ground-Truth Target Definition & Limitations (`ER_dataset.csv['is_surge']`)

### 2.1 How `is_surge` Is Generated
- Across `8,760` hourly rows, `is_surge = 1` occurs on **`67` hours (`0.765%` prevalence)** grouped into **`15` contiguous episodes** lasting **`3 to 6` hours** each.
- On every normal row (`is_surge = 0`, `N = 8,693`), observed `arrival_rate` equals unobserved `arrival_rate_base` on **`100.00%`** (`1.0000`) of rows.
- During surge episodes (`is_surge = 1`), an exogenous multiplicative factor between **`1.67×` and `2.60×`** (median **`2.43×`**) scales `arrival_rate_base`. Occupancy, queue depth, and waiting time escalate downstream when base demand is already moderate/high.

### 2.2 Target Leak Check & Structural Limitation
- `arrival_rate_base` is **not** a production input (`HospitalState` only receives observed `arrival_rate`, `hour_of_day`, `day_of_week`, staffing, queue, occupancy, and severity) and is strictly excluded from detector inputs.
- **Nocturnal Low-Baseline Identifiability Limit**: Because the synthetic shock multiplier (`~2.4×`) is applied indiscriminately at any hour, nocturnal shocks occurring when `arrival_rate_base` is `2–5` pts/hr (e.g., `2024-03-25 03:00`: `arrival_rate = 5`, `occupancy_percent = 0%`, `waiting_time = 5` min; `2024-10-17 06:00–07:00`: `arrival_rate = 12`, `occupancy = 35%`) remain statistically indistinguishable from normal off-peak hours without label leakage. Consequently, any real-world EHR deployment must replace synthetic calibration tables with facility-specific triage arrival baselines and clinical review.

### 2.3 Chronological Evaluation Splits (`0..8759`)
| Split | Row Indices | Hours (`N`) | Positive Surge Hours (`is_surge=1`) | Contiguous Episodes | Purpose |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **Train** | `0..5255` | `5,256` | `16` | `4` | Fit `(hour, is_weekend)` mean/std & K-Means distance quantiles |
| **Validation** | `5256..7007` | `1,752` | `31` | `6` | Tune Z-score / distance thresholds & hysteresis parameters |
| **Final Test** | `7008..8759` | `1,752` | `20` | `5` | Untouched final holdout evaluation |

---

## 3. Historical Discrepancies & Legacy Signal Reproduction (`1.82%` Precision)

### 3.1 Historical Cutoff Discrepancies Resolved
- **`85%` vs `88%` Occupancy Cutoff**: Legacy frontend DEMO prediction logic ([`ERContext.jsx`](file:///d:/Downloads/erflow_project/src/context/ERContext.jsx)) and older chatbot adapters used `occupancy_percent > 85.0%` while the backend used `88.0%`. Additionally, [`SurgeDetection.jsx`](file:///d:/Downloads/erflow_project/src/dashboard/pages/SurgeDetection.jsx) displayed stale hardcoded copy (`Dist > 1.4 | Arrival > 1.3x | Occ > 88%`).
- **Single Authoritative Policy**: All services now consume [`get_surge_policy_config()`](file:///d:/Downloads/erflow_project/backend/services/unsupervised_service.py) / `GET /api/surge/policy`, defining `occupancy_percent > 88.0%` uniformly as `ELEVATED_RISK` capacity pressure rather than a standalone arrival-surge alarm. Both chatbot (`prediction_service.py` / `response_generator.py`) and frontend DEMO mode (`ERContext.jsx`) now mirror this exact policy.

### 3.2 Legacy Detector Reproduction on Final Test (`7008..8759`, `N = 1,752`, `Pos = 20`)

| Legacy Signal Component | Confusion Matrix `[[TN, FP], [FN, TP]]` | Precision | Recall | F1 | Specificity | FPR | FNR | PR-AUC | State Flips |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| K-Means Distance (`> 1.4`) | `[[780, 952], [1, 19]]` | `0.0196` | `0.9500` | `0.0383` | `0.4503` | `0.5497` | `0.0500` | `0.8273` | `844` |
| Flat Diurnal Arrival (`> 1.3 × max`) | `[[1448, 284], [0, 20]]` | `0.0658` | `1.0000` | `0.1235` | `0.8360` | `0.1640` | `0.0000` | `0.7319` | `264` |
| Occupancy Threshold (`> 88.0%`) | `[[1226, 506], [1, 19]]` | `0.0362` | `0.9500` | `0.0697` | `0.7079` | `0.2921` | `0.0500` | **`0.0421`** | `366` |
| **Combined Legacy Hybrid OR** | `[[652, 1080], [0, 20]]` | **`0.0182`** | `1.0000` | `0.0357` | `0.3764` | `0.6236` | `0.0000` | `0.8294` | `720` |

*(Across the full `8,760` rows, Legacy OR yields `TP=63, FP=5,404, FN=4, TN=3,289` — `1.15%` precision and `62.16%` FPR.)*

---

## 4. Validation-Only Threshold Selection & Precision-Recall Analysis (`5256..7007`, `Pos = 31`, `6` Episodes)

Thresholds were selected **strictly on Validation (`5256..7007`)** balancing precision against missed surge episodes, detection delay, and alert chattering:

| `z_surge` | `d_surge` (Train Quantile) | TP | FP | FN | Precision | Recall | F1 | Specificity | FPR | Ep Detected | Mean Delay (hr) | Transitions |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `2.00` | `3.14` (`P99`) | `28` | `12` | `3` | `0.7000` | `0.9032` | `0.7887` | `0.9930` | `0.0070` | `6/6` | `0.000` | `277` |
| `2.00` | `3.67` (`P99.5`) | `28` | `4` | `3` | `0.8750` | `0.9032` | `0.8889` | `0.9977` | `0.0023` | `6/6` | `0.000` | `266` |
| **`2.50`** | **`3.67` (`P99.5`)** | **`28`** | **`3`** | **`3`** | **`0.9032`** | **`0.9032`** | **`0.9032`** | **`0.9983`** | **`0.0017`** | **`6/6`** | **`0.000`** | **`264`** |
| `2.75` | `3.67` (`P99.5`) | `27` | `3` | `4` | `0.9000` | `0.8710` | `0.8852` | `0.9983` | `0.0017` | `6/6` | `0.167` | `265` |
| `3.00` | `3.67` (`P99.5`) | `27` | `3` | `4` | `0.9000` | `0.8710` | `0.8852` | `0.9983` | `0.0017` | `6/6` | `0.167` | `265` |
| `3.50` | `3.67` (`P99.5`) | `25` | `3` | `6` | `0.8929` | `0.8065` | `0.8475` | `0.9983` | `0.0017` | `6/6` | `0.167` | `267` |

**Why `z_surge = 2.50` + `d_surge = 3.67` Was Chosen Over Higher Z Cutoffs**:
Increasing `z_surge` from `2.50` to `2.75`/`3.00` adds zero precision gain (`FP` remains `3`) while dropping recall (`0.9032 → 0.8710`) and delaying initial surge detection (`0.000h → 0.167h` mean lag). Conversely, lowering `d_surge` from `3.67` (`P99.5`) to `3.14` (`P99`) nearly quadruples false positives (`3 → 11`) without adding true detections.

### 4-State Lifecycle & Hysteresis Policy (`NORMAL`, `ELEVATED_RISK`, `SURGE_DETECTED`, `RECOVERY`)
1. **`SURGE_DETECTED` (`is_surge = True`)**: `arrival_z >= 2.5` (`statistical_anomaly`) **OR** `kmeans_dist >= 3.67` (`cluster_anomaly`, Train `P99.5`).
2. **`ELEVATED_RISK` (`is_surge = False`)**: Occupancy `> 88.0%` (`operational_threshold`), moderate diurnal velocity (`arrival_z >= 2.0`), or `P95` multivariate drift (`kmeans_dist >= 2.15`).
3. **`RECOVERY` (`is_surge = False`, Hysteresis)**: Automatically retained after `SURGE_DETECTED` until `arrival_z < 1.5`, `occupancy <= 82.0%`, and `kmeans_dist < 2.0` hold for **`2` consecutive observations** (`hysteresis_steps = 2`), cutting Validation state flips from **`353` → `264`**.
4. **`NORMAL` (`is_surge = False`)**: All operational and statistical signals below recovery thresholds.

---

## 5. Final Untouched Holdout Test Performance (`7008..8759`, `N = 1,752`, `Pos = 20`, `5` Episodes)

| Model Variant | Confusion Matrix `[[TN, FP], [FN, TP]]` | Precision | Recall | F1 | Specificity | FPR | FNR | PR-AUC | Ep Detected | Delay (hr) | Flips |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| *Legacy Combined OR (Phase 1)* | *[[652, 1080], [0, 20]]* | *0.0182* | *1.0000* | *0.0357* | *0.3764* | *0.6236* | *0.0000* | *0.8294* | *5/5* | *0.0* | *720* |
| Diurnal Z-Score Only (`Z >= 2.5`) | `[[1726, 6], [0, 20]]` | `0.7692` | `1.0000` | `0.8696` | `0.9965` | `0.0035` | `0.0000` | `1.0000` | `5/5` | `0.0` | `22` |
| K-Means Tail Only (`dist >= 3.67`) | `[[1723, 9], [4, 16]]` | `0.6400` | `0.8000` | `0.7111` | `0.9948` | `0.0052` | `0.2000` | `0.8273` | `5/5` | `0.8` | `28` |
| **Hybrid 4-State (Stateless)** | `[[1717, 15], [0, 20]]` | **`0.5714`** | **`1.0000`** | **`0.7273`** | **`0.9913`** | **`0.0087`** | **`0.0000`** | **`0.9951`** | **`5/5`** | **`0.0`** | `426` |
| **Hybrid 4-State (with Hysteresis)** | `[[1717, 15], [0, 20]]` | **`0.5714`** | **`1.0000`** | **`0.7273`** | **`0.9913`** | **`0.0087`** | **`0.0000`** | **`0.9951`** | **`5/5`** | **`0.0`** | **`281`** |

*(Holdout test 4-state distribution with hysteresis: `NORMAL = 947`, `ELEVATED_RISK = 685`, `SURGE_DETECTED = 35`, `RECOVERY = 85`.)*

---

## 6. Operational Monitoring & Verification

[`monitoring_service.py`](file:///d:/Downloads/erflow_project/backend/services/monitoring_service.py) now tracks `high_demand_model["surge_operational_metrics"]` (surfaced via `/api/monitoring` and `/api/surge/acknowledge` outcome verification):
- `surge_alerts_generated`, `elevated_risk_events`, `recovery_events`, `normal_events`, `total_evaluations`
- `confirmed_surge_events`, `false_positives`, `false_negatives`, `true_negatives`
- Cumulative `precision`, `recall`, `f1`, `mean_detection_delay_hours`, and chronological `outcome_history`

```powershell
python -m backend.utils.surge_evaluation --json-out ml_model/unsupervised/surge_comparative_evaluation.json
pytest backend/tests/test_surge_anomaly_detection.py chatbot/tests/test_surge_anomaly_detection.py -v
```
