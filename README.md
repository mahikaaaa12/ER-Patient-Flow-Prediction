# ERFlow — AI-Based Emergency Room Patient Flow Prediction System

ERFlow is an end-to-end Emergency Department (ED) operational decision-support platform combining a React + Vite dashboard, a FastAPI ML inference backend (`backend/`), an operational AI Assistant microservice (`chatbot/`), and pre-trained ML/DL artifacts (`ml_model/` and `backend/artifacts/`).

> **Scope Disclaimer:** ERFlow is an operational planning prototype. It does **not** provide medical diagnoses or clinical treatment decisions.

---

## Architecture Overview

- **Frontend (`src/`):** React 19 + Vite dashboard with **REAL ML MODE** (live FastAPI backend inference) and **DEMO MODE** (explicitly labeled client-side synthetic demo data) — see [`docs/FRONTEND_MODE_ISOLATION.md`](docs/FRONTEND_MODE_ISOLATION.md).
- **ML Inference Backend (`backend/`):** FastAPI service executing 5 models with TreeSHAP explainability (`xai_explainer.py`), thread-pool offloading, and telemetry monitoring:
  1. **Waiting Time Prediction (`waiting_time_model`):** XGBoost Regressor (`final_xgb_regressor.pkl`) with `+43.35 min` target un-centering offset.
  2. **Crowding Risk Classification (`crowding_model`):** XGBoost Classifier (`final_xgb_classifier.pkl`) across `Low`, `Moderate`, `High`, `Critical`.
  3. **Patient Arrival Forecasting (`patient_volume_model`):** 2-Layer LSTM (`er_patient_arrival_lstm.keras`) using a validated 168-hour hospital arrival history window (`1h`, `3h`, `6h`, `24h` cumulative horizons, plus recursive `7d`/`30d` projections). Missing or invalid history in REAL mode explicitly returns `unavailable` rather than substituting `ER_dataset.csv` training records — see [`docs/LSTM_HISTORY_PIPELINE.md`](docs/LSTM_HISTORY_PIPELINE.md) and comparative evaluation [`docs/LSTM_COMPARATIVE_EVALUATION.md`](docs/LSTM_COMPARATIVE_EVALUATION.md) (which documents the production phase mismatch and recommends Statistical Direct Multi-Horizon Ridge over the LSTM).
  4. **Flow Pattern Discovery (`flow_pattern_model`):** K-Means ($K=3$) + PCA (`kmeans_model.joblib`, `pca_model.joblib`) outputting Euclidean `centroid_distance`, `distance_margin`, and inverse-distance `similarity_score` $= 1/(1+d)$ (`confidence = None`, `is_calibrated_probability = false`).
  5. **Surge Anomaly Detection (`high_demand_model`):** **Hybrid K-Means and Statistical Surge Detector** combining nearest K-Means centroid distance (`> 1.4`), diurnal arrival-velocity statistical thresholds (`> 1.3x` upper baseline), and occupancy thresholds (`> 88%`) with per-signal attribution (`cluster_anomaly`, `statistical_anomaly`, `operational_threshold`). Note: `dbscan_params.json` is offline experimentation metadata only; no fitted DBSCAN estimator is loaded or executed — see [`docs/SURGE_MODEL_AUDIT.md`](docs/SURGE_MODEL_AUDIT.md).
- **Chatbot Microservice (`chatbot/`):** FastAPI conversational & RAG assistant owning session memory, safety guards, intent routing, ChromaDB RAG retrieval, and grounded response formatting; delegates all ML inference and orchestrator calls over HTTP (`BackendAPIClient`) to the authoritative Main ML Backend — see [`docs/SERVICE_RESPONSIBILITY_MATRIX.md`](docs/SERVICE_RESPONSIBILITY_MATRIX.md).
- **PostgreSQL Action Queue Persistence (`backend/db/`):** SQLAlchemy 2.x + Alembic relational schema (`action_items`, `action_status_history`, `action_audit_events`, `action_idempotency_records`, `users`) with connection pooling, optimistic locking (`version`), idempotency keys, and verified JSON migration — see [`docs/DATABASE_SETUP.md`](docs/DATABASE_SETUP.md).
- **Authentication & Service Security (`backend/auth/`, `chatbot/app/core/auth.py`):** Argon2id password hashing, HttpOnly cookie + double-submit CSRF sessions, refresh token rotation, rate limiting, role-based admin controls, and verified internal service-to-service delegation (`X-Internal-Service-Token`) — see [`docs/AUTHENTICATION_AND_SECURITY.md`](docs/AUTHENTICATION_AND_SECURITY.md) and [`docs/RBAC_PERMISSION_MATRIX.md`](docs/RBAC_PERMISSION_MATRIX.md).
- **Input/Output Validation & Error Contracts:** Schema bounds, facility-configured capacity checks (`ERFLOW_TOTAL_BEDS`), post-inference output sanity checks, structured `422`/`502` error envelopes, and frontend validation UX — see [`docs/INPUT_OUTPUT_VALIDATION.md`](docs/INPUT_OUTPUT_VALIDATION.md).

---

## Dataset Provenance & Limitations

All pre-trained models in this repository rely on [`ml_model/data/ER_dataset.csv`](ml_model/data/ER_dataset.csv) (mirrored byte-for-byte at [`backend/artifacts/data/ER_dataset.csv`](backend/artifacts/data/ER_dataset.csv)):

- **Records & Features:** `8,760` hourly rows × `22` columns (`2024-01-01 00:00:00` to `2024-12-30 23:00:00`, `0` missing values, `0` duplicates).
- **Origin / Provenance Status:** **UNKNOWN** (no external hospital citation, collection log, training notebooks, or dataset-generation script exist in the repository).
- **Empirical Nature:** Statistical and structural audit findings show **synthetic / programmatically generated** structure (100% deterministic equations for derived ratios, `occupancy_percent`, `crowding_level`, and `flow_pattern_type`, plus a 5-variable linear waiting-time relationship with ~5 min Gaussian noise).
- **Evaluation Scope:** All reported validation metrics (`ML_VALIDATION_REPORT.md`, `lstm_test_results.csv`) reflect performance on this **synthetic/undocumented-origin dataset** — **not** real-world hospital validation. See [`docs/DATASET_PROVENANCE.md`](docs/DATASET_PROVENANCE.md) for the complete provenance, target-leakage, and false-positive audit.

---

## Dataset Audit & Validation Commands

Run the reproducible dataset provenance & integrity audit:

```bash
python -m backend.utils.dataset_audit --validate
```

Run backend dataset validation tests:

```bash
python -m pytest -v backend/tests/test_dataset_validation.py
```

Run backend, chatbot, and frontend tests / build:

```bash
python -m pytest -q backend/tests --ignore=backend/tests/test_rag_embeddings.py --ignore=backend/tests/test_rag_retriever.py --ignore=backend/tests/test_rag_vector_store.py
npm run build
```
