# ERFlow XGBoost Waiting-Time Regressor Comparative Evaluation

**Status**: Evaluated under Strict Chronological Holdout Validation (Zero Test-Set Tuning Leakage)  
**Evaluation Version**: `1.0.0` (`backend/utils/supervised_evaluation.py`)  
**Dataset**: `ml_model/data/ER_dataset.csv` (`N = 8,760` hourly rows; `sha256: ab148dc24573e40b01513eb9adac50ac45ec189933404fe06bfc5f2883d34fbc`)  
**Provenance**: `UNKNOWN / Empirically Synthetic (Not real-world EHR data — no clinical validity claimed)`

---

## 1. Executive Recommendation

**Recommendation**: **REPLACE_WITH_LINEAR_OR_RIDGE_OR_RETRAIN_CHRONOLOGICALLY** (Prefer domain-clipped **Linear / Ridge Regression** for accuracy & simplicity, or **Retrain Chronologically without Mean-Centering Workaround** if TreeSHAP must be preserved).

1. **Simple Linear / Ridge Regression Outperforms Chronological XGBoost**: Under leak-free chronological evaluation (`rows 7008..8759`, `N = 1,752`), ordinary **Linear Regression** clipped to domain bounds `[5, 240]` minutes achieves **`MAE = 4.006` min**, **`RMSE = 5.144` min**, **`R² = 0.9760`**, and **`67.29%` within ±5 minutes** — beating tuned chronological **XGBoost Regressor** (`MAE = 4.161` min, `RMSE = 5.338` min, `R² = 0.9741`, `66.15%` within ±5 minutes) across **accuracy, RMSE, R², median error, and worst-case error (`22.01` min vs `34.90` min)**. Tuned **Ridge Regression** (`alpha=5.0`, clipped `[5, 240]`) achieves virtually identical superiority (`MAE = 4.010` min, `R² = 0.9759`, **`67.52%`** within ±5 min).
2. **Why Linear Models Win (Exact Underlying Target Structure)**: Previous provenance analysis (`docs/DATASET_PROVENANCE.md`) and coefficient inspection show `waiting_time_minutes` follows an additive linear equation (~`2.5 * patients_waiting - 3.0 * available_doctors - 1.5 * available_nurses + 4.0 * severity_level + 0.8 * arrival_rate + N(0, 5)`) clipped to `[5.0, 240.0]` (`91.12%` of Train+Val rows lie strictly inside `(5, 240)`). Axis-aligned gradient-boosted trees approximate smooth linear slopes with step functions and require more extrapolation variance at tail waiting times (`max error = 34.90` min vs `22.01` min for clipped OLS).
3. **Saved Production Artifact Issues Identified**:
   - **Random 80/20 Contamination**: Auditing `ml_model/supervised/preprocessor_reg.pkl` confirms `random_state=42` random splitting contaminated **`1,419 / 1,752` (`80.99%`)** of chronological test rows inside the saved regressor's training set, artificially depressing test error to `3.822` MAE (`R² = 0.9788`).
   - **Target-Centering Runtime Workaround**: `final_xgb_regressor.pkl` was trained on centered residuals requiring runtime addition of hardcoded `TARGET_MEAN_OFFSET = 43.35` inside `backend/services/supervised_service.py` (which would drift if retraining on a different period without updating the constant).
4. **Operational Choice**: Until the production model bundle is replaced with a linear/Ridge artifact (requiring manifest re-signing and SHAP `LinearExplainer` integration in `backend/services/xai_explainer.py`), ERFlow should retain `final_xgb_regressor.pkl` only with documented leak-free baseline performance (`~4.16` MAE uncontaminated) and schedule replacement with **domain-clipped Ridge / Linear Regression** (or a clean uncentered chronological XGBoost) in the next signed model release.

---

## 2. Chronological Evaluation Design & Leakage Audit

All benchmark models share identical chronological splits and strictly training-only preprocessing (`SimpleImputer(strategy="median")` + `StandardScaler()` on numeric columns; `OneHotEncoder(handle_unknown="ignore")` on categorical columns):

| Split | Row Indices | Timestamp Window | Rows | Purpose |
| :--- | :---: | :--- | :---: | :--- |
| **Train** | `0..5255` | `2024-01-01 00:00:00` → `2024-08-06 23:00:00` | `5,256` (60%) | Candidate hyperparameter fit |
| **Validation** | `5256..7007` | `2024-08-07 00:00:00` → `2024-10-18 23:00:00` | `1,752` (20%) | Hyperparameter selection (MAE on clipped validation targets) |
| **Train + Val** | `0..7007` | `2024-01-01 00:00:00` → `2024-10-18 23:00:00` | `7,008` (80%) | Final leak-free refit (`Ridge alpha=5.0`, `DT max_depth=8`, `XGB depth=3, lr=0.05`) |
| **Final Test** | `7008..8759` | `2024-10-19 00:00:00` → `2024-12-30 23:00:00` | `1,752` (20%) | Untouched chronological holdout evaluation |

### Persisted Artifact Audit (`ml_model/supervised/preprocessor_reg.pkl`)
- `preprocessor_median_max_diff_vs_random80_seed42`: **`0.0`** (proves `train_test_split(..., test_size=0.2, random_state=42)`)
- `preprocessor_median_max_diff_vs_chronological80`: **`2.0`**
- `chronological_test_rows_contaminated_in_saved_artifacts`: **`1,419 / 1,752` (`80.99%`)**

---

## 3. Comparative Regression Results on Final Chronological Test (`N = 1,752`)

| Model | MAE (min) | RMSE (min) | R² | Median AE (min) | Bias (min) | Max Error (min) | Within ±5 min | Within ±10 min |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Mean Predictor Baseline | `24.427` | `33.443` | `-0.0166` | `19.491` | `-4.278` | `197.51` | `14.50%` | `27.17%` |
| Median Predictor Baseline | `24.578` | `34.577` | `-0.0868` | `19.000` | `-9.769` | `203.00` | `16.67%` | `30.42%` |
| Decision Tree (`max_depth=8`) | `4.765` | `6.236` | `0.9647` | `3.821` | `+0.235` | `32.89` | `60.67%` | `88.53%` |
| Linear Regression (Unclipped) | `4.365` | `5.563` | `0.9719` | `3.640` | `-0.555` | `45.23` | `64.50%` | `93.15%` |
| Ridge Regression (`alpha=5.0`, Unclipped) | `4.367` | `5.564` | `0.9719` | `3.626` | `-0.547` | `44.07` | `64.73%` | `93.09%` |
| **XGBoost Chronological (`depth=3, lr=0.05`)** | `4.161` | `5.338` | `0.9741` | `3.500` | **`+0.082`** | `34.90` | `66.15%` | `93.78%` |
| **Ridge Regression (`alpha=5.0`, Clipped `[5,240]`)** | `4.010` | `5.153` | `0.9759` | `3.357` | `-0.247` | `23.17` | **`67.52%`** | `94.46%` |
| **Linear Regression (Clipped `[5,240]`)** | **`4.006`** | **`5.144`** | **`0.9760`** | **`3.346`** | `-0.255` | **`22.01`** | `67.29%` | **`94.52%`** |
| *Audited Saved Artifact (`random80`, +43.35 offset)* | *3.822* | *4.829* | *0.9788* | *3.126* | *+0.491* | *19.92* | *70.49%* | *95.83%* |

![Waiting-Time Regressor Comparison](charts/waiting_time_regressor_comparison.png)

### Key Insights from the Benchmark
1. **Domain Clipping `[5, 240]` Is Essential for Linear / Ridge**: Unclipped OLS predicts below 5 minutes during low-occupancy night hours (producing `max_error = 45.23`), whereas simply enforcing the operational floor/ceiling `[5.0, 240.0]` cuts MAE from `4.365` → **`4.006` min** and max error from `45.23` → **`22.01` min**.
2. **Shallow Trees Best Within XGBoost**: Validation tuning rejected deep trees (`max_depth=6`) in favor of `max_depth=3, lr=0.05`, confirming the absence of complex non-linear interactions once linear additive features (`patients_waiting`, `staff_total`, `severity_level`, `arrival_rate`) are present.
3. **Zero Real-World Generalization Evidence**: Even `±5 min` tolerance of `~67%` reflects only synthetic Gaussian noise (`sigma ≈ 5.0` min) in `ER_dataset.csv`, not real triage waiting distributions (which in real hospitals are heavily right-skewed / log-normal).

---

## 4. Feature Importance & Leakage Inspection

| Rank | Feature | XGBoost Chronological Gain Share | Linear Regression Std `|coef|` Rank / Magnitude | Role in Target |
| :---: | :--- | :---: | :---: | :--- |
| 1 | `patients_waiting` | **`0.6844`** | #1 (`21.4489`) | Primary additive numerator (`~2.5 * patients_waiting`) |
| 2 | `patients_per_staff` | `0.1660` | #7 (`1.6645`) | Derived non-linear proxy absorbed by trees (`pw / (docs + nurses + 1)`) |
| 3 | `occupancy_percent` | `0.0790` | — | Collinear queue-volume indicator |
| 4 | `severity_level` | `0.0267` | #3 (`5.0945`) | Direct linear term (`~4.0 * severity_level`) |
| 5 | `arrival_rate` | `0.0244` | #2 (`5.4596`) | Direct linear term (`~0.8 * arrival_rate`) |
| 6 | `patients_per_bed` | `0.0075` | — | Derived collinear proxy |
| 7 | `available_doctors` | `0.0043` | #4 (`2.8909`) | Negative linear capacity offset (`~-3.0 * available_doctors`) |
| 8 | `hour_of_day` / `staff_total` | `0.0012` (`hour`) | #5 (`staff_total: 2.1010`), #8 (`nurses: 0.9138`) | Staffing capacity & minor evening adjustment |

**Interpretability Note**: Standardizing features cleanly shows `LinearRegression` directly recovers the true generative coefficients (`patients_waiting`, `arrival_rate`, `severity_level`, `available_doctors`, `staff_total`), whereas `XGBRegressor` allocates split gain disproportionately to the collinear derived ratio `patients_per_staff` (`16.6%`) instead of `available_doctors` (`0.43%`).

---

## 5. Reproducibility Commands & Verification

```powershell
python -m backend.utils.supervised_evaluation --json-out ml_model/supervised/supervised_comparative_evaluation.json
pytest backend/tests/test_supervised_evaluation.py -v
```
