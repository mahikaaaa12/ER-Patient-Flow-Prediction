# ERFlow Inference Concurrency & Resource Management

## Architecture Overview

ERFlow serves five coordinated ML/DL models through FastAPI (`backend/main.py`):

1. **Waiting Time Regressor** (`XGBRegressor` + scikit-learn `ColumnTransformer`)
2. **Crowding Risk Classifier** (`XGBClassifier` + `TreeExplainer` TreeSHAP attribution)
3. **Patient Flow Clustering** (`KMeans` + `PCA` + `StandardScaler`)
4. **Hybrid Surge Detector** (Statistical + K-Means distance thresholding)
5. **Patient Arrival Forecast** (`LSTMWeights` pure-NumPy 2-layer LSTM forward pass extracted from `.keras` artifact at startup)

### Thread Pools vs. Process Pools (GIL & Memory Analysis)

- **Shared Immutable Model Artifacts**: `artifact_loader.load_all()` loads all 5 models once during FastAPI `lifespan` startup into read-only in-memory structures (`.keras` weights extracted into contiguous NumPy arrays; scikit-learn / XGBoost / TreeSHAP objects).
- **Why Two Bounded `ThreadPoolExecutor` Pools**:
  - `XGBoost` C++/OpenMP kernels, `TreeSHAP`, `NumPy` BLAS/GEMM ops (`LSTMWeights.predict`), and `SciPy` linear algebra release the Python GIL during heavy numerical work, whereas Python pandas/column-transform preprocessing holds the GIL only briefly (~1–5 ms).
  - Using `ProcessPoolExecutor` would duplicate multi-hundred-MB model weights and Python runtime heaps across every worker process for 10–50 ms per-request CPU inference latency.
  - Using **two distinct bounded `ThreadPoolExecutor` instances** inside `ManagedInferenceExecutor` (`backend/services/inference_executor.py`) prevents thread-pool starvation deadlocks:
    - `request_pool` (`erflow_req`, bounded by `ERFLOW_INFERENCE_MAX_WORKERS`): executes top-level prediction and overview requests.
    - `overview_engine_pool` (`erflow_eng`, bounded by `ERFLOW_OVERVIEW_ENGINE_WORKERS`): executes the 4 parallel sub-engines (`forecast`, `crowding_risk`, `flow_pattern`, `surge_detection`) inside `OverviewService.get_overview()`.
- **Database Isolation**: Action Queue SQLAlchemy/PostgreSQL CRUD routes (`orchestrator_router.py`) run outside the ML request queue so high inference load cannot starve clinical action acknowledgements or resolutions.

## Environment Configuration

| Variable | Default | Description |
| --- | --- | --- |
| `ERFLOW_INFERENCE_MAX_WORKERS` | `max(2, min(4, cpu_count))` | Max concurrent worker threads in `request_pool`. |
| `ERFLOW_OVERVIEW_ENGINE_WORKERS` | `max(4, min(8, 2 * cpu_count))` | Max concurrent worker threads in `overview_engine_pool` for multi-engine overview fan-out. |
| `ERFLOW_MAX_PENDING_TASKS` | `16` | Maximum tasks permitted to wait in the bounded admission queue before immediate HTTP `429` overload rejection. |
| `ERFLOW_MAX_CONCURRENT_OVERVIEW` | `max(2, min(4, cpu_count))` | Hard concurrency limit for simultaneous 5-model `/api/dashboard/overview` and `/api/orchestrator/analyze` runs. |
| `ERFLOW_INFERENCE_REQUEST_TIMEOUT_SECONDS` | `15.0` | Maximum end-to-end execution budget for an individual request once dispatched (exceeding raises `504 Gateway Timeout`). |
| `ERFLOW_INFERENCE_QUEUE_TIMEOUT_SECONDS` | `2.0` | Maximum time a request may wait in the admission queue before returning `429 Too Many Requests` (`INFERENCE_QUEUE_TIMEOUT`). |
| `ERFLOW_ENGINE_TIMEOUT_SECONDS` | `8.0` | Per-engine deadline inside `OverviewService.get_overview()`; exceeding degrades only that engine to partial-failure fallback while returning healthy engines. |
| `ERFLOW_RETRY_AFTER_SECONDS` | `2` | `Retry-After` response header returned on `429` / `503` overload responses. |

## Failure, Overload & Cancellation Semantics

- **Bounded Admission & Overload Protection (`429 Too Many Requests` + `Retry-After`)**:
  - When `pending_tasks >= ERFLOW_MAX_PENDING_TASKS` or waiting exceeds `ERFLOW_INFERENCE_QUEUE_TIMEOUT_SECONDS`, `ManagedInferenceExecutor.run_async` rejects cleanly without queuing unbounded work and increments `rejected_requests`.
- **Execution Timeouts**:
  - **Single-model endpoints**: return structured `504 Gateway Timeout` (`INFERENCE_EXECUTION_TIMEOUT`) and record per-model `timeout_count` in `MLMonitoringService`.
  - **Aggregated overview (`OverviewService.get_overview`)**: individual slow sub-engines hit `ERFLOW_ENGINE_TIMEOUT_SECONDS`, mark `engine_status[engine] = "timeout"`, and return degraded fallback data alongside healthy sub-engines (`status: DEGRADED`).
- **Cooperative Cancellation**:
  - Each dispatched request binds a thread-local `InferenceExecutionContext` with `cancel_event` and `deadline_monotonic`.
  - Client disconnects (`request.is_disconnected()`) or `asyncio.CancelledError` trigger `cancel_event.set()`, aborting unstarted sub-steps cleanly without leaking queued work or pool slots.
- **Graceful Lifecycle (`backend/main.py`)**:
  - FastAPI `lifespan` initializes `inference_executor.startup(reload_config=True)` alongside `artifact_loader.load_all()`.
  - Shutdown calls `inference_executor.shutdown(wait=True, cancel_futures=True)`, immediately returning `503 Service Unavailable` (`SERVICE_SHUTTING_DOWN`) for late requests while draining active tasks cleanly.

## Observability

Concurrency telemetry is exposed via `/api/health`, `/api/monitoring`, and `/api/admin/monitoring` under `"concurrency"`:

- `active_tasks`, `pending_tasks`, `active_overview_tasks`, `active_engine_tasks`
- `completed_requests`, `rejected_requests`, `queue_timeout_count`, `timeout_count`, `engine_timeout_count`, `cancelled_requests`, `failed_requests`
- `avg_queue_wait_ms`, `avg_execution_ms`, `is_shutting_down`, `pool_initialized`, and active `limits`.
