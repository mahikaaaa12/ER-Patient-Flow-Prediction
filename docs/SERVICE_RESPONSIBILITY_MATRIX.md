# ERFlow Service Responsibility Matrix & Architecture Boundary

**Effective Version:** Phase 2 Architectural Separation  
**Authoritative ML Backend:** [`backend/main.py`](../backend/main.py) (default port `8000`)  
**Conversational & RAG Assistant:** [`chatbot/main.py`](../chatbot/main.py) (default port `8001`)  
**Frontend Client:** [`src/services/api.js`](../src/services/api.js) (default dev port `5173`)

---

## 1. Service Ownership Matrix

| Responsibility / Capability | Owner Service | Authoritative Implementation | Notes / Contracts |
|---|---|---|---|
| **ML Artifact Loading** (`.pkl`, `.joblib`, `.keras`, scalers) | **Main Backend** | [`backend/services/artifact_loader.py`](../backend/services/artifact_loader.py) | Single source of artifact loading; zero artifact loading in `chatbot/`. |
| **Waiting-Time Prediction & TreeSHAP XAI** | **Main Backend** | [`backend/services/supervised_service.py`](../backend/services/supervised_service.py) | `POST /api/predict/waiting-time`; `+43.35` min un-centering + TreeSHAP factors. |
| **Crowding Risk Classification & TreeSHAP XAI** | **Main Backend** | [`backend/services/supervised_service.py`](../backend/services/supervised_service.py) | `POST /api/predict/crowding-risk`; probabilities sum checked in `validation.py`. |
| **LSTM Patient Arrival Forecasting (`24h`/`7d`/`30d`)** | **Main Backend** | [`backend/services/deep_learning_service.py`](../backend/services/deep_learning_service.py), [`history_provider.py`](../backend/services/history_provider.py) | `POST /api/forecast/arrivals`, `/api/predict/deep-learning`; strict REAL vs DEMO 168h history isolation. |
| **K-Means Flow Pattern Discovery + PCA** | **Main Backend** | [`backend/services/unsupervised_service.py`](../backend/services/unsupervised_service.py) | `POST /api/patterns/flow`; outputs `centroid_distance`, `distance_margin`, `similarity_score` (`confidence=None`). |
| **Hybrid K-Means & Statistical Surge Detection** | **Main Backend** | [`backend/services/unsupervised_service.py`](../backend/services/unsupervised_service.py) | `POST /api/surge/detect`; 3-signal attribution (`cluster_anomaly`, `statistical_anomaly`, `operational_threshold`). |
| **Aggregated Dashboard Overview** | **Main Backend** | [`backend/services/overview_service.py`](../backend/services/overview_service.py) | `GET/POST /api/dashboard/overview` |
| **ED Operations Orchestrator, Recommendations & Action Queue** | **Main Backend** | [`backend/services/orchestrator_service.py`](../backend/services/orchestrator_service.py), [`recommendation_engine.py`](../backend/services/recommendation_engine.py), [`action_queue_service.py`](../backend/services/action_queue_service.py) | `GET/POST /api/orchestrator/analyze`, `/api/operations/orchestrator`, `/api/orchestrator/action-queue` |
| **Model Telemetry, Latency & Validation Failures** | **Main Backend** | [`backend/services/monitoring_service.py`](../backend/services/monitoring_service.py) | `GET /api/monitoring`, `GET /api/health`, `GET /api/ready` |
| **Input / Output Validation & Sanitized Error Envelopes** | **Main Backend** | [`backend/config.py`](../backend/config.py), [`backend/utils/validation.py`](../backend/utils/validation.py) | Uniform `422` / `502` / `500` structured JSON responses. |
| **Conversation Session Memory & Context Isolation** | **Chatbot Service** | [`chatbot/app/chatbot/conversation_manager.py`](../chatbot/app/chatbot/conversation_manager.py) | Enforces `REAL` vs `DEMO` session isolation and `MAX_HISTORY_PER_SESSION`. |
| **Safety & Medical Scope Classification Gate** | **Chatbot Service** | [`chatbot/app/chatbot/safety_guard.py`](../chatbot/app/chatbot/safety_guard.py) | Rejects clinical diagnosis / medical treatment requests prior to routing. |
| **Intent Detection & Query Routing** | **Chatbot Service** | [`chatbot/app/chatbot/intent_detector.py`](../chatbot/app/chatbot/intent_detector.py), [`query_router.py`](../chatbot/app/chatbot/query_router.py) | Classifies `OPERATIONAL_PREDICTION`, `KNOWLEDGE_BASE`, and `GENERAL_CONVERSATIONAL`. |
| **RAG Knowledge Base & Semantic Retrieval** | **Chatbot Service** | [`chatbot/app/api/chat_routes.py`](../chatbot/app/api/chat_routes.py), [`backend/rag/`](../backend/rag/) | `POST /api/rag/query`; ChromaDB + `all-MiniLM-L6-v2` packaged inside chatbot image. |
| **Conversational Formatting & Source Distinction** | **Chatbot Service** | [`chatbot/app/chatbot/response_generator.py`](../chatbot/app/chatbot/response_generator.py) | Distinguishes `retrieved_knowledge`, `backend_prediction`, `stale_prediction`, and `service_unavailable`. |
| **Internal ML Backend HTTP Client** | **Chatbot Service** | [`chatbot/app/ml_service/backend_client.py`](../chatbot/app/ml_service/backend_client.py), [`model_adapters.py`](../chatbot/app/ml_service/model_adapters.py) | HTTP `httpx.Client` proxy with configurable URL, connect/read timeouts, bounded safe retries, `X-Request-ID`, and optional internal auth header. |

---

## 2. Inter-Service Communication Flow

```mermaid
flowchart LR
    UI["React Dashboard (port 5173)"] -->|"Direct ML / Orchestrator / Overview REST"| ML["Main ML Backend (port 8000)"]
    UI -->|"Chat & Knowledge REST (/api/chat)"| CB["Chatbot & RAG Service (port 8001)"]
    CB -->|"Internal HTTP Client (BackendAPIClient + X-Request-ID)"| ML
    CB -->|"Semantic Vector Search"| KB["ChromaDB + Knowledge Base Docs"]
    ML -->|"Loads & Serves"| ART["XGBoost / LSTM / K-Means+PCA / TreeSHAP"]
```

### Key Boundary Rules
1. **Zero Circular Dependencies:** `backend/main.py` does not import `chatbot/` modules, and `chatbot/` does not import `backend/services/` or load `.pkl`/`.joblib`/`.keras` files.
2. **No Duplicate Inference or Threshold Drift:** All surge detection thresholds, LSTM 168-hour history validation (`MISSING_HISTORY`), XGBoost `+43.35` min un-centering, TreeSHAP factors, and K-Means geometric similarity metrics execute **strictly once** inside `backend/services/`.
3. **Internal HTTP Resilience (`BackendAPIClient`):**
   - Configured via `BACKEND_API_BASE_URL` (Docker default `http://ml-backend:8000`), `BACKEND_CONNECT_TIMEOUT_SECONDS` (`3.0s`), `BACKEND_READ_TIMEOUT_SECONDS` (`15.0s`), `BACKEND_MAX_RETRIES` (`2`), `PREDICTION_STALE_SECONDS` (`300s`), and optional `BACKEND_INTERNAL_AUTH_TOKEN` (never logged or returned to clients).
   - Never retries deterministic `400`/`422` validation errors; retries only transient transport failures and `502`/`503`/`504` responses.
4. **Honest Unavailable & Staleness Semantics:** If `ml-backend` is offline, times out, returns `is_available: false` (e.g., missing 168h REAL LSTM history), or returns predictions older than `PREDICTION_STALE_SECONDS`, the chatbot explicitly communicates unavailability or staleness instead of generating mock/sine-wave numbers.

---

## 3. Deployment & Environment Variables

- **`ml-backend` (`backend/Dockerfile`):** Installs ML stack + artifacts, exposes `:8000`, healthcheck `GET /api/health`.
- **`chatbot` (`chatbot/Dockerfile`):** Installs lightweight FastAPI + HTTP client + ChromaDB/embeddings (no `ml_model/`, `xgboost`, or `tensorflow`/`keras`), starts after `ml-backend` passes `service_healthy` (`depends_on.condition: service_healthy`), targets `BACKEND_API_BASE_URL=http://ml-backend:8000`.
- **`frontend` (`Dockerfile`):** Nginx static build pointing `VITE_API_BASE_URL` to `:8000` and `VITE_CHATBOT_API_URL` to `:8001`. Internal tokens (`BACKEND_INTERNAL_AUTH_TOKEN`) are strictly excluded from frontend environment variables.
