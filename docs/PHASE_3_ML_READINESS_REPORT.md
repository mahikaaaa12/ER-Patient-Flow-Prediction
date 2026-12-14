# ERFlow Phase 3 ML Readiness & Technical Audit Report

**Audit Date:** 2026-12-09  
**Auditor Role:** Senior ML Engineering Lead  
**Scope:** Independent verification across all 8 Phase 3 ML reliability pillars, production serving boundaries, runtime verification, and test suites (preserving verified Phase 1 & Phase 2 safeguards)  
**Primary Dataset Audited:** [`ml_model/data/ER_dataset.csv`](file:///d:/Downloads/erflow_project/ml_model/data/ER_dataset.csv) (`8,760` contiguous hourly records × `22` columns, `2024-01-01 00:00:00` → `2024-12-30 23:00:00`, SHA-256 `ab148dc24573e40b01513eb9adac50ac45ec189933404fe06bfc5f2883d34fbc`)  
**Dataset Provenance Status:** `UNKNOWN / Empirically Synthetic (Not real-world EHR data)`  

> **Final Readiness Recommendation:** **`READY WITH DOCUMENTED LIMITATIONS`**  
> Core architectural separation, leak-free time-series evaluation, production arrival forecasting replacement (`Statistical Direct Ridge v2.0.0` + normalized split-conformal intervals), 4-state hysteresis surge detection (`1.82%` → `57.14%` test precision, `100%` recall), immutable experiment tracking, and artifact SHA-256 verification are **operational and verified**. However, **clinical validity is NOT established** (`ER_dataset.csv` is synthetic), legacy persisted supervised/unsupervised `.pkl`/`.joblib` artifacts remain awaiting scheduled chronological re-signing/replacement, and input drift monitoring still relies on hardcoded `REFERENCE_DISTRIBUTIONS` mismatched against empirical dataset distributions.

---

## 1. Executive Summary

Independent execution of all offline test suites (**216 backend tests**, **181 chatbot tests**, **50 frontend tests**, production `vite build`), environment/manifest verification (`24/24` SHA-256 checksums, `0` dependency conflicts, `0` ML loading warnings), and all six Phase 3 evaluation CLIs confirms substantial engineering and methodological progress over Phase 1:

- **Critical Forecasting Failure Resolved:** The production 2-layer LSTM (`v1.0.0`, `end_offset=0` mismatch yielding `4.41` MAE at `1h` and `-29.26` 24h underprediction bias) has been cleanly deprecated and replaced in production inference across backend, API, UI, and chatbot by **`Statistical Direct Ridge Forecaster (v2.0.0)`** (`1h MAE = 3.49`, `24h MAE = 29.53` on untouched holdout `N=1,236`), augmented with calibrated out-of-sample split-conformal uncertainty intervals.
- **Critical Surge False-Alarm Failure Resolved:** Legacy hybrid OR surge detection (`1.82%` test precision, `1,080` FPs) was traced to below-median K-Means cutoff (`1.4 < 1.4707`), flat diurnal baseline, and unstratified occupancy `>88%`. Train-only `(hour_of_day, is_weekend)` Z-scores (`Z >= 2.5`), Train `P99.5` cluster cutoff (`3.67`), and a 4-state hysteresis tracker lifted test precision to **`57.14%`** (`15` FPs, `100.0%` recall across all `5/5` episodes, `0.0h` delay) under a single authoritative `/api/surge/policy`.
- **Remaining Operational & Scientific Blockers Preventing Unconditional `PASS`:** Three areas are classified **`PARTIAL`**:
  1. **Target Leakage (`PARTIAL`):** Guardrails, ablation audits, and causal forecasting features are in place, but persisted production supervised artifacts (`final_xgb_classifier.pkl`, `final_xgb_regressor.pkl`, `preprocessor_reg.pkl`) were still trained on `random_state=42` splits (`80.99%` chronological test overlap) over synthetic deterministic proxy formulas, and `kmeans_model.joblib` was fitted on all `8,760` rows.
  2. **XGBoost (`PARTIAL`):** Chronological baseline evaluations proved simpler models match or beat XGBoost (`Logistic Regression 95.09%` vs `XGBoost 94.63%`; `Clipped OLS 4.006 min MAE` vs `XGBoost 4.161 min`), generating `RETAIN_WITH_LIMITATIONS` (crowding) and `REPLACE_RECOMMENDED` (wait time) decisions—yet actual `.pkl` bundle replacement awaits the next signed release.
  3. **Drift Monitoring (`PARTIAL`):** Telemetry counters, latency/queue monitoring, surge outcome tracking, and passive alerts work cleanly without triggering unsafe automatic retraining, but `backend/services/monitoring_service.py` hardcodes mismatched `REFERENCE_DISTRIBUTIONS` (`arrival_rate 25±10` vs empirical `18.32±8.94`), lacks ground-truth error tracking for non-surge models, and lacks unit tests covering `>3.0 SD` drift alerts.

---

## 2. Task-by-Task Audit Verdict

| # | Phase 3 Pillar | Verdict | Summary Evidence & Rationale |
| :---: | :--- | :---: | :--- |
| **1** | **Time-Series Validation** | **`PASS`** | Strict 4-way chronological splits (`Train`, `Validation`, `Calibration`, `Final Test`) with `24h` purge gaps, pre-test expanding (`5` folds) & rolling (`6` folds) walk-forward CV, continuity checks, causal slicing, and automated leakage tests (`time_series_validation.py`). (`7d`/`30d` recursive rollouts remain benchmark-unvalidated.) |
| **2** | **Target Leakage** | **`PARTIAL`** | Empirical target formulas, 22-column provenance matrix, stepwise ablation experiments, training-inference parity checks, and `assert_no_forbidden_leakage_features` implemented. Classified `PARTIAL` because persisted production `.pkl` supervised models remain `random_state=42` (`80.99%` overlap) over synthetic proxy inputs (`patients_waiting`, `occupancy_percent`), `K-Means` is in-sample (`8,760`), and `unsupervised_service` still cascades imputed wait times when omitted. |
| **3** | **Forecasting** | **`PASS`** | Reproducible untouched holdout comparison (`N=1,236`) across 10 strategies verified `end_offset=0` mismatch (`+1.00` to `+4.48` MAE penalty) and justified deprecating LSTM `v1.0.0` in favor of `Statistical Direct Ridge v2.0.0` behind `DeepLearningService`, `/api/forecast/arrivals`, UI, and chatbot `PatientVolumeModelAdapter`. |
| **4** | **Uncertainty Intervals** | **`PASS`** | Strictly unseen `Calibration` split (`rows 6660..7475`, `N=816`), verified volume heteroscedasticity (`Levene p = 8.11e-14`), normalized split conformal evaluated at `80%/90%/95%` (`90%` default: `95.2%–96.4%` empirical overall, `88.1%–92.8%` surges), zero lower-bound transparency, explicit `DEMO`/`7d`/`30d` unavailability, and `PatientForecast.jsx` ribbon/badge UI. |
| **5** | **XGBoost** | **`PARTIAL`** | Identical chronological benchmarks (`N=1,752`) vs dummies, rule baseline, decision trees, Logistic Regression, Linear Regression, and Ridge Regression, plus class imbalance and calibration analysis. Classified `PARTIAL` because the recommended replacement of `final_xgb_regressor.pkl` (`+43.35` offset, `random_state=42`) with clipped OLS/Ridge or uncontaminated chronological models has not yet been executed into signed production artifacts. |
| **6** | **Surge Detection** | **`PASS`** | Legacy `1.82%` precision reproduced; Train-fitted diurnal Z-score (`Z >= 2.5`) + `P99.5` K-Means (`3.67`) + 4-state hysteresis raised holdout precision to `57.14%` (`15` FPs vs `1,080`), `100.0%` recall (`5/5` episodes, `0.0h` delay), and synced `/api/surge/policy` across backend/chatbot/UI with outcome FP/FN monitoring. Synthetic nocturnal target limitations documented. |
| **7** | **Drift Monitoring** | **`PARTIAL`** | Latency/error tracking, queue overload alerts, `surge_operational_metrics` (FP/FN/precision/recall/delay), UI telemetry view, and strict absence of unsafe auto-retraining are verified. Classified `PARTIAL` due to hardcoded mismatched `REFERENCE_DISTRIBUTIONS`, absent non-surge ground-truth error decay tracking, volatile in-memory state, and minimal drift test coverage (`2` basic tests). |
| **8** | **Model Evaluation Reports** | **`PASS`** | Pydantic-validated `ModelEvaluationReport` schema, immutable UUID-suffixed JSON + Markdown history in `ml_model/experiments/` (`7` versioned records), compatible baseline-window checks, 5-stage governance state machine (`InvalidPromotionError`), CLI auto-recording hooks, and `ARTIFACT_MANIFEST.json` v2.0.0 linkage (`24/24` checksums passing). |

**Scorecard Summary:** `5 PASS` · `3 PARTIAL` · `0 FAIL` · `0 NOT VERIFIED`

---

## 3. Files Modified & Created

### Core ML Evaluation, Leakage & Governance Modules (`backend/utils/`)
- [`time_series_validation.py`](file:///d:/Downloads/erflow_project/backend/utils/time_series_validation.py) — Causal 4-way chronological splitting with purge gaps, walk-forward CV, seasonal/persistence baselines, segmented metrics.
- [`forecasting_models.py`](file:///d:/Downloads/erflow_project/backend/utils/forecasting_models.py) — Causal `168h` feature builder (`RIDGE_FEATURE_NAMES_168H`), `Statistical Direct Ridge v2.0.0` training/inference/rollout helpers, seasonal baselines.
- [`forecast_model_comparison.py`](file:///d:/Downloads/erflow_project/backend/utils/forecast_model_comparison.py) — Multi-model holdout benchmarking CLI, `end_offset=0` forensics, chart generation, auto experiment logging.
- [`forecast_uncertainty.py`](file:///d:/Downloads/erflow_project/backend/utils/forecast_uncertainty.py) — Normalized split-conformal residual calibration, Levene heteroscedasticity diagnostics, interval quality checks.
- [`supervised_evaluation.py`](file:///d:/Downloads/erflow_project/backend/utils/supervised_evaluation.py) — Chronological XGBoost vs linear/tree/rule/dummy comparison CLI, artifact contamination audit, auto experiment logging.
- [`surge_evaluation.py`](file:///d:/Downloads/erflow_project/backend/utils/surge_evaluation.py) — Legacy vs 4-state hysteresis surge benchmark CLI, validation threshold sweep, PR/confusion/delay metrics.
- [`leakage_audit.py`](file:///d:/Downloads/erflow_project/backend/utils/leakage_audit.py) — Feature provenance classification, `assert_no_forbidden_leakage_features` guardrail, training-inference parity verification, stepwise feature ablation.
- [`dataset_audit.py`](file:///d:/Downloads/erflow_project/backend/utils/dataset_audit.py) — Dataset validation CLI, SHA-256 artifact parity verification, synthetic formula detection, provenance metadata.
- [`experiment_tracking.py`](file:///d:/Downloads/erflow_project/backend/utils/experiment_tracking.py) — Immutable JSON/Markdown experiment archive manager, schema/baseline consistency enforcement, 5-stage promotion state machine.

### Backend Services, Schemas & Routers
- [`deep_learning_service.py`](file:///d:/Downloads/erflow_project/backend/services/deep_learning_service.py) & [`deep_learning_router.py`](file:///d:/Downloads/erflow_project/backend/routers/deep_learning_router.py) & [`deep_learning.py`](file:///d:/Downloads/erflow_project/backend/schemas/deep_learning.py) — Production cutover to `Statistical Direct Ridge v2.0.0` + `?coverage_level=0.80|0.90|0.95` conformal intervals.
- [`unsupervised_service.py`](file:///d:/Downloads/erflow_project/backend/services/unsupervised_service.py) & [`unsupervised_router.py`](file:///d:/Downloads/erflow_project/backend/routers/unsupervised_router.py) & [`unsupervised.py`](file:///d:/Downloads/erflow_project/backend/schemas/unsupervised.py) — Train-fitted diurnal surge baselines, `P99.5` K-Means cutoff (`3.67`), 4-state hysteresis tracker, `/api/surge/policy`, `/api/surge/acknowledge` outcome tracking.
- [`monitoring_service.py`](file:///d:/Downloads/erflow_project/backend/services/monitoring_service.py) — Added `surge_operational_metrics` & latency/concurrency telemetry (retains pre-existing `REFERENCE_DISTRIBUTIONS`).
- [`model_manifest.py`](file:///d:/Downloads/erflow_project/backend/services/model_manifest.py), [`artifact_loader.py`](file:///d:/Downloads/erflow_project/backend/services/artifact_loader.py), [`validate_manifest.py`](file:///d:/Downloads/erflow_project/scripts/validate_manifest.py), [`verify_environment.py`](file:///d:/Downloads/erflow_project/scripts/verify_environment.py) — Manifest v2.0.0 SHA-256 verification and lifecycle/experiment linkage.

### Chatbot & Frontend Integrations
- [`model_adapters.py`](file:///d:/Downloads/erflow_project/chatbot/app/ml_service/model_adapters.py) & [`response_generator.py`](file:///d:/Downloads/erflow_project/chatbot/app/chatbot/response_generator.py) — Authoritative HTTP proxy delegation to backend `/api/forecast/arrivals` and `/api/surge/detect` (`/api/surge/policy` aligned).
- [`PatientForecast.jsx`](file:///d:/Downloads/erflow_project/src/dashboard/pages/PatientForecast.jsx), [`TrendChart.jsx`](file:///d:/Downloads/erflow_project/src/dashboard/components/TrendChart.jsx), [`SurgeDetection.jsx`](file:///d:/Downloads/erflow_project/src/dashboard/pages/SurgeDetection.jsx), [`ModelMonitoring.jsx`](file:///d:/Downloads/erflow_project/src/dashboard/pages/ModelMonitoring.jsx), [`ERContext.jsx`](file:///d:/Downloads/erflow_project/src/context/ERContext.jsx) — Interactive `80%/90%/95%` conformal uncertainty ribbons/cards, 4-state surge badges, synced DEMO policy.

### Reports, Experiment Registry, Charts & Tests
- **Documentation & Reports:** [`TIME_SERIES_VALIDATION.md`](file:///d:/Downloads/erflow_project/ml_model/TIME_SERIES_VALIDATION.md), [`FORECAST_MODEL_COMPARISON.md`](file:///d:/Downloads/erflow_project/ml_model/FORECAST_MODEL_COMPARISON.md), [`FORECAST_UNCERTAINTY_REPORT.md`](file:///d:/Downloads/erflow_project/ml_model/FORECAST_UNCERTAINTY_REPORT.md), [`XGBOOST_CROWDING_EVALUATION.md`](file:///d:/Downloads/erflow_project/ml_model/XGBOOST_CROWDING_EVALUATION.md), [`XGBOOST_WAITING_TIME_EVALUATION.md`](file:///d:/Downloads/erflow_project/ml_model/XGBOOST_WAITING_TIME_EVALUATION.md), [`SURGE_DETECTION_EVALUATION.md`](file:///d:/Downloads/erflow_project/ml_model/SURGE_DETECTION_EVALUATION.md), [`TARGET_LEAKAGE_AUDIT.md`](file:///d:/Downloads/erflow_project/ml_model/TARGET_LEAKAGE_AUDIT.md), [`DATASET_PROVENANCE.md`](file:///d:/Downloads/erflow_project/docs/DATASET_PROVENANCE.md), [`MODEL_EVALUATION_LIFECYCLE.md`](file:///d:/Downloads/erflow_project/docs/MODEL_EVALUATION_LIFECYCLE.md), [`PHASE_3_ML_READINESS_REPORT.md`](file:///d:/Downloads/erflow_project/docs/PHASE_3_ML_READINESS_REPORT.md).
- **Artifacts, Registry & Charts:** [`ARTIFACT_MANIFEST.json`](file:///d:/Downloads/erflow_project/ml_model/ARTIFACT_MANIFEST.json), [`ml_model/experiments/index.json`](file:///d:/Downloads/erflow_project/ml_model/experiments/index.json) + 7 model-versioned JSON/MD pairs under `ml_model/experiments/`, 9 evaluation PNG charts under `ml_model/charts/`.
- **Test Suites:** [`test_time_series_validation.py`](file:///d:/Downloads/erflow_project/backend/tests/test_time_series_validation.py), [`test_forecast_model_comparison.py`](file:///d:/Downloads/erflow_project/backend/tests/test_forecast_model_comparison.py), [`test_forecast_uncertainty.py`](file:///d:/Downloads/erflow_project/backend/tests/test_forecast_uncertainty.py), [`test_supervised_evaluation.py`](file:///d:/Downloads/erflow_project/backend/tests/test_supervised_evaluation.py), [`test_surge_anomaly_detection.py`](file:///d:/Downloads/erflow_project/backend/tests/test_surge_anomaly_detection.py), [`test_target_leakage_audit.py`](file:///d:/Downloads/erflow_project/backend/tests/test_target_leakage_audit.py), [`test_experiment_tracking.py`](file:///d:/Downloads/erflow_project/backend/tests/test_experiment_tracking.py), [`test_model_manifest_and_traceability.py`](file:///d:/Downloads/erflow_project/backend/tests/test_model_manifest_and_traceability.py), [`test_model_monitoring.py`](file:///d:/Downloads/erflow_project/backend/tests/test_model_monitoring.py), plus chatbot/frontend integration suites.

---

## 4. Verification Runs & Evaluation Results

All test suites, environment checks, and evaluation CLI pipelines were freshly executed during this audit:

| Verification Check / Suite | Scope & Conditions | Observed Result |
| :--- | :--- | :--- |
| `python scripts/validate_manifest.py` | Full manifest v2.0.0 & SHA-256 check | **PASS** (`models=6 components=9 checksums=24`) |
| `python scripts/verify_environment.py --scope all` | Python 3.11.9, 24 pinned deps, artifact load, schema parity | **PASS** (`ok=True conflicts=0 mismatches=0 ml_warnings=0`) |
| `python -m backend.utils.dataset_audit --validate` | `ER_dataset.csv` schema, continuity, parity, formulas | **PASS** (`8,760` rows, `0` nulls, SHA-256 match `true`) |
| `pytest backend/tests` *(offline HF skip)* | Excludes 3 HF model-download RAG tests (`test_rag_embeddings.py`, `test_rag_retriever.py`, `test_rag_vector_store.py`) under `HF_HUB_OFFLINE=1` | **216 passed, 0 failed** (`103.63s`) |
| `pytest chatbot/tests` *(offline HF skip)* | Excludes `test_rag_integration.py` under `HF_HUB_OFFLINE=1` | **181 passed, 0 failed** (`50.24s`) |
| `node --test tests/*.test.js` | All 6 frontend integration & isolation test files | **50 passed across 27 suites, 0 failed** |
| `npm run build` (`vite build`) | Production React bundle | **PASS** (`built in 1.23s`, `2129` modules) |
| All 6 Evaluation CLI Runners | `time_series_validation`, `forecast_model_comparison`, `forecast_uncertainty`, `supervised_evaluation`, `surge_evaluation`, `leakage_audit` | **ALL 6 exited `0`**, exact metric reproduction verified |

---

## 5. Baseline Comparisons Summary

All comparisons below were reproduced on identical untouched chronological holdouts (`purge_gap >= 24h` for forecasting; `rows 7008..8759`, `N=1,752` for tabular supervised and surge tasks).

### 5.1 Arrival Forecasting (`N = 1,236`, `2024-11-08 12:00` → `2024-12-29 23:00`)

| Strategy / Model | 1h MAE | 1h RMSE | 1h sMAPE | 3h MAE | 6h MAE | 24h MAE | 24h RMSE | 24h Bias | High-Arrival (`>=P90`) 1h MAE |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Statistical Direct Ridge (`v2.0.0`, Prod)** | **3.49** | **4.96** | **19.71%** | **6.59** | **9.85** | **29.53** | **45.83** | -13.31 | 6.28 |
| LSTM (`train_aligned`, `end_offset=-1`) | 3.41 | 5.22 | 19.08% | 6.51 | 10.79 | 34.16 | 50.18 | -28.90 | 6.89 |
| LSTM (`prod_runtime`, `end_offset=0`) | 4.41 | 6.91 | 23.96% | 9.52 | 15.27 | 34.65 | 50.45 | -29.26 | 9.94 |
| LSTM (`recursive_prod`, 24-step) | 4.41 | 6.91 | 23.95% | 9.74 | 15.73 | 34.51 | 50.10 | -26.56 | 9.94 |
| Seasonal Naive Blend (`24h+168h`) | 3.82 | 5.62 | 21.34% | 7.43 | 11.99 | 32.59 | 47.92 | -8.96 | 6.60 |
| Seasonal Naive (`168h` Weekly) | 4.34 | 6.56 | 24.63% | 8.34 | 13.19 | 36.25 | 59.12 | -15.42 | 7.44 |
| Seasonal Naive (`24h` Daily) | 4.40 | 6.57 | 24.46% | 8.86 | 14.98 | 44.44 | 60.21 | **-2.50** | 6.98 |
| Historical Hour × DoW Avg | 3.57 | 5.30 | 20.56% | 8.39 | 15.75 | 60.37 | 75.62 | -41.26 | **6.15** |
| Historical Hourly Avg | 3.80 | 5.50 | 21.97% | 9.30 | 17.70 | 67.48 | 82.50 | -43.25 | 6.25 |
| Persistence Baseline (`h * r[t]`) | 5.03 | 7.45 | 27.46% | 16.87 | 41.95 | 172.67 | 218.49 | +0.47 | 7.06 |

### 5.2 Crowding Classifier (`N = 1,752`)

| Model | Accuracy | Balanced Acc | Macro F1 | Weighted F1 | OvR ROC-AUC | Log Loss | 10-Bin ECE |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Majority Class Dummy | 0.3858 | 0.2500 | 0.1392 | 0.2149 | 0.5000 | 9.8990 | 0.6142 |
| Stratified Random Dummy | 0.2580 | 0.2313 | 0.2314 | 0.2620 | 0.4881 | 11.9598 | 0.7420 |
| Rule-Based Quantile Baseline | 0.8961 | 0.8974 | 0.8920 | 0.8975 | 0.9855 | 0.3159 | 0.0790 |
| Decision Tree (`max_depth=8`) | 0.9315 | 0.9250 | 0.9236 | 0.9320 | 0.9786 | 0.4407 | 0.0305 |
| **Logistic Regression (`C=5.0`)** | **0.9509** | 0.9462 | **0.9451** | **0.9512** | **0.9970** | **0.1125** | 0.0096 |
| Logistic Regression (`balanced`) | 0.9503 | **0.9464** | 0.9442 | 0.9506 | 0.9968 | 0.1146 | 0.0112 |
| XGBoost Chronological (`depth=4`) | 0.9463 | 0.9419 | 0.9405 | 0.9464 | 0.9966 | 0.1174 | **0.0053** |
| XGBoost + Isotonic Calibration | 0.9458 | 0.9355 | 0.9366 | 0.9458 | 0.9942 | 0.1622 | 0.0092 |
| *Audited Saved Artifact (`random80`)* | *0.9669* | *0.9634* | *0.9630* | *0.9669* | *0.9985* | *0.0824* | *0.0147* |

### 5.3 Waiting-Time Regressor (`N = 1,752`)

| Model | MAE (min) | RMSE (min) | R² | Median AE | Bias | Max Error | Within ±5m |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Mean Baseline | 24.43 | 33.44 | -0.0166 | 19.49 | -4.28 | 197.51 | 14.50% |
| Median Baseline | 24.58 | 34.58 | -0.0868 | 19.00 | -9.77 | 203.00 | 16.67% |
| Decision Tree (`max_depth=8`) | 4.765 | 6.236 | 0.9647 | 3.821 | +0.235 | 32.89 | 60.67% |
| **Linear Regression (Clipped `[5,240]`)** | **4.006** | **5.144** | **0.9760** | **3.346** | -0.255 | **22.01** | 67.29% |
| **Ridge (`alpha=5.0`, Clipped `[5,240]`)** | 4.010 | 5.153 | 0.9759 | 3.357 | -0.247 | 23.17 | **67.52%** |
| XGBoost Chronological (`depth=3`) | 4.161 | 5.338 | 0.9741 | 3.500 | **+0.082** | 34.90 | 66.15% |
| *Audited Saved Artifact (`random80`, `+43.35`)* | *3.822* | *4.829* | *0.9788* | *3.126* | *+0.491* | *19.92* | *70.49%* |

---

## 6. Leakage Findings & Feature Ablation Evidence

1. **Verified Causal Forecasting Protection:** Physical pre-target causal slicing (`df_causal <= eval_t`), `24h` purge gaps, and invariance checks confirm zero future leakage in `Statistical Direct Ridge v2.0.0` (`assert_no_forbidden_leakage_features` active).
2. **Confirmed Legacy Random-Split Contamination:** Median comparison proves saved `ml_model/supervised/preprocessor_reg.pkl` matches `train_test_split(..., test_size=0.2, random_state=42)` with **`0.0000` max median difference** (`1,419 / 1,752 = 80.99%` of chronological test rows leaked into saved training), while saved `kmeans_model.joblib` was fit across all `8,760` rows.
3. **Confirmed Deterministic Target Proxy Structure:**
   - `crowding_level` = `0.6 * occupancy_percent + 0.4 * waiting_time_minutes` (**100.00%** match across `8,760` rows).
   - `occupancy_percent` = `int(clip(floor(patients_waiting / (available_beds + 10) * 100), 0, 100))` (**100.00%** match).
   - `waiting_time_minutes` ≈ `2.5*patients_waiting - 3.0*available_doctors - 1.5*available_nurses + 4.0*severity_level + 0.8*arrival_rate + N(0,5)` clipped `[5,240]` (`R² = 0.9691` on `8,004` unclipped rows).
   - `arrival_rate == arrival_rate_base` on `100.00%` of non-surge rows (`arrival_rate_base` strictly forbidden at inference).
4. **Chronological Feature Ablation (`N = 1,752`):** Removing queue/occupancy proxies causes sharp performance drops, proving offline scores depend heavily on synchronous snapshot state rather than pre-shift scheduling features:
   - **Crowding (`Macro F1` XGBoost / Logistic):** `0.9405 / 0.9451` (all `16`) → `0.9424 / 0.9439` (no occupancy) → `0.8393 / 0.8543` (`12` features, no queue/occ proxies) → **`0.6102 / 0.5934`** (`11` features, no `arrival_rate`) → `0.5402 / 0.5540` (`6` calendar-only).
   - **Wait Time (`MAE` / `R²` XGBoost / Linear):** `4.16 / 4.01` (`0.974 / 0.976`) → `4.12 / 4.02` (no occupancy) → `5.22 / 5.05` (`0.954`, no queue proxies) → **`12.23 / 13.44`** (`0.660 / 0.612`, no `arrival_rate`) → `14.46 / 15.84` (calendar-only).

---

## 7. Forecasting Model Recommendation

- **Production Selection Confirmed:** **Retain `Statistical Direct Ridge Forecaster (v2.0.0)`** as the sole production arrival forecaster and keep **2-Layer LSTM (`v1.0.0`)** `DEPRECATED`.
- **Justification:** Even when its off-by-one `end_offset=-1` sequence bug is repaired, `lstm_train_aligned` still loses to Direct Ridge at `6h` (`10.79` vs `9.85`), `24h` (`34.16` vs `29.53`), `24h` bias (`-28.90` vs `-13.31`), and High-Arrival surges (`6.89` vs `6.28` at `1h`), while active production `end_offset=0` Ridge cuts surge `1h` MAE by **36.8%** (`6.28` vs `9.94`), runs `~3.7x` faster (`4.86 ms` vs `17.94 ms`), and eliminates deep-learning TensorFlow runtime drift.
- **Chatbot Parity:** Verified via `PatientVolumeModelAdapter` and `test_backend_delegation_integration.py` that chatbot consumes `/api/forecast/arrivals` directly with zero duplicate ML artifacts. Minor UI/text gap: chatbot narrative response reports `predicted_volume` without yet printing conformal `[lower, upper]` bounds.

---

## 8. Uncertainty Calibration Results

- **Calibration Split Isolation:** Out-of-sample split `rows 6660..7475` (`N = 816`) isolated by `24h` purge gaps from `Train+Val (335..6635)` and `Final Test (7500..8735)`.
- **Heteroscedasticity Verified:** Absolute `1h` residual correlation with predicted arrivals is `0.3606` (`p = 1.83e-26`; Levene `p = 8.11e-14`), rising from `std = 3.51` (bottom tercile) to `std = 10.45` (top tercile), causing constant-width symmetric conformal to fail during surges (`53.4%` at `80%` nominal, `74.1%` at `90%`).
- **Normalized Split Conformal Holdout Evaluation (`N = 1,236`):**
  - **`80%` Nominal:** Empirical `84.5%` (`1h`, width `11.71`, surge `76.2%`), `87.1%` (`3h`), `90.0%` (`6h`), `93.1%` (`24h`, width `133.87`, surge `88.6%`).
  - **`90%` Nominal *(Recommended Default)*:** Empirical **`95.2%`** (`1h`, width `15.66`, surge `88.1%`), **`95.2%`** (`3h`, width `33.35`, surge `91.2%`), **`96.4%`** (`6h`, width `52.17`, surge `92.2%`), **`95.9%`** (`24h`, width `195.40`, surge `92.8%`).
  - **`95%` Nominal:** Empirical `98.3%–98.7%` across horizons (`wide_interval` quality warnings triggered where `(upper - lower)/pred > 0.85`).
- **Domain Constraints & UI:** Negative raw lower bounds are transparently floored at `0` (`domain_bounded = true`, `raw_lower` preserved; `0.0%` affected at `80%/90%`, `0.73%` at `1h 95%`). `DEMO` mode, unvalidated `7d`/`30d` rollouts, and `<30` calibration rows explicitly return `is_available = false`. `PatientForecast.jsx` and `TrendChart.jsx` expose the `80%/90%/95%` selector, shaded bands, `[lower – upper]` intervals, and non-confidence conformal disclaimer.

---

## 9. Surge Detection Performance

- **Evaluation Dataset & Target:** `ER_dataset.csv['is_surge']` (`67 / 8,760 = 0.765%` hours across `15` episodes; Test holdout `7008..8759`: `N = 1,752`, `20` positives across `5` episodes).
- **Comparative Holdout Result:**

| Metric | Legacy Hybrid OR (`v0.1.0-legacy`) | Improved 4-State Hysteresis (`v1.0.0`) |
| :--- | :---: | :---: |
| **Confusion Matrix `[[TN, FP], [FN, TP]]`** | `[[652, 1080], [0, 20]]` | **`[[1717, 15], [0, 20]]`** |
| **Precision / Recall / F1** | `1.82%` / `100.0%` / `0.0357` | **`57.14%`** / **`100.0%`** / **`0.7273`** |
| **Specificity / False-Positive Rate** | `37.64%` / `62.36%` | **`99.13%`** / **`0.87%`** |
| **Episodes Detected / Mean Delay** | `5/5` / `0.0h` | **`5/5`** / **`0.0h`** |
| **State Transitions (Chattering)** | `720` flips | **`281` flips** (`-61%`) |

- **Cross-Service Consistency:** Single policy threshold set (`z_surge = 2.5`, `d_surge = 3.67`, `occ_elevated = 88.0%`, resolving prior `85% vs 88%` split) exported by `/api/surge/policy` and enforced across backend, chatbot, and frontend DEMO mode. Operational FP/FN/delay feedback integrated via `monitoring_service.record_surge_outcome()` and `/api/surge/acknowledge`.

---

## 10. Drift Monitoring Status (`PARTIAL`)

Inspecting [`monitoring_service.py`](file:///d:/Downloads/erflow_project/backend/services/monitoring_service.py), [`ModelMonitoring.jsx`](file:///d:/Downloads/erflow_project/src/dashboard/pages/ModelMonitoring.jsx), and [`test_model_monitoring.py`](file:///d:/Downloads/erflow_project/backend/tests/test_model_monitoring.py) confirms:

- **What Is Working Safely:**
  - Per-model latency, request count, validation failure, error rate, and bounded inference queue/timeout metrics are live across all 5 active models.
  - `check_input_drift()` monitors a 50-sample sliding buffer (`>=5` samples required, Z-score `> 3.0` triggers passive warning dicts inside `get_system_alerts()`).
  - `surge_operational_metrics` tracks true surge alerts, confirmed surges, false positives, false negatives, rolling precision/recall, and detection delay.
  - **Zero unsafe auto-retraining:** Drift alerts strictly surface diagnostic warnings; no webhook, cron, or automatic training trigger mutates model weights from live inputs.
- **Why Status Is `PARTIAL`:**
  1. **Mismatched Hardcoded `REFERENCE_DISTRIBUTIONS`:** `monitoring_service.py` line 10 compares live traffic against `arrival_rate: 25.0 ± 10.0`, `occupancy_percent: 70.0 ± 15.0`, and `patients_waiting: 20.0 ± 12.0` rather than `ER_dataset.csv` training baselines (`18.32 ± 8.94`, `57.63 ± 32.86`, `13.95 ± 9.68`), biasing live Z-score alerts.
  2. **Missing Non-Surge Ground-Truth Error Monitoring:** Unlike surge outcomes, no ground-truth feedback API records realized waiting times, crowding labels, or arrival counts to track live MAE/accuracy/calibration decay for supervised or forecasting models.
  3. **Ephemeral In-Memory Buffers & Minimal Test Coverage:** Metrics reset on worker restart, and `test_model_monitoring.py` (`27` lines, `2` tests) only checks counter increments and `<5`-sample baseline unavailability without testing `> 3.0 SD` drift alerts or alert recovery.

---

## 11. Known Limitations

1. **Synthetic / Unknown-Provenance Dataset:** `ER_dataset.csv` lacks upstream EHR attribution and exhibits deterministic synthetic formulas; offline metrics do **not** validate clinical efficacy on real hospital patient streams.
2. **Legacy Persisted Tabular & Clustering Artifacts Pending Retraining:** Active production `final_xgb_classifier.pkl`, `final_xgb_regressor.pkl` (`+43.35` offset), and `kmeans_model.joblib` were created prior to Phase 3 fixes (`random_state=42` split / all-8,760 fit) and remain documented rather than re-signed.
3. **Unvalidated Multi-Day Recursive Horizons (`7d`, `30d`):** Benchmark validation covers `1h`, `3h`, `6h`, and `24h` cumulative horizons only; recursive `7d`/`30d` rollouts carry no conformal bounds and remain heuristic.
4. **Nocturnal Low-Baseline Surge Unidentifiability:** Multiplicative synthetic nocturnal shocks (e.g., `arrival_rate = 5–12` pts/hr when base arrival is `2–5`) fall within normal diurnal variance and cannot be isolated without `arrival_rate_base` oracle leakage.
5. **Cascaded Optional Waiting-Time Input:** When `HospitalState.waiting_time_minutes` is omitted (`None`), `unsupervised_service` feeds predicted wait time from `waiting_time_model` into K-Means and Surge distance computation.
6. **Chatbot Conformal Interval Omission:** While `PatientVolumeModelAdapter` receives `prediction_interval` from `/api/forecast/arrivals`, `response_generator.py` still formats `predicted_volume` without voicing `[lower, upper]` conformal intervals in text output.

---

## 12. Outstanding Risks

| Severity | Risk Description | Impacted Component |
| :---: | :--- | :--- |
| **High** | Clinical misinterpretation risk if synthetic `~95%` crowding / `R²=0.97` waiting-time metrics are mistaken for hospital generalization prior to EHR calibration. | All ML Models |
| **Medium** | Hardcoded `REFERENCE_DISTRIBUTIONS` (`25 / 70 / 20`) may cause false drift alarms or missed mean shifts on hospital traffic profiles matching actual `18.3 / 57.6 / 13.9` baselines. | `monitoring_service.py` |
| **Medium** | Persisted `final_xgb_regressor.pkl` (`+43.35` offset) and `random_state=42` splits remain active until signed replacement with Domain-Clipped Linear/Ridge (`XGBOOST_WAITING_TIME_EVALUATION.md`). | `supervised_service.py` |
| **Low** | Ephemeral in-memory telemetry (`deque(maxlen=50)`) is lost on backend restart; multi-worker deployments would fragment per-worker drift windows. | `monitoring_service.py` |
| **Low** | Online HuggingFace RAG tests (`test_rag_embeddings.py`, `test_rag_retriever.py`, `test_rag_vector_store.py`, `chatbot/test_rag_integration.py`) require external Hub access or local cache staging during offline CI. | RAG Test Suite |

---

## 13. Recommended Next Steps & Final Sign-Off

### Immediate Priority Actions (Pre-Clinical Pilot)
1. **Calibrate Drift Baselines & Persist Telemetry:** Load `REFERENCE_DISTRIBUTIONS` from `ml_model` training split summary artifacts (`Train` mean/std, plus `KS` / `PSI` checks), add ground-truth outcome ingestion endpoints for `waiting_time_model` and `patient_volume_model`, and expand `test_model_monitoring.py` to test `> 3.0 SD` drift alerts and recovery.
2. **Execute Signed Supervised & Clustering Artifact Release:** Retrain crowding (`LogisticRegression` / clean chronological `XGBoost`), waiting-time (`LinearRegression / Ridge` clipped `[5, 240]` removing hardcoded `+43.35` offset), and `K-Means` (`Train`-split only `0..7007`), re-sign `ARTIFACT_MANIFEST.json`, and log new `APPROVED -> PRODUCTION` reports in `ml_model/experiments/`.
3. **Surface Conformal Bounds in Chatbot Replies:** Update `response_generator.py` (`PATIENT_VOLUME`) to report `[lower, upper]` conformal bounds and `nominal_coverage` directly in chat explanations when `prediction_interval.is_available` is `true`.
4. **Hospital EHR Shadow-Mode Calibration:** Onboard de-identified hospital triage streams in shadow mode to replace synthetic `ER_dataset.csv` diurnal surge baselines (`SURGE_DIURNAL_BASELINES`), recalibrate split-conformal residuals, and revalidate non-linear interactions under genuine clinical distributions.

### Final Audit Decision
- **Verdict:** **`READY WITH DOCUMENTED LIMITATIONS`**  
- **Justification:** No `FAIL` or `NOT VERIFIED` blockers remain across Phase 3 engineering deliverables (`216` backend tests, `181` chatbot tests, `50` frontend tests, production build, manifest checksums, and all 6 evaluation runners pass reproducibly). The system is engineering-ready for controlled pilot integration **strictly under synthetic-data and legacy-`.pkl` documented limitations**, and **must not** be represented as clinically validated until retrained and calibrated on real hospital EHR data.
