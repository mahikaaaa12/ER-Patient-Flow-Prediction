# ERFlow System Architecture & Predictive Machine Learning Documentation

## 1. System Overview
ERFlow is an AI-driven Emergency Room Patient Flow Prediction system providing real-time operational decision support for hospital administrators, triage nurses, and ER clinical directors.

The system combines 3 machine learning pillars:
1. **Supervised Learning (XGBoost Regressor & Classifier)**: Predicts waiting times in minutes and assesses ED crowding risk categories (LOW, MODERATE, HIGH, CRITICAL).
2. **Unsupervised & Hybrid Flow/Surge Engines (K-Means, PCA, Hybrid Statistical Surge Detector)**: Discovers operational patient flow patterns (`Low`, `Medium`, `High` demand regimes) and detects abnormal arrival surges using K-Means cluster distances, statistical arrival baselines, and bed occupancy thresholds.
3. **Deep Learning (TensorFlow/Keras LSTM)**: Forecasts hourly patient arrival volumes over multi-hour horizons (1h, 3h, 6h, 12h, 24h).

---

## 2. Model Specifications & Inputs

### Supervised XGBoost Models
- **XGBoost Regressor**: Target is queue waiting time in minutes. Features include patients waiting, triage acuity, arrival velocity, hour of day, day of week, and bed occupancy percentage.
- **XGBoost Classifier**: Target is crowding risk category (LOW, MODERATE, HIGH, CRITICAL). Features include waiting room occupancy, available beds, and hourly arrival velocity.

### Unsupervised Flow & Hybrid Surge Models
- **K-Means Clustering + PCA**: Clusters multi-dimensional hospital operational states into 3 demand regimes (`High Demand`, `Medium Demand`, `Low Demand`) and reports Euclidean centroid distance (`centroid_distance`), boundary gap (`distance_margin`), and inverse-distance similarity index (`1/(1+d)`, non-probabilistic).
- **Hybrid K-Means and Statistical Surge Detector**: Combines Euclidean distance to K-Means cluster centers (`dist > 1.4`), diurnal arrival-velocity statistical thresholds (`> 1.3x` upper baseline), and bed occupancy rules (`> 88%`) to classify surge states without running DBSCAN density clustering.

### Deep Learning LSTM Engine
- **LSTM Neural Network**: 2-layer Recurrent Neural Network with dropout regularization. Uses historical 168-hour arrival sequences, cyclical temporal embeddings (sin/cos for hour/day/month), and rolling 3h/6h/24h statistics to project cumulative patient arrivals.
