# ERFlow Dependency Management, Training Provenance & Environment Reproducibility

## Python & Node Runtime Pins

- **Python**: `3.11.9` (pinned in [runtime.txt](file:///d:/Downloads/erflow_project/runtime.txt), [backend/runtime.txt](file:///d:/Downloads/erflow_project/backend/runtime.txt), [chatbot/runtime.txt](file:///d:/Downloads/erflow_project/chatbot/runtime.txt), [.python-version](file:///d:/Downloads/erflow_project/.python-version), [backend/Dockerfile](file:///d:/Downloads/erflow_project/backend/Dockerfile), and [chatbot/Dockerfile](file:///d:/Downloads/erflow_project/chatbot/Dockerfile)).
- **Node.js & Frontend Tooling**: `node:20-alpine` (`Dockerfile`) using deterministic `npm ci` against `package-lock.json` (`react`, `vite`, `tailwindcss`, `oxlint`).

## Dependency Separation & Pinned Versions

| File | Scope | Notes |
| --- | --- | --- |
| [backend/requirements.txt](file:///d:/Downloads/erflow_project/backend/requirements.txt) | **Production ML Backend** | FastAPI `0.141.1`, Uvicorn `0.52.3`, Pydantic `2.13.4`, NumPy `2.4.6`, Pandas `3.0.5`, SciPy `1.17.1`, scikit-learn `1.6.1`, XGBoost `2.1.4`, Joblib `1.4.2`, h5py `3.14.0`, SQLAlchemy `2.1.10`, Alembic `1.20.1`, psycopg2-binary `2.9.9`, Argon2-CFFI `25.1.0`, PyJWT `2.13.0`. Excludes TensorFlow/Keras/PyTorch/ChromaDB/pytest. |
| [chatbot/requirements.txt](file:///d:/Downloads/erflow_project/chatbot/requirements.txt) | **Production Chatbot & RAG** | FastAPI `0.141.1`, Uvicorn `0.52.3`, Pydantic `2.13.4`, HTTPX `0.28.1`, PyJWT `2.13.0`, NumPy `2.4.6`, ChromaDB `1.5.9`, Sentence-Transformers `6.0.1`, PyTorch `2.13.0`. Excludes ML backend inference packages and pytest. |
| [requirements-train.txt](file:///d:/Downloads/erflow_project/requirements-train.txt) | **ML Training & Evaluation** | Extends `backend/requirements.txt` with `tensorflow==2.21.0` and `keras==3.15.0` for LSTM training and `.keras` checkpoint authoring. |
| [requirements-dev.txt](file:///d:/Downloads/erflow_project/requirements-dev.txt) | **Local Dev & CI Testing** | Combines `backend/requirements.txt`, `chatbot/requirements.txt`, and `pytest==9.1.1`. |
| [requirements.txt](file:///d:/Downloads/erflow_project/requirements.txt) | **Monolith Runtime Entrypoint** | References `-r backend/requirements.txt` and `-r chatbot/requirements.txt` with shared exact pins (zero version drift). |

## Model Training Provenance & Serialization Compatibility

Recorded in [ARTIFACT_MANIFEST.json](file:///d:/Downloads/erflow_project/backend/artifacts/ARTIFACT_MANIFEST.json) and [ml_model/ARTIFACT_MANIFEST.json](file:///d:/Downloads/erflow_project/ml_model/ARTIFACT_MANIFEST.json):

| Model / Artifact | Original Training Library | Verified Production Serialization | Compatibility Notes |
| --- | --- | --- | --- |
| `final_xgb_regressor.pkl` | XGBoost (booster `[2,1,4]`) | `xgboost==2.1.4` (`Booster.save_model` JSON roundtrip -> `joblib.dump`) | Verified `0.0` prediction & TreeSHAP diff; eliminates XGBoost pickle warning. |
| `final_xgb_classifier.pkl` | XGBoost (booster `[2,1,4]`) | `xgboost==2.1.4` (`Booster.save_model` JSON roundtrip -> `joblib.dump`) | Verified `0.0` max probability & TreeSHAP diff; exact `classes_` parity. |
| `preprocessor_reg.pkl`, `label_encoder.pkl` | `scikit-learn==1.6.1` | `scikit-learn==1.6.1` | Loaded with named `pandas.DataFrame` (`feature_names_in_` preserved). |
| `kmeans_model.joblib`, `pca_model.joblib`, `unsupervised_scaler.joblib` | `scikit-learn==1.5.0` | `scikit-learn==1.6.1` (re-serialized after bit-exact verification) | Verified `0.0` diff on scaled features, K-Means labels/distances, and PCA projections; resolves `InconsistentVersionWarning`. |
| `er_patient_arrival_lstm.keras` + scalers | `keras==3.13.2`, `scikit-learn==1.6.1` | Pure `h5py` + `zipfile` + `numpy` (`LSTMWeights`) | Runtime backend extracts HDF5 layer weights directly without TensorFlow/Keras. |

## Verification & Dependency Update Procedure

1. **Verify Active Environment & Artifacts**:
   ```bash
   python scripts/verify_environment.py --scope all
   ```
   (Use `--scope backend` or `--scope chatbot` inside isolated service containers.)
2. **Updating Any Pinned ML or Runtime Package**:
   - Update exact pin(s) identically across `backend/requirements.txt`, `chatbot/requirements.txt`, `requirements-dev.txt`, and `requirements-train.txt`.
   - Rebuild an isolated virtual environment (`python -m venv .venv && pip install -r requirements-dev.txt`) and run `python scripts/verify_environment.py --scope all`.
   - Confirm **zero** `InconsistentVersionWarning`, XGBoost serialization warnings, or feature-name mismatch warnings.
   - Re-run backend (`pytest backend/tests`), chatbot (`pytest chatbot/tests`), LSTM evaluation (`python -m backend.utils.lstm_evaluation`), and frontend (`npm run lint && npm run build && node --test tests/*.test.js`).
   - If upgrading `scikit-learn` or `xgboost`, verify numerical equivalence before re-exporting model serialization envelopes and regenerating `ARTIFACT_MANIFEST.json`.

> **Environment Note**: In offline/sandboxed environments without outbound PyPI network access, clean remote wheel downloads cannot run from PyPI; verify package resolution and artifact parity via `scripts/verify_environment.py` and offline `pip check`.
