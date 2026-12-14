# ERFlow Calibrated Forecast Uncertainty Intervals Report

**Report Date**: 2026-12-09  
**Calibrated Production Forecaster**: **Statistical Direct Ridge Forecaster (`v2.0.0`)** ([`forecasting_models.py`](file:///d:/Downloads/erflow_project/backend/utils/forecasting_models.py))  
**Uncertainty Pipeline & Conformal Engine**: [`forecast_uncertainty.py`](file:///d:/Downloads/erflow_project/backend/utils/forecast_uncertainty.py)  
**Machine-Readable Evaluation Artifact**: [`forecast_uncertainty_report.json`](file:///d:/Downloads/erflow_project/ml_model/deep_learning/forecast_uncertainty_report.json)  
**Regression Test Suite**: [`test_forecast_uncertainty.py`](file:///d:/Downloads/erflow_project/backend/tests/test_forecast_uncertainty.py)  
**Dataset**: `ml_model/data/ER_dataset.csv` (`8,760` hourly records, SHA-256 `ab148dc24573e40b01513eb9adac50ac45ec189933404fe06bfc5f2883d34fbc`)  
**Dataset Provenance Caveat**: `UNKNOWN / Empirically Synthetic (not real-world EHR data)`. Empirical coverage bounds calibrated on synthetic historical observations do NOT guarantee calibrated clinical coverage without EHR re-calibration.

---

## 1. Chronological Isolation (Zero Calibration Leakage)

To ensure calibrated bounds reflect genuine out-of-sample forecast errors rather than in-sample residuals:

| Chronological Partition | Index Range | Rows | Role |
|---|---|---:|---|
| **Point Model Fit (`Train + Validation`)** | `335 .. 6635` | `6,277` | Fit `StandardScaler` & Ridge models (`alpha` tuned strictly on `Validation 5400..6635`) |
| **Purge Gap 1** | `6636 .. 6659` | `24` | Separates max `24h` fitting target (`6635 + 24 = 6659`) from Calibration |
| **Out-of-Sample Calibration** | `6660 .. 7475` | `816` | `2024-10-04 12:00` – `2024-11-07 11:00`. Unseen by point model & tuning; used ONLY to compute `Residual = Actual - Predicted` quantiles |
| **Purge Gap 2** | `7476 .. 7499` | `24` | Separates Calibration max target (`7499`) from Final Test |
| **Untouched Final Holdout Test** | `7500 .. 8735` | `1,236` | `2024-11-08 12:00` – `2024-12-29 23:00`. Evaluates empirical coverage, interval width, Winkler score, & surge coverage |

When fitting strictly on `Train + Validation` (never touching `Calibration`), the production Direct Ridge model achieves holdout point errors of **`1h MAE = 3.49`**, **`3h MAE = 6.59`**, **`6h MAE = 9.85`**, and **`24h MAE = 29.53`**.

---

## 2. Out-of-Sample Residual Heteroscedasticity Investigation (`N = 816`)

Inspecting `Residual = Actual - Predicted` across the unseen calibration partition revealed pronounced heteroscedasticity driven primarily by predicted arrival magnitude:

| Horizon | Residual Mean | Residual Std | Low-Vol Std (Bottom 1/3) | High-Vol Std (Top 1/3) | `\|Res\|` vs `Pred` Corr ($p$-value) | `\|Res\|` vs `Occupancy` Corr ($p$-value) | Levene Vol Terciles $p$-val | Levene Peak/Offpeak $p$-val | Levene Day-of-Week $p$-val | Levene Hour-of-Day $p$-val |
|---|---:|---:|---:|---:|---|---|---|---|---|---|
| **`1h`** | `+0.220` | `6.902` | `3.51` | `10.45` | `0.3606` (`1.83e-26`) | `0.2152` (`5.22e-10`) | `8.11e-14` | `7.79e-04` | `3.77e-05` | `1.06e-07` |
| **`3h`** | `+0.834` | `17.279` | `8.23` | `26.96` | `0.3018` (`1.20e-18`) | `0.1694` (`1.14e-06`) | `1.19e-12` | `2.30e-05` | `7.75e-07` | `1.12e-06` |
| **`6h`** | `+1.740` | `27.957` | `13.80` | `40.60` | `0.1913` (`3.66e-08`) | `0.1155` (`9.51e-04`) | `1.27e-06` | `1.58e-04` | `2.10e-11` | `3.32e-02` |
| **`24h`** | `+2.842` | `62.882` | `39.67` | `50.51` | `0.1043` (`2.85e-03`) | `-0.0045` (`8.97e-01`) | `1.21e-19` | `2.38e-01` | `1.44e-25` | `1.00e+00` |

### Method Selection: Why Normalized Split Conformal (`sqrt(max(1, pred))`) Was Chosen
Because residual standard deviation roughly **triples** from low-volume to high-volume arrivals (`3.51 -> 10.45` at `1h`, `Levene p = 8.11e-14`), constant-width symmetric split conformal intervals severely **under-cover during High-Arrival (`>= P90 = 30.0`) surges** (`53.4%` empirical at `80%` nominal, `74.1%` empirical at `90%` nominal for `1h`). Scaling the nonconformity score by count dispersion:

$$s_i = \frac{|\text{Actual}_i - \hat{y}_i|}{\sqrt{\max(1.0, \hat{y}_i)}}, \qquad \hat{I}_{\alpha}(x) = \left[\max\!\left(0,\; \hat{y} - q_{1-\alpha}\sqrt{\max(1,\hat{y})}\right),\; \hat{y} + q_{1-\alpha}\sqrt{\max(1,\hat{y})}\right]$$

captures the continuous volume-variance relationship without overfitting noisy `24`-hour or `7`-day sparse quantile cells (`N=816 / 24 = 34` per hour). Whenever `raw_lower < 0.0`, the operational zero count floor sets `domain_bounded = true` and preserves `raw_lower` transparently rather than silently hiding clipping.

---

## 3. Out-of-Sample Empirical Coverage Evaluation (`N = 1,236`)

Evaluated across **80%**, **90%**, and **95%** nominal levels on the untouched November–December holdout:

| Nominal Coverage | Horizon | Normalized Conformal Emp. Cov. | Avg Width (Pts) | Rel. Width (`Width / Mean`) | Winkler Interval Score | High-Arrival (`>=P90`, `N=193`) Emp. Cov. | Constant-Width Symmetric Overall / Surge Cov. |
|---|---|---:|---:|---:|---:|---:|---|
| **`80%`** | `1h` | **`84.5%`** | `11.71` | `58.9%` | **`15.80`** | **`76.2%`** | `81.2%` / `53.4%` *(severe surge undercoverage)* |
| **`80%`** | `3h` | **`87.1%`** | `23.56` | `39.5%` | `33.96` | **`82.9%`** | `85.9%` / `72.0%` |
| **`80%`** | `6h` | **`90.0%`** | `36.75` | `30.8%` | `53.26` | **`86.0%`** | `88.5%` / `80.8%` |
| **`80%`** | `24h` | **`93.1%`** | `133.87` | `28.1%` | `177.91` | **`88.6%`** | `92.8%` / `88.6%` |
| **`90%`** | `1h` | **`95.2%`** | `15.66` | `78.8%` | **`20.11`** | **`88.1%`** | `92.7%` / `74.1%` *(under-covers surges)* |
| **`90%`** | `3h` | **`95.2%`** | `33.35` | `55.9%` | `46.75` | **`91.2%`** | `95.3%` / `86.0%` |
| **`90%`** | `6h` | **`96.4%`** | `52.17` | `43.7%` | `75.95` | **`92.2%`** | `96.5%` / `90.7%` |
| **`90%`** | `24h` | **`95.9%`** | `195.40` | `41.0%` | `249.66` | **`92.8%`** | `95.5%` / `92.2%` |
| **`95%`** | `1h` | **`98.5%`** | `20.80` | `104.6%`\* | **`26.98`** | **`93.8%`** | `98.7%` / `92.2%` |
| **`95%`** | `3h` | **`98.7%`** | `50.39` | `84.5%`\* | **`69.09`** | **`95.9%`** | `98.7%` / `95.9%` |
| **`95%`** | `6h` | **`98.4%`** | `88.20` | `74.0%`\* | `120.50` | **`94.8%`** | `98.3%` / `94.8%` |
| **`95%`** | `24h` | **`98.3%`** | `362.89` | `76.1%`\* | `393.34` | **`98.5%`** | `98.3%` / `98.5%` |

\* **Automated Wide-Interval / Calibration Diagnostics (`quality_status`)**:
- `classify_interval_quality()` flags **`"wide_interval"`** whenever `(upper - lower) / predicted > 0.85`, and **`"undercovered_warning"`** if empirical coverage falls `> 10%` below nominal overall or during surges. At the **`95%`** nominal level, extreme tail bursts in the October synthetic calibration window inflate interval widths above `70%–105%` of mean volume; **`90%`** is recommended as the balanced default (`95.2%–96.4%` empirical overall, `88.1%–92.8%` surge coverage).
- Across all `1,236` holdout predictions at `80%` and `90%`, `negative_raw_lower_pct` is **`0.0%`** (only `0.73%` at `1h` `95%`), preserving interval symmetry except at physical count zero.

---

## 4. Visual Evaluation

![Empirical Coverage and High-Arrival Surge Coverage](file:///d:/Downloads/erflow_project/ml_model/charts/uncertainty_coverage_and_width.png)

![1-Hour Central Forecast and 80%/90% Prediction Intervals](file:///d:/Downloads/erflow_project/ml_model/charts/uncertainty_interval_trajectory.png)

---

## 5. API Contract, UI Integration & Limitations

- **API Response Schema** ([`deep_learning.py`](file:///d:/Downloads/erflow_project/backend/schemas/deep_learning.py)): `/api/forecast/arrivals` and `/api/predict/deep-learning` accept `?coverage_level=0.80|0.90|0.95` and return `predicted_arrivals`, `forecast_horizon_hours`, `prediction_interval` (`lower`, `upper`, `raw_lower`, `domain_bounded`, `nominal_coverage`, `empirical_coverage`, `high_arrival_empirical_coverage`, `quality_status`, `quality_warning`), `horizon_predictions`, calibrated hourly `TimeSeriesPoint.lower`/`upper` bands, and explicit `uncertainty_disclaimer` distinguishing split-conformal coverage bounds from model confidence.
- **Frontend UI** ([`PatientForecast.jsx`](file:///d:/Downloads/erflow_project/src/dashboard/pages/PatientForecast.jsx) & [`TrendChart.jsx`](file:///d:/Downloads/erflow_project/src/dashboard/components/TrendChart.jsx)): Renders the `80% / 90% / 95%` coverage selector, shaded timeline interval ribbon, central forecast vs `[lower – upper]` bounds per card, and empirical vs nominal coverage badge.
- **Explicit Unavailability**: `DEMO` mode, missing/insufficient calibration (`< 30` observations), and unvalidated `7d`/`30d` recursive rollouts return `prediction_interval.is_available = false` (`quality_status = "unavailable"`) with an explicit `unavailable_reason` rather than inventing bounds.
- **Reproducibility**:
  ```bash
  python -m backend.utils.forecast_uncertainty --json-out ml_model/deep_learning/forecast_uncertainty_report.json
  pytest backend/tests/test_forecast_uncertainty.py -v
  ```
