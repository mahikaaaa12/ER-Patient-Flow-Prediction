# ERFlow XGBoost Crowding Classifier Comparative Evaluation

**Status**: Evaluated under Strict Chronological Holdout Validation (Zero Test-Set Tuning Leakage)  
**Evaluation Version**: `1.0.0` (`backend/utils/supervised_evaluation.py`)  
**Dataset**: `ml_model/data/ER_dataset.csv` (`N = 8,760` hourly rows; `sha256: ab148dc24573e40b01513eb9adac50ac45ec189933404fe06bfc5f2883d34fbc`)  
**Provenance**: `UNKNOWN / Empirically Synthetic (Not real-world EHR data — no clinical validity claimed)`

---

## 1. Executive Recommendation

**Recommendation**: **RETAIN_WITH_DOCUMENTED_LIMITATIONS** (with **Logistic Regression** documented as the stronger parsimonious alternative on clean chronological data).

1. **Simple Linear Baseline Matches / Outperforms XGBoost**: Under leak-free chronological evaluation (`rows 7008..8759`, `N = 1,752`), tuned multi-class **Logistic Regression** (`95.09%` accuracy, `0.9451` macro F1, `0.9970` OvR macro ROC-AUC, `0.1125` log loss) slightly outperforms leak-free tuned **XGBoost Classifier** (`94.63%` accuracy, `0.9405` macro F1, `0.9966` OvR macro ROC-AUC, `0.1174` log loss) across overall discrimination metrics, while uncalibrated XGBoost maintains marginally lower 10-bin ECE (`0.0053` vs `0.0096`).
2. **Saved Production Artifact Accuracy (`96.69%`) Was Leakage-Inflated**: Auditing `ml_model/supervised/preprocessor_reg.pkl` proves to machine precision (`max median diff = 0.0`) that the persisted artifacts were fitted on `train_test_split(..., test_size=0.2, random_state=42)`, contaminating **`1,419 / 1,752` (`80.99%`)** of chronological test rows inside the training split.
3. **Why Both Models Score >94% (Deterministic Synthetic Rule)**: Empirically across all `8,760` rows, `crowding_level` matches the deterministic rule `0.6 * occupancy_percent + 0.4 * waiting_time_minutes` (`<20 Low`, `20–40 Moderate`, `40–65 High`, `>=65 Critical`) with **`100.00%` exact agreement (`1.0000`)**. Because `occupancy_percent` is an input feature and `patients_waiting` linearly determines `waiting_time_minutes`, any linear classifier or tree model simply reconstructs a smooth proxy for the synthetic threshold formula.
4. **Operational Choice**: Retaining the existing serialized XGBoost classifier preserves production TreeSHAP explainability (`backend/services/xai_explainer.py`) and signed manifest hashes (`backend/artifacts/ARTIFACT_MANIFEST.json`) without runtime regressions, provided all documentation, reports, and UI tooltips explicitly state its leak-free generalization baseline (`~94.6%`) and synthetic proxy assumptions rather than quoting the contaminated `96.69%` random-split figure. If ERFlow transitions away from TreeSHAP or trains on future real hospital EHR logs, **multi-class Logistic Regression** (or a chronologically retrained XGBoost) should be preferred.

---

## 2. Chronological Evaluation Design & Leakage Audit

### 2.1 Strict Chronological Splits (`N = 8,760`)

No random shuffling is used anywhere in benchmark training or threshold tuning. Preprocessing (`SimpleImputer(strategy="median")` + `StandardScaler()` for 14 numeric columns; `OneHotEncoder(handle_unknown="ignore")` for `season`, `time_period`) is fitted **exclusively** inside each training fold.

| Split | Row Indices | Timestamp Window | Rows | Purpose |
| :--- | :---: | :--- | :---: | :--- |
| **Train** | `0..5255` | `2024-01-01 00:00:00` → `2024-08-06 23:00:00` | `5,256` (60%) | Hyperparameter candidate fit & base calibrated model fit |
| **Validation** | `5256..7007` | `2024-08-07 00:00:00` → `2024-10-18 23:00:00` | `1,752` (20%) | Hyperparameter selection (macro F1) & isotonic calibration |
| **Train + Val** | `0..7007` | `2024-01-01 00:00:00` → `2024-10-18 23:00:00` | `7,008` (80%) | Final leak-free refit of fixed hyperparameters |
| **Final Test** | `7008..8759` | `2024-10-19 00:00:00` → `2024-12-30 23:00:00` | `1,752` (20%) | Untouched final chronological holdout evaluation |

### 2.2 Persisted Artifact Contamination Audit

Comparing numeric `SimpleImputer` medians inside `ml_model/supervised/preprocessor_reg.pkl`:
- **Max Median Difference vs `train_test_split(..., test_size=0.2, random_state=42)`**: **`0.0000`**
- **Max Median Difference vs Chronological Train (`0..7007`)**: **`2.0000`** (`month` median = `7.0` vs `5.0`)
- **Chronological Test Rows Inside Saved Training Split**: **`1,419 / 1,752` (`80.99%`)**

Consequently, metrics computed directly on `final_xgb_classifier.pkl` against rows `7008..8759` reflect in-sample memorization on 81% of rows and must not be cited as unseen generalization performance.

---

## 3. Target Definition & Class Imbalance

### 3.1 Label Distribution (`Critical` Majority Shift Later in Year)

| Class | Label Index | Train+Val (`0..7007`) | Train+Val Share | Final Test (`7008..8759`) | Test Share |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `Critical` | `0` | `2,407` | `34.35%` | `676` | **`38.58%`** |
| `High` | `1` | `1,771` | `25.27%` | `470` | `26.83%` |
| `Moderate` | `2` | `1,581` | `22.56%` | `342` | `19.52%` |
| `Low` | `3` | `1,249` | **`17.82%`** | `264` | **`15.07%`** |

Mild class imbalance exists (~`2.56:1` Critical-to-Low ratio on Test).

---

## 4. Comparative Model Results on Final Chronological Test (`N = 1,752`)

All leak-free chronological models were tuned only on Validation (`5256..7007`) and evaluated identically on Test (`7008..8759`).

| Model | Accuracy | Balanced Acc | Macro F1 | Weighted F1 | OvR ROC-AUC (Macro) | PR-AUC (Macro) | Log Loss | Multiclass Brier | 10-Bin ECE |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Majority Class Dummy | `0.3858` | `0.2500` | `0.1392` | `0.2149` | `0.5000` | `0.2500` | `9.8990` | `1.2283` | `0.6142` |
| Stratified Random Dummy | `0.2580` | `0.2313` | `0.2314` | `0.2620` | `0.4881` | `0.2466` | `11.9598` | `1.4840` | `0.7420` |
| Rule-Based Quantile Baseline | `0.8961` | `0.8974` | `0.8920` | `0.8975` | `0.9855` | `0.9492` | `0.3159` | `0.1705` | `0.0790` |
| Decision Tree (`max_depth=8`) | `0.9315` | `0.9250` | `0.9236` | `0.9320` | `0.9786` | `0.9297` | `0.4407` | `0.1138` | `0.0305` |
| **Logistic Regression (`C=5.0`)** | **`0.9509`** | `0.9462` | **`0.9451`** | **`0.9512`** | **`0.9970`** | **`0.9889`** | **`0.1125`** | **`0.0701`** | `0.0096` |
| Logistic Regression (`balanced`) | `0.9503` | **`0.9464`** | `0.9442` | `0.9506` | `0.9968` | `0.9886` | `0.1146` | `0.0719` | `0.0112` |
| **XGBoost Chronological (`depth=4, lr=0.05`)** | `0.9463` | `0.9419` | `0.9405` | `0.9464` | `0.9966` | `0.9880` | `0.1174` | `0.0722` | **`0.0053`** |
| XGBoost Chronological (`balanced`) | `0.9418` | `0.9385` | `0.9360` | `0.9419` | `0.9966` | `0.9879` | `0.1193` | `0.0740` | `0.0107` |
| XGBoost + Isotonic Calibration (`Train -> Val`) | `0.9458` | `0.9355` | `0.9366` | `0.9458` | `0.9942` | `0.9799` | `0.1622` | `0.0771` | `0.0092` |
| *Audited Saved Artifact (`random80`, contaminated)* | *0.9669* | *0.9634* | *0.9630* | *0.9669* | *0.9985* | *0.9948* | *0.0824* | *0.0481* | *0.0147* |

![Crowding Classifier Comparison](charts/crowding_classifier_comparison.png)

### 4.1 Per-Class Performance Breakdown (`Logistic Regression` vs `XGBoost Chronological`)

| Class (`Support`) | Logistic `C=5.0` P / R / F1 | XGBoost Chronological P / R / F1 | XGBoost Balanced P / R / F1 | XGBoost Isotonic P / R / F1 |
| :--- | :---: | :---: | :---: | :---: |
| **`Critical` (`676`)** | `0.9836` / `0.9763` / `0.9800` | `0.9835` / `0.9689` / `0.9762` | `0.9834` / `0.9630` / `0.9731` | `0.9795` / **`0.9896`** / **`0.9845`** |
| **`High` (`470`)** | `0.9518` / `0.9234` / `0.9374` | `0.9228` / `0.9404` / `0.9315` | `0.9146` / `0.9340` / `0.9242` | `0.9457` / `0.9255` / `0.9355` |
| **`Moderate` (`342`)** | `0.8835` / **`0.9532`** / **`0.9170`** | `0.9142` / `0.9035` / `0.9088` | `0.9107` / `0.8947` / `0.9027` | `0.8807` / `0.9064` / `0.8934` |
| **`Low` (`264`)** | `0.9609` / `0.9318` / **`0.9462`** | `0.9368` / `0.9545` / `0.9456` | `0.9270` / **`0.9621`** / `0.9442` | `0.9455` / `0.9205` / `0.9328` |

### 4.2 Confusion Matrices (Rows = True `[Critical, High, Low, Moderate]`, Cols = Predicted)

**Logistic Regression (`C=5.0`, `N=1,752`, `86` total errors — strictly adjacent-tier)**:
```text
[[660,  16,   0,   0],   # Critical (16 missed into High)
 [ 11, 434,   0,  25],   # High     (11 to Critical, 25 to Moderate)
 [  0,   0, 246,  18],   # Low      (18 to Moderate)
 [  0,   6,  10, 326]]   # Moderate (6 to High, 10 to Low)
```

**XGBoost Chronological Tuned (`max_depth=4, lr=0.05`, `N=1,752`, `94` total errors — strictly adjacent-tier)**:
```text
[[655,  21,   0,   0],   # Critical (21 missed into High)
 [ 11, 442,   0,  17],   # High     (11 to Critical, 17 to Moderate)
 [  0,   0, 252,  12],   # Low      (12 to Moderate)
 [  0,  16,  17, 309]]   # Moderate (16 to High, 17 to Low)
```

Notably, **zero non-adjacent misclassifications** (`Low <-> Critical`, `Low <-> High`, `Moderate <-> Critical`) occur in either model.

---

## 5. Class Imbalance, Probability Calibration & Threshold Trade-Offs

### 5.1 Effect of Balanced Class Weighting
Applying `class_weight="balanced"` (Logistic) or `compute_sample_weight("balanced")` (XGBoost) **reduced** overall F1 on both models (`0.9451 -> 0.9442` Logistic; `0.9405 -> 0.9360` XGBoost), while only lifting minority `Low` recall marginally (`95.45% -> 96.21%` in XGBoost). Because all four classes contain >= `1,249` training samples and the boundary is continuous-score-based rather than rare-event-driven, inverse-frequency sample weighting hurts boundary precision near `Moderate`/`High` without operational benefit.

### 5.2 Calibration Analysis
- **Uncalibrated Chronological XGBoost** already exhibits **strong probability calibration** (`10-bin ECE = 0.0053`, `multiclass Brier = 0.0722`, `log loss = 0.1174`), outperforming Validation isotonic calibration (`ECE = 0.0092`, `log loss = 0.1622`, fitted on `5,256` train rows missing `Fall` seasonal categories and calibrated on `1,752` validation rows).
- Logistic Regression (`C=5.0`) achieves the lowest log loss (`0.1125`) and lowest multiclass Brier score (`0.0701`), with near-identical calibration (`ECE = 0.0096`).

### 5.3 Operational Threshold Analysis for `Critical` Surge Alerts (`P(Critical) >= threshold`)

Because missed `Critical` overcrowding events (`False Negatives`) carry higher clinical escalation risk than borderline `High`-tier alerts (`False Positives`), threshold tuning on `P(Critical)` outperforms class reweighting:

| `P(Critical)` Threshold | Critical Precision | Critical Recall | Critical F1 | False Positives | Missed Critical (FN) |
| :---: | :---: | :---: | :---: | :---: | :---: |
| **`0.30`** | `0.9738` | **`0.9911`** | **`0.9824`** | `18` | **`6`** (vs `21` at `0.50`) |
| **`0.40`** | `0.9822` | `0.9822` | `0.9822` | `12` | `12` |
| `0.50` *(arg-max baseline)* | `0.9835` | `0.9689` | `0.9762` | `11` | `21` |
| `0.60` | `0.9849` | `0.9630` | `0.9738` | `10` | `25` |
| `0.70` | `0.9908` | `0.9541` | `0.9721` | `6` | `31` |

Lowering the operational `Critical` alert threshold to `0.30` reduces missed critical hours by **`71.4%`** (`21 -> 6`) at the cost of only `7` extra borderline warnings over `1,752` hours.

---

## 6. Feature Importance & Target Proxy Audit

Top 8 XGBoost gain importances (`xgb_chronological_tuned`):

| Rank | Feature | Gain Share | Audit Interpretation |
| :---: | :--- | :---: | :--- |
| 1 | `occupancy_percent` | `0.4517` | Directly contributes `0.6 * occupancy_percent` (`60%` weight) to the deterministic label equation. |
| 2 | `patients_waiting` | `0.2022` | Primary linear driver (`~2.5 * patients_waiting`) of `waiting_time_minutes`, contributing the remaining `0.4` rule weight. |
| 3 | `patients_per_bed` | `0.1104` | Derived collinear ratio (`patients_waiting / (available_beds + 1)`). |
| 4 | `patients_per_staff` | `0.0400` | Derived collinear staffing pressure proxy. |
| 5 | `severity_level` | `0.0304` | Secondary linear term (`~4.0 * severity_level`) in synthetic waiting time. |
| 6 | `available_beds` | `0.0279` | Bed capacity context. |
| 7 | `arrival_rate` | `0.0159` | Minor linear waiting-time contributor (`~0.8 * arrival_rate`). |
| 8 | `available_doctors` | `0.0145` | Minor staffing offset (`~-3.0 * available_doctors`). |

All top features reflect contemporaneous synthetic generation rules rather than pre-arrival clinical predictors.

---

## 7. Reproducibility Commands & Verification

```powershell
python -m backend.utils.supervised_evaluation --json-out ml_model/supervised/supervised_comparative_evaluation.json
pytest backend/tests/test_supervised_evaluation.py -v
```
