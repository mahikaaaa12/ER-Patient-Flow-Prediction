# ERFlow Dataset Provenance & Data-Integrity Audit

**Audit Date:** 2026-12-07  
**Primary Dataset Audited:** [`ml_model/data/ER_dataset.csv`](file:///d:/Downloads/erflow_project/ml_model/data/ER_dataset.csv)  
**Reproducible Audit Script:** [`backend/utils/dataset_audit.py`](file:///d:/Downloads/erflow_project/backend/utils/dataset_audit.py)  
**Validation Test Suite:** [`backend/tests/test_dataset_validation.py`](file:///d:/Downloads/erflow_project/backend/tests/test_dataset_validation.py)

---

## 1. Executive Provenance Verdict

| Attribute | Classification |
| :--- | :--- |
| **Original Source / Authorship** | **UNKNOWN** (No hospital attribution, external URL/citation, license, data-collection log, or generation script exists in the repository or git history.) |
| **Empirical Data Nature** | **SYNTHETIC / PROGRAMMATICALLY GENERATED** (Inferred from 100.00% exact deterministic formulas governing derived columns, `occupancy_percent`, `crowding_level`, `flow_pattern_type`, and non-surge `arrival_rate`.) |
| **Real-World Clinical Validation** | **NONE** — All model accuracy, MAE, RMSE, $R^2$, Silhouette, and surge metrics in this repository measure performance on this synthetic/undocumented-origin dataset, **not** prospective or retrospective hospital EHR validation. |

> **Important Note on Provenance Discipline:** Having realistic hospital column names (`available_doctors`, `severity_level`, `occupancy_percent`, `waiting_time_minutes`) does **not** establish real-world hospital origin. Because no source provenance or generator script is present in the repository, the origin of `ER_dataset.csv` is explicitly classified as **UNKNOWN**, while its internal mathematical structure provides direct empirical evidence of synthetic generation.

---

## 2. Complete Repository Dataset & Script Inventory

### 2.1 Datasets & Evaluation CSVs

| File Path | Role | Records | Size (bytes) | SHA-256 (prefix) | Status / Parity |
| :--- | :--- | :---: | :---: | :---: | :--- |
| [`ml_model/data/ER_dataset.csv`](file:///d:/Downloads/erflow_project/ml_model/data/ER_dataset.csv) | Primary ML reference dataset | 8,760 | 1,015,153 | `ab148dc24573` | LF line endings; canonical root copy |
| [`backend/artifacts/data/ER_dataset.csv`](file:///d:/Downloads/erflow_project/backend/artifacts/data/ER_dataset.csv) | Backend runtime historical buffer | 8,760 | 1,015,153 | `ab148dc24573` | Byte-for-byte identical to `ml_model/data/ER_dataset.csv` |
| `erflow_project/ml_model/data/ER_dataset.csv` & `erflow_project/backend/artifacts/data/ER_dataset.csv` | Nested legacy gitlink (`160000`) copies | 8,760 | 1,023,914 | `6c8c06dc7d95` | Identical parsed values; differs only by CRLF (`\r\n`) line endings |
| [`ml_model/deep_learning/lstm_test_results.csv`](file:///d:/Downloads/erflow_project/ml_model/deep_learning/lstm_test_results.csv) | LSTM holdout predictions + actuals (`2024-11-06 10:00` to `2024-12-29 23:00`) | 1,286 | 60,711 | `71d0490d9a16` | Byte-identical to `backend/artifacts/deep_learning/lstm_test_results.csv`; `actual_*` verified against `ER_dataset.csv` future sums |
| [`ml_model/deep_learning/lstm_test_predictions.csv`](file:///d:/Downloads/erflow_project/ml_model/deep_learning/lstm_test_predictions.csv) | LSTM holdout predictions only | 1,286 | 43,210 | — | Subset of `lstm_test_results.csv` without actuals; mirrored in `backend/artifacts/deep_learning/` |
| [`ml_model/deep_learning/er_arrival_forecast.csv`](file:///d:/Downloads/erflow_project/ml_model/deep_learning/er_arrival_forecast.csv) | Single-row exported sample forecast (`2024-12-29 23:00:00`: `12, 34, 71, 471`) | 1 | 144 | — | Mirrored in `backend/artifacts/deep_learning/` and `deep_learning_backup/` |
| [`backend/data/action_queue_store.json`](file:///d:/Downloads/erflow_project/backend/data/action_queue_store.json) | Runtime operational action queue state | — | 16,823 | — | Application state store (not an ML dataset) |
| `backend/knowledge_base/documents/*.md` | RAG clinical/operational reference markdown | 3 docs | — | — | Policy/system docs for chatbot RAG |
| [`src/dashboard/mockData.js`](file:///d:/Downloads/erflow_project/src/dashboard/mockData.js) | Frontend Demo Mode constants | — | — | — | Explicitly synthetic client-side demo data |

### 2.2 Scripts & Notebooks Inventory

| Category | Present in Repository? | Findings |
| :--- | :---: | :--- |
| **Dataset-generation scripts** | **No** | No Python/SQL/shell script generating `ER_dataset.csv` exists anywhere in the repo or git history. |
| **Training scripts / notebooks** | **No** | Comments in [`backend/utils/feature_engineering.py`](file:///d:/Downloads/erflow_project/backend/utils/feature_engineering.py) and [`ERFlow_Coding_Agent_Session.md`](file:///d:/Downloads/erflow_project/ERFlow_Coding_Agent_Session.md) reference external notebooks (`AIML_Supervised.ipynb`, `bootcampproject-lstm (1).ipynb`, `Unsupervised_Learning_Aparupa (1).ipynb`), none of which are committed in the repository or git history. |
| **Data augmentation / synthetic-data scripts** | **No** (backend) / **Yes** (Demo Mode UI) | No backend augmentation scripts exist. Frontend Demo Mode (`src/context/ERContext.jsx`, `src/dashboard/pages/PatientForecast.jsx`) contains client-side synthetic generators clearly separated from Real ML Mode. |
| **Data preprocessing code (inference)** | **Yes** | [`backend/utils/feature_engineering.py`](file:///d:/Downloads/erflow_project/backend/utils/feature_engineering.py) and [`chatbot/app/ml_service/model_adapters.py`](file:///d:/Downloads/erflow_project/chatbot/app/ml_service/model_adapters.py) reproduce feature engineering alongside serialized scalers/preprocessors. |
| **Model training metadata** | **Partial** | [`er_lstm_config.json`](file:///d:/Downloads/erflow_project/ml_model/deep_learning/er_lstm_config.json), [`cluster_profiles.json`](file:///d:/Downloads/erflow_project/ml_model/unsupervised/cluster_profiles.json), [`dbscan_params.json`](file:///d:/Downloads/erflow_project/ml_model/unsupervised/dbscan_params.json), [`ML_VALIDATION_REPORT.md`](file:///d:/Downloads/erflow_project/ml_model/ML_VALIDATION_REPORT.md), and [`ML_VALIDATION_SUMMARY.json`](file:///d:/Downloads/erflow_project/ml_model/ML_VALIDATION_SUMMARY.json). |

---

## 3. Dataset Lineage by Model

| Model | Artifact(s) | Dataset Used | Provenance Classification | Critical Lineage Findings |
| :--- | :--- | :--- | :--- | :--- |
| **XGBoost Crowding Classifier** (`crowding_model`) | `final_xgb_classifier.pkl`, `preprocessor_reg.pkl`, `label_encoder.pkl` | `ER_dataset.csv` (16 features -> `crowding_level`) | **UNKNOWN source / Synthetic structure** | Persisted artifact imputer medians match `train_test_split(..., random_state=42)` (`80.99%` overlap with chronological holdout); leak-free chronological Logistic (`95.09%`) outperforms XGBoost (`94.63%`, `XGBOOST_CROWDING_EVALUATION.md`). Target is a 100% deterministic rule over `occupancy_percent` and `waiting_time_minutes`. |
| **XGBoost Waiting-Time Regressor** (`waiting_time_model`) | `final_xgb_regressor.pkl`, `preprocessor_reg.pkl` | `ER_dataset.csv` (16 features -> `waiting_time_minutes - 43.35`) | **UNKNOWN source / Synthetic structure** | Trained on mean-centered residuals (`+43.35` offset) with `random_state=42` contamination. Leak-free clipped Linear/Ridge (`4.01` min MAE) outperforms chronological XGBoost (`4.16` MAE, `XGBOOST_WAITING_TIME_EVALUATION.md`), recovering a 5-variable synthetic linear formula + $\approx \mathcal{N}(0, 5^2)$ noise. |
| **Arrival Forecaster** (`patient_volume_model`; **Direct Ridge v2.0.0** active, LSTM deprecated) | `statistical_direct_ridge.joblib` (replaces `er_patient_arrival_lstm.keras`) | `ER_dataset.csv` (25 causal lag/harmonic features <= `t`) | **UNKNOWN source / Synthetic structure** | Deprecated LSTM suffered an `end_offset=0` vs `-1` alignment bug (`1h MAE 4.39` vs `3.39`). Replaced in production by causal `Statistical Direct Ridge v2.0.0` (`1h/3h/6h/24h MAE 3.49/6.59/9.85/29.53`) with split-conformal intervals (`FORECAST_MODEL_COMPARISON.md`, `FORECAST_UNCERTAINTY_REPORT.md`). |
| **K-Means Clustering** (`flow_pattern_model`) | `kmeans_model.joblib`, `pca_model.joblib`, `unsupervised_scaler.joblib`, `cluster_profiles.json` | `ER_dataset.csv` (all **8,760** rows, 6 features) | **UNKNOWN source / Synthetic structure** | `unsupervised_scaler.mean_` (`[18.321, 43.347, 2.9981, 57.6332, 1.2372, 1.5172]`) and `cluster_profiles.json` counts (`1509 + 3609 + 3642 = 8760`) prove K-Means + PCA were fitted on **100% of `ER_dataset.csv`**, making Silhouette (`0.2895`) in-sample. |
| **Surge Detection System** (`high_demand_model`) | `dbscan_params.json` (unused), `kmeans_model.joblib`, `unsupervised_scaler.joblib` | `ER_dataset.csv` (`is_surge` column has 67 positive rows in 15 blocks) | **UNKNOWN source / Synthetic structure (4-State Calibrated)** | No fitted DBSCAN model exists. Legacy OR logic (`dist>1.4 \| 1.3x \| occ>88%`) had `1.82%` holdout precision; replaced by Train-calibrated diurnal Z-score (`>=2.5`) + K-Means `P99.5` tail (`>=3.67`) + `occ>88%` stratified as `ELEVATED_RISK` + 2-step hysteresis (`57.14%` Test precision, `100%` recall, `SURGE_DETECTION_EVALUATION.md`). |

---

## 4. Schema, Integrity, Missingness & Date Coverage (`ER_dataset.csv`)

- **Number of records:** `8,760`
- **Number of columns:** `22`
- **Missing values:** `0` nulls across all 22 columns; `0` infinite values across numeric columns.
- **Duplicate records:** `0` exact duplicate rows; `0` duplicate `timestamp` values.
- **Date coverage:** `2024-01-01 00:00:00` to `2024-12-30 23:00:00`
  - Strictly monotonically increasing with `8,759` consecutive `1-hour` intervals (`0` gaps).
  - Note: `2024-12-31` (24 hours) is absent because `8,760 = 365 × 24` hours, whereas 2024 was a 366-day leap year — a characteristic artifact of generating `periods=8760, freq='h'` from `2024-01-01`.

### 4.1 Column Schema, Data Types & Summary Statistics

| # | Column | Dtype | Nulls | Min | Max | Mean | Std | Role / Derivation |
|---:|---|---|---:|---:|---:|---:|---:|---|
| 1 | `timestamp` | `str` | 0 | `2024-01-01 00:00:00` | `2024-12-30 23:00:00` | — | — | Hourly index (excluded from models) |
| 2 | `hour_of_day` | `int64` | 0 | 0 | 23 | 11.5000 | 6.9226 | Exact `timestamp.hour` |
| 3 | `day_of_week` | `int64` | 0 | 0 | 6 | 2.9918 | 2.0035 | Exact `timestamp.dayofweek` (0=Mon) |
| 4 | `is_weekend` | `int64` | 0 | 0 | 1 | 0.2849 | 0.4514 | Exact `day_of_week >= 5` |
| 5 | `month` | `int64` | 0 | 1 | 12 | 6.4986 | 3.4442 | Exact `timestamp.month` |
| 6 | `season` | `str` | 0 | — | — | — | — | Exact mapping from `month` (`Spring`: 2208, `Summer`: 2208, `Fall`: 2184, `Winter`: 2160) |
| 7 | `arrival_rate_base` | `int64` | 0 | 3 | 44 | 18.1248 | 8.4536 | Base synthetic arrival rate (excluded from models) |
| 8 | `is_surge` | `int64` | 0 | 0 | 1 | 0.0076 | 0.0871 | Surge flag (67 rows across 15 episodes) |
| 9 | `arrival_rate` | `int64` | 0 | 3 | 96 | 18.3210 | 8.9378 | Equals `arrival_rate_base` when `is_surge==0` |
| 10 | `available_doctors` | `int64` | 0 | 1 | 6 | 3.3648 | 1.5730 | Supervised input |
| 11 | `available_nurses` | `int64` | 0 | 2 | 9 | 5.4991 | 2.0729 | Supervised input |
| 12 | `available_beds` | `int64` | 0 | 5 | 19 | 12.0580 | 4.2697 | Supervised input |
| 13 | `patients_waiting` | `int64` | 0 | 0 | 97 | 13.9495 | 9.6769 | Supervised input |
| 14 | `severity_level` | `int64` | 0 | 1 | 5 | 2.9981 | 1.4106 | Near-uniform `{1..5}` (`1732..1782` each) |
| 15 | `occupancy_percent` | `int64` | 0 | 0 | 100 | 57.6332 | 32.8561 | Exact `int(min(100, patients_waiting/(available_beds+10)*100))` |
| 16 | `waiting_time_minutes` | `int64` | 0 | 5 | 240 | 43.3470 | 30.1650 | **Supervised regression target** & unsupervised input |
| 17 | `crowding_level` | `str` | 0 | — | — | — | — | **Supervised classification target** |
| 18 | `patients_per_bed` | `float64` | 0 | 0.0 | 11.5 | 1.2372 | 1.0474 | Exact `patients_waiting / (available_beds + 1)` |
| 19 | `staff_total` | `int64` | 0 | 3 | 15 | 8.8639 | 3.0620 | Exact `available_doctors + available_nurses` |
| 20 | `patients_per_staff` | `float64` | 0 | 0.0 | 19.0 | 1.5172 | 1.2297 | Exact `patients_waiting / (staff_total + 1)` |
| 21 | `time_period` | `str` | 0 | — | — | — | — | Exact mapping from `hour_of_day` (`Night`: 2920, `Morning`: 2190, `Afternoon`: 2190, `Evening`: 1460) |
| 22 | `flow_pattern_type` | `str` | 0 | — | — | — | — | Rule-based regime label (unused by K-Means) |

---

## 5. Target Distributions

- **`waiting_time_minutes`** (continuous integer, clipped to `[5, 240]`):
  - Mean: `43.35 min`, Std: `30.17 min`
  - Quantiles: Min `5.0`, 5% `5.0` (`749` rows clipped at 5), 25% `21.0`, Median `38.0`, 75% `59.0`, 95% `101.0`, Max `240.0` (`7` rows clipped at 240).
- **`crowding_level`** (4 classes):
  - `Critical`: `3,083` (`35.19%`)
  - `High`: `2,241` (`25.58%`)
  - `Moderate`: `1,923` (`21.95%`)
  - `Low`: `1,513` (`17.27%`)
- **`is_surge`** (binary flag):
  - `0` (Normal): `8,693` (`99.24%`), `arrival_rate` range `[3, 44]`
  - `1` (Surge): `67` (`0.76%`), `arrival_rate` range `[5, 96]` across 15 contiguous 3–6 hour episodes (`20` surge rows in the last 1,752-row test split).
- **`flow_pattern_type`** (3 classes, not used by K-Means model):
  - `Peak Demand`: `4,212` (`48.08%`)
  - `Busy Period`: `2,911` (`33.23%`)
  - `Normal Period`: `1,637` (`18.69%`)

---

## 6. Feature-Target Relationships & Target Leakage Audit

### 6.1 How Targets & Key Columns Are Generated (Empirical Reconstruction)

1. **`waiting_time_minutes`**:
   - Pearson correlations with `waiting_time_minutes`: `patients_waiting` (`0.9554`), `arrival_rate` (`0.8785`), `patients_per_staff` (`0.8679`), `arrival_rate_base` (`0.8322`), `occupancy_percent` (`0.8192`), `patients_per_bed` (`0.7895`), `hour_of_day` (`0.6196`).
   - On the `8,004` unclipped rows (`5 < waiting_time_minutes < 240`), ordinary least squares recovers:
     $$\text{wait} \approx 2.5\,\text{patients\_waiting} - 3.0\,\text{available\_doctors} - 1.5\,\text{available\_nurses} + 4.0\,\text{severity\_level} + 0.8\,\text{arrival\_rate}$$
     with residual mean `-0.31` and standard deviation `5.03` min (unclipped OLS $R^2 = 0.9691$, MAE = `3.98` min; overall OLS $R^2 = 0.9671$, MAE = `4.23` min).
   - **Leakage Assessment:** `waiting_time_minutes` itself is **excluded** from the 16 supervised features in `preprocessor_reg.pkl`. However, its high apparent XGBoost $R^2$ (`0.9788`) reflects the model fitting a deterministic linear equation with $\approx 5$ min Gaussian noise rather than real-world clinical complexity.

2. **`crowding_level`**:
   - **100.00% (`8,760 / 8,760`) exact deterministic match** with the linear composite:
     $$\text{crowding\_score} = 0.6 \times \text{occupancy\_percent} + 0.4 \times \text{waiting\_time\_minutes}$$
     - `Low`: `< 20` | `Moderate`: `[20, 40)` | `High`: `[40, 65)` | `Critical`: `>= 65`
   - **Leakage / Proxy Risk (HIGH):** Although `waiting_time_minutes` is excluded from `crowding_model` inputs, `occupancy_percent` (60% of the defining formula, and itself `int(min(100, patients_waiting/(available_beds+10)*100))` for `8,760 / 8,760` rows) AND `patients_waiting` (which correlates `r = 0.9554` with `waiting_time_minutes`) AND `patients_per_staff` (`r = 0.8679`) are all direct inputs. Feature ablation ([`ml_model/TARGET_LEAKAGE_AUDIT.md`](file:///d:/Downloads/erflow_project/ml_model/TARGET_LEAKAGE_AUDIT.md)) confirms that removing concurrent queue/occupancy proxies + `arrival_rate` collapses crowding macro F1 from `0.9405` to `0.6102` and triples wait-time MAE (`4.16 → 12.23` min).

3. **`is_surge` & Surge Detection**:
   - In `ER_dataset.csv`, `arrival_rate == arrival_rate_base` identically on all `8,693` non-surge rows; on the `67` surge rows, `arrival_rate` is `1.67x–2.60x` `arrival_rate_base` (`+2` to `+57` pts/hr).
   - `is_surge` and `arrival_rate_base` are **excluded** from model inputs by automated guardrails (`assert_no_forbidden_leakage_features`).
   - **Resolved Surge Detector Precision Issue:** Whereas legacy Phase 1 OR logic yielded `1.82%` precision (`1,080` Test false positives), the reassessed 4-state detector (Train diurnal Z-score `>= 2.5` + K-Means `P99.5` `>= 3.67`, `occ > 88%` stratified as `ELEVATED_RISK` + 2-step hysteresis) achieves **`57.14%` Test precision** (`15` FPs, **`100%` recall**, `0.0h` delay, [`ml_model/SURGE_DETECTION_EVALUATION.md`](file:///d:/Downloads/erflow_project/ml_model/SURGE_DETECTION_EVALUATION.md)).

4. **`flow_pattern_type` vs K-Means Clustering**:
   - `flow_pattern_type` in `ER_dataset.csv` is **100.00% (`8,760 / 8,760`)** determined by:
     - `Normal Period`: `occupancy_percent < 25` and `waiting_time_minutes < 30`
     - `Busy Period`: not Normal and `occupancy_percent < 60` and `waiting_time_minutes < 70`
     - `Peak Demand`: `occupancy_percent >= 60` or `waiting_time_minutes >= 70`
   - K-Means (`flow_pattern_model`) does not use `flow_pattern_type`; it clusters on 6 features including `waiting_time_minutes`. At inference time, when `waiting_time_minutes` is omitted (`HospitalState` default `None`), `unsupervised_service.py` feeds the **predicted** `waiting_time_minutes` from `waiting_time_model` into K-Means and `detect_surge` (cascaded model-on-model dependency).

5. **Feature Engineering Check (`backend/utils/feature_engineering.py`)**:
   - `engineer_supervised_features()` computes `is_weekend`, `season`, `time_period`, `patients_per_bed`, `staff_total`, and `patients_per_staff` from current-timestamp inputs only (no future-row leakage). However, `patients_per_bed` (`patients_waiting / (available_beds + 1)`) and `patients_per_staff` (`patients_waiting / (staff_total + 1)`) are deterministic nonlinear transforms of features already in the vector, duplicating signal used in `waiting_time_minutes` and `crowding_level`.
   - `build_lstm_feature_row()` uses causal lags (`lag_1..168`) and rolling windows (`3h, 6h, 24h`) plus cyclical `sin/cos` time encodings — no future leakage (`lstm_test_results.csv` targets verified against future `ER_dataset.csv` sums).

6. **Drift Monitoring Baseline Mismatch (`backend/services/monitoring_service.py`)**:
   - `REFERENCE_DISTRIBUTIONS` hardcodes `arrival_rate` mean `25.0` (std `10.0`), `occupancy_percent` mean `70.0` (std `15.0`), and `patients_waiting` mean `20.0` (std `12.0`), which differ substantially from the actual `ER_dataset.csv` distribution (`18.32 ± 8.94`, `57.63 ± 32.86`, `13.95 ± 9.68`).

---

## 7. Limitations & Recommendations

1. **Do Not Present Metrics as Real-World Clinical Performance:** All model metrics must be labeled as **synthetic/undocumented-origin dataset evaluations**, not clinical validation. Prospective validation on real hospital EHR operational logs is required before any clinical or operational deployment. See [`ml_model/TARGET_LEAKAGE_AUDIT.md`](file:///d:/Downloads/erflow_project/ml_model/TARGET_LEAKAGE_AUDIT.md) for the full feature-level matrix and proxy ablations.
2. **Preserve Auditability & Automated Leakage Guardrails:** Re-run `python -m backend.utils.dataset_audit --validate` and `python -m backend.utils.leakage_audit` whenever datasets are replaced or updated, and enforce `assert_no_forbidden_leakage_features` in all training pipelines.
3. **Retain Calibrated 4-State Surge Governance:** Keep occupancy `> 88%` isolated to `ELEVATED_RISK` capacity warnings rather than `is_surge` triggers, and replace synthetic calibration baselines with facility-specific triage arrival history before production clinical deployment.
4. **Decouple Cascaded Inference & Clean Stale Artifacts:** Document or remove unused `dbscan_params.json` / `deep_learning_backup/` if no longer needed, and recalibrate `monitoring_service.py` `REFERENCE_DISTRIBUTIONS` to match real facility distributions.
