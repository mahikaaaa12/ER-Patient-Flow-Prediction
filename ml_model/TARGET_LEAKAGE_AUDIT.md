# ERFlow Target-Generation & Data-Leakage Audit Report

**Audit Pipeline**: [`backend/utils/leakage_audit.py`](file:///d:/Downloads/erflow_project/backend/utils/leakage_audit.py)  
**Machine-Readable Audit**: [`ml_model/supervised/target_leakage_audit.json`](file:///d:/Downloads/erflow_project/ml_model/supervised/target_leakage_audit.json)  
**Primary Dataset Audited**: [`ml_model/data/ER_dataset.csv`](file:///d:/Downloads/erflow_project/ml_model/data/ER_dataset.csv) (`8,760` hourly rows × `22` columns; `sha256: ab148dc24573e40b01513eb9adac50ac45ec189933404fe06bfc5f2883d34fbc`)

> **Clinical & Epistemic Limitation Warning**: Neither dataset-generation scripts nor external training notebooks (`AIML_Supervised.ipynb`, `bootcampproject-lstm (1).ipynb`, `Unsupervised_Learning_Aparupa (1).ipynb`) exist in this repository. All target-generation equations reported below are **empirical mathematical reconstructions** observed directly in `ER_dataset.csv`, **not** verified hospital EHR documentation. Because the dataset exhibits deterministic synthetic rules and unknown provenance, **offline model performance cannot be interpreted as evidence of real-world clinical predictive validity.**

---

## 1. Complete Dataset, Buffer & Artifact Inventory

| Artifact / Dataset | Role | Records | Location |
| :--- | :--- | :---: | :--- |
| Primary Hourly Dataset | Training, validation, holdout, & REAL-mode fallback buffer parity check | `8,760` | [`ml_model/data/ER_dataset.csv`](file:///d:/Downloads/erflow_project/ml_model/data/ER_dataset.csv) & `backend/artifacts/data/ER_dataset.csv` |
| Supervised Model Bundle | XGBoost Classifier (`crowding_level`), Regressor (`waiting_time_minutes`), `preprocessor_reg.pkl`, `label_encoder.pkl` | `7,008` train | `ml_model/supervised/` & `backend/artifacts/supervised/` |
| Direct Ridge Forecaster (`v2.0.0`) | Active production 1h/3h/6h/24h arrival forecaster + conformal residuals | `8,760` seq | `ml_model/deep_learning/statistical_direct_ridge.joblib` & `backend/artifacts/deep_learning/` |
| Deprecated 2-Layer LSTM & Audit CSVs | Legacy Keras forecaster & frozen `1,286`-window comparison CSVs | `1,286` | `ml_model/deep_learning/lstm_test_results.csv` |
| Unsupervised K-Means + PCA | Clusterer (`3` regimes), PCA (`2D`), scaler, profiles, unused `dbscan_params.json` | `8,760` | `ml_model/unsupervised/` & `backend/artifacts/unsupervised/` |
| Action Queue Stores | Operational action persistence (not ML training data) | — | `backend/data/erflow_action_queue.db` & `action_queue_store.json` |
| Evaluation Reports (JSON) | Chronological benchmark JSONs (Forecasting, Uncertainty, Supervised, Surge, Leakage) | — | `ml_model/{deep_learning,supervised,unsupervised}/*.json` |

---

## 2. Target Variables & Empirical Target-Generation Audit

| Model (`monitoring_key`) | Target Variable | Observed Structure in `ER_dataset.csv` | Source Generator Script Available? |
| :--- | :--- | :--- | :---: |
| **Waiting-Time Regressor** (`waiting_time_model`) | `waiting_time_minutes` (`[5, 240]` clipped; `749` rows at `5`, `7` at `240`) | OLS on `8,004` unclipped rows recovers `~2.5 * patients_waiting - 3.0 * available_doctors - 1.5 * available_nurses + 4.0 * severity_level + 0.8 * arrival_rate + N(0, 5)` (`R² = 0.9691`). Persisted artifact predicts `y - 43.35` centered residuals. | **No** (empirical OLS reconstruction) |
| **Crowding Classifier** (`crowding_model`) | `crowding_level` (`Low`, `Moderate`, `High`, `Critical`) | **100.00% (`8,760 / 8,760`) exact deterministic match** to `0.6 * occupancy_percent + 0.4 * waiting_time_minutes` (`<20 Low`, `[20,40) Mod`, `[40,65) High`, `>=65 Crit`). | **No** (100% deterministic match) |
| **Hybrid Surge Detector** (`high_demand_model`) | `is_surge` (`67 / 8,760` = `0.765%`; `15` contiguous `3–6h` episodes) | On all `8,693` normal rows, `arrival_rate == arrival_rate_base` (`100.00%`). On surge rows, exogenous shock factor `1.67×–2.60×` (median `2.43×`) scales `arrival_rate_base`. | **No** (empirical match) |
| **Flow Pattern Clusterer** (`flow_pattern_model`) | Unsupervised `K-Means (k=3)` (CSV column `flow_pattern_type` unused) | CSV `flow_pattern_type` matches deterministic rules over `occupancy_percent` & `waiting_time_minutes` (`100.00%`). K-Means clusters on 6 scaled features. | Yes (inference code; training script absent) |
| **Arrival Forecaster** (`patient_volume_model`) | Cumulative future arrivals `sum_{k=1..H} arrival_rate[t+k]` (`H in {1,3,6,24}`) | Verified strictly causal future sums against `lstm_test_results.csv` (`end_offset=0` enforced in Ridge `v2.0.0`). | Yes (`forecasting_models.py`) |
| **Derived Occupancy Rate** | `occupancy_percent` (feature input) | **100.00% (`8,760 / 8,760`) exact deterministic match** to `int(clip(floor(patients_waiting / (available_beds + 10) * 100), 0, 100))`. | **No** (100% deterministic match) |

---

## 3. Feature Provenance & Leakage Classification Matrix

Legend: **A** = Legitimate predictive input | **B** = Target proxy / formula component | **C** = Direct target or unobservable oracle leakage (must exclude) | **D** = Post-outcome / cascaded model dependency | **E** = Unknown dataset origin (applies globally to CSV generators).

| # | Column | Classification | Origin / Formula | Available at Inference? | Leakage & Proxy Assessment |
|---:|---|---|---|---|---|
| 1 | `timestamp` | **A** (Index) | Hourly synthetic grid | Yes | Excluded from ML vectors; defines temporal splits. |
| 2–7 | `hour_of_day`, `day_of_week`, `is_weekend`, `month`, `season`, `time_period` | **A** (Calendar) | Exact calendar functions of `timestamp` | Yes (`HospitalState`) | Legitimate pre-event calendar predictors. |
| 8–11 | `available_doctors`, `available_nurses`, `available_beds`, `staff_total` | **A / E** (Roster) | Shift supply counts (`staff_total = docs + nurses`) | Yes (`HospitalState`) | Legitimate operational capacity inputs; origin of raw shift distributions is unknown (**E**). |
| 12 | `severity_level` | **A / E** (Triage) | Uniform `{1..5}` synthetic acuity | Yes (`HospitalState`) | Available triage metric; feeds synthetic wait equation (`+4.0×`). |
| 13 | `arrival_rate` | **A** (Telemetry) | `arrival_rate_base * shock` | Yes (`HospitalState`) | Legitimate observed demand velocity (`<= t`). |
| 14 | **`patients_waiting`** | **B / E** (High Proxy) | Unknown queue generator | Yes (Concurrent Snapshot) | **CONFIRMED PROXY**: `r = 0.9554` with `waiting_time_minutes`, `100%` drives `occupancy_percent`. |
| 15 | **`occupancy_percent`** | **B** (Formula Component) | `int(floor(min(100, pw/(beds+10)*100)))` | Yes (`HospitalState`) | **CONFIRMED COMPONENT LEAK**: Directly supplies `60%` of the deterministic `crowding_level` label formula. |
| 16–17 | **`patients_per_bed`**, **`patients_per_staff`** | **B** (Derived Proxy) | `pw/(beds+1)`, `pw/(staff_total+1)` | Yes (Derived) | Collinear nonlinear transforms of concurrent queue state (`r = 0.8679` for `patients_per_staff`). |
| 18 | `waiting_time_minutes` | **C** (Supervised Target) / **D** (Cascaded) | 5-var linear + noise `[5,240]` | Optional (`None` -> XGB predicted) | Excluded from supervised inputs; **cascaded prediction leakage/amplification risk** into K-Means & Surge distance when omitted. |
| 19 | `crowding_level` | **C** (Direct Target) | `0.6*occ + 0.4*wait` | No | Target for `crowding_model`; blocked by `FORBIDDEN_BY_PIPELINE`. |
| 20 | `is_surge` | **C** (Direct Target) | 15 synthetic episodes | No | Target for surge detection; blocked by `FORBIDDEN_BY_PIPELINE`. |
| 21 | **`arrival_rate_base`** | **C** (Oracle Leak) | Base demand pre-shock | **NO (Unobservable)** | **CONFIRMED ORACLE LEAK**: `100%` identical to `arrival_rate` iff `is_surge==0`. Strictly forbidden. |
| 22 | `flow_pattern_type` | **C** (Synthetic Label) | Deterministic `(occ, wait)` | No | Unused by K-Means; blocked by `FORBIDDEN_BY_PIPELINE`. |
| 23–47 | `RIDGE_FEATURE_NAMES_168H` (`lag_0..167`, rolling, cyclical) | **A** (Causal History) | Derived strictly from `[t-167 .. t]` | Yes (`HistoryProvider <= t`) | Confirmed causal (`end_offset=0`), invariant when future rows (`> t`) are corrupted. |

---

## 4. Confirmed vs Potential Leakage Findings

### Confirmed Leakage Findings
1. **Saved Supervised Artifact Random-Split Contamination (`random_state=42`)**: Imputer medians in `ml_model/supervised/preprocessor_reg.pkl` match `train_test_split(..., test_size=0.2, random_state=42)` to **`0.0000`** max difference (`1,419 / 1,752` = **`80.99%`** of chronological holdout rows leaked into saved XGBoost training).
2. **Saved Unsupervised Artifact In-Sample Fitting**: `unsupervised_scaler.joblib`, `kmeans_model.joblib`, and `pca_model.joblib` were fitted on **all `8,760` rows** (`cluster_profiles.json` sums to `8,760`).
3. **Deterministic Formula Component Overlap (`crowding_level` & `occupancy_percent`)**: Production inputs include both `occupancy_percent` (`60%` of the label equation) and `patients_waiting` (driving `waiting_time_minutes` `r = 0.9554` AND `100%` of `occupancy_percent`).
4. **Legacy Production LSTM End-Offset Mismatch**: Deprecated runtime inference passed unshifted windows (`end_offset=0`) to weights trained on `end_offset=-1`, inflating MAE from `3.39` to `4.39` (resolved by replacing production forecasting with `Statistical Direct Ridge v2.0.0`).
5. **Hardcoded Monitoring Reference Mismatch**: `monitoring_service.py` `REFERENCE_DISTRIBUTIONS` (`arrival_rate 25±10`, `occ 70±15`, `wait_pts 20±12`) differ from dataset empirical distributions (`18.32±8.94`, `57.63±32.86`, `13.95±9.68`), distorting input drift Z-scores.

### Potential / Structural Operational Risks
1. **Cascaded Model-on-Model Error**: When `HospitalState.waiting_time_minutes` is omitted (`None`), `unsupervised_service.py` predicts `waiting_time_minutes` using `waiting_time_model` and injects it into K-Means and Surge distance calculations.
2. **Simultaneous Snapshot Semantics (`patients_waiting` & `occupancy_percent`)**: Although entered simultaneously at live triage UI inference, these features describe **current department congestion**, NOT future arrival shifts if operators wish to forecast risk before queues materialize.

---

## 5. Chronological Feature Ablation Experiments (`Train+Val 0..7007` → `Final Test 7008..8759`)

Removing proxy features stepwise demonstrates that near-perfect synthetic performance depends almost entirely on concurrent queue proxies and `arrival_rate` rather than pre-arrival calendar or shift staffing signals:

![Leakage & Proxy Ablation Comparison](charts/leakage_ablation_comparison.png)

### 5.1 Crowding Classifier Ablation (`Macro F1` / `Accuracy`)

| Feature Subset (`Count`) | Logistic `Macro F1` | Logistic `Acc` | XGBoost `Macro F1` | XGBoost `Acc` | Finding |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **All 16 Current Features** (`16`) | `0.9451` | `0.9509` | `0.9405` | `0.9463` | High score via formula proxies (`occ` + `patients_waiting`). |
| **No `occupancy_percent`** (`15`) | `0.9439` | `0.9509` | `0.9424` | `0.9486` | **Unchanged** because `patients_waiting` + `available_beds` deterministically reconstruct `occupancy_percent`. |
| **No Queue / Occupancy Proxies** (`12`) | `0.8543` | `0.8687` | `0.8393` | `0.8516` | `-9.1%` to `-10.1%` F1 drop once queue counts & derived ratios are removed. |
| **Roster + Acuity + Calendar Only** (`11`, no `arrival_rate`) | `0.5934` | `0.6267` | **`0.6102`** | **`0.6301`** | **Sharp collapse (`-33` F1 pts)** without contemporaneous arrival/queue signals. |
| **Calendar Only** (`6`, pre-shift) | `0.5540` | `0.5771` | `0.5402` | `0.5519` | Only weak diurnal/seasonal baseline signal remains. |

### 5.2 Waiting-Time Regressor Ablation (`Clipped [5, 240]`)

| Feature Subset (`Count`) | Linear `MAE` | Linear `R²` | XGBoost `MAE` | XGBoost `R²` | Finding |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **All 16 Current Features** (`16`) | `4.006` | `0.9760` | `4.161` | `0.9741` | Fits 5-variable synthetic formula + `N(0,5)` noise. |
| **No `occupancy_percent`** (`15`) | `4.019` | `0.9757` | `4.122` | `0.9746` | Negligible change (`patients_waiting` dominates `0.9554` corr). |
| **No Queue / Occupancy Proxies** (`12`) | `5.050` | `0.9536` | `5.217` | `0.9538` | `arrival_rate` strongly proxies `patients_waiting` in hourly synthetic blocks. |
| **Roster + Acuity + Calendar Only** (`11`, no `arrival_rate`) | `13.444` | `0.6117` | **`12.227`** | **`0.6598`** | **MAE triples (`4.16 → 12.23` min)**; `R²` drops from `0.974` to `0.660`. |
| **Calendar Only** (`6`) | `15.835` | `0.5286` | `14.465` | `0.5777` | Diurnal prior alone leaves `>14` min MAE. |

---

## 6. Training-Inference Parity & Automated Leakage Guardrails

1. **Automated Pipeline Guard (`assert_no_forbidden_leakage_features`)**: Enforces exclusion of target columns, `arrival_rate_base`, `timestamp`, future/target column prefixes (`target_*`, `future_*`, `lead_*`, `oracle_*`, `*_base`), and optional strict proxy blocking across `crowding_classifier`, `waiting_time_regressor`, `surge_detector`, `flow_pattern_clusterer`, and `arrival_forecaster`.
2. **Runtime Schema Parity**: Verified `100%` exact alignment between serialized artifacts (`preprocessor_reg.pkl`, `unsupervised_scaler.joblib`, `statistical_direct_ridge.joblib`) and inference feature builders (`SUPERVISED_FEATURE_COLUMNS`, `UNSUPERVISED_FEATURE_COLUMNS`, `RIDGE_FEATURE_NAMES_168H`), with zero features missing from `HospitalState` / `HistoryProvider <= t`.
3. **Regression Suite**: [`backend/tests/test_target_leakage_audit.py`](file:///d:/Downloads/erflow_project/backend/tests/test_target_leakage_audit.py) runs automated leakage-blocking, parity, deterministic invariant, and ablation drop assertions.

```powershell
python -m backend.utils.leakage_audit --json-out ml_model/supervised/target_leakage_audit.json
pytest backend/tests/test_target_leakage_audit.py backend/tests/test_dataset_validation.py -v
```
