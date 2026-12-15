from contextlib import asynccontextmanager
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import sys
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from .utils.request_context import (
    RequestIdLogFilter,
    get_request_id,
    normalize_request_id,
    reset_request_id,
    set_request_id,
)
from .utils.validation import (
    ModelOutputValidationError,
    StructuredValidationError,
    build_structured_error_payload,
    default_error_code_for_status,
    sanitize_error_message,
)

from .auth.config import get_auth_config
from .auth.dependencies import require_any_permission
from .auth.rbac import Permission, role_has_permission
from .auth.service import auth_service
from .services.artifact_loader import artifact_loader
from .services.inference_executor import (
    InferenceCancelledError,
    InferenceOverloadError,
    InferenceTimeoutError,
    inference_executor,
)
from .services.monitoring_service import monitoring_service
from .routers import (
    supervised_router,
    unsupervised_router,
    deep_learning_router,
    overview_router,
    orchestrator_router,
    auth_router,
    facility_router,
    history_router,
)

# Configure structured logging with request correlation ID filter
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [req:%(request_id)s] %(name)s: %(message)s"
)
_req_log_filter = RequestIdLogFilter()
logging.getLogger().addFilter(_req_log_filter)
for _handler in logging.getLogger().handlers:
    _handler.addFilter(_req_log_filter)
logger = logging.getLogger("erflow.backend")


def _load_local_env_defaults() -> None:
    """Load root or backend .env into os.environ (setdefault only) outside pytest runs."""
    if "pytest" in sys.modules or os.getenv("PYTEST_CURRENT_TEST"):
        return
    root_dir = Path(__file__).resolve().parent.parent
    for env_path in (root_dir / ".env", root_dir / "backend" / ".env"):
        if not env_path.is_file():
            continue
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and not os.getenv(key):
                os.environ[key] = val


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Validate security config, initialize bounded inference executors, and load ML artifacts on startup."""
    _load_local_env_defaults()
    logger.info("Initializing ERFlow ML Inference Backend...")
    get_auth_config()
    try:
        auth_service.bootstrap_super_admin_from_env()
    except Exception as boot_exc:
        logger.warning("Skipping startup Super Admin bootstrap: %s", boot_exc)
    inference_executor.startup(reload_config=True)
    try:
        artifact_loader.load_all()
        logger.info("All authoritative ML model artifacts loaded and verified.")
    except Exception as e:
        # Keep Main API, Authentication, Registration, and Action Queue available even when ML models fail to load.
        artifact_loader.is_loaded = False
        artifact_loader.last_load_error = str(e)
        logger.error("ML model initialization failed during startup (continuing in auth/API degraded mode): %s", e, exc_info=True)
    try:
        yield
    finally:
        logger.info("Shutting down ERFlow ML Inference Backend...")
        inference_executor.shutdown(wait=True, cancel_futures=True)
        logger.info("Shutting down ERFlow ML Inference Backend.")


app = FastAPI(
    title="ERFlow ML Inference API",
    description="Backend API serving Supervised (XGBoost), Deep Learning (LSTM), and Unsupervised/Hybrid (K-Means + PCA and Hybrid Statistical Surge Detector) models for emergency department operations.",
    version="1.0.0",
    lifespan=lifespan
)

import os

# Flexible, environment-driven CORS configuration
raw_origins = (
    os.getenv("ALLOWED_ORIGINS") or 
    os.getenv("CORS_ORIGINS") or 
    os.getenv("FRONTEND_URL") or 
    ""
)

default_local_origins = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:5174",
    "http://127.0.0.1:5174",
    "http://localhost:5175",
    "http://127.0.0.1:5175",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:8000",
    "https://erflow-frontend.onrender.com",
]

app_env_name = (os.getenv("APP_ENV") or os.getenv("ENVIRONMENT") or "development").strip().lower()
is_prod_like = app_env_name in ("production", "staging")

if raw_origins:
    env_origins = [o.strip().rstrip("/") for o in raw_origins.split(",") if o.strip()]
    if "*" in env_origins:
        allowed_origins = ["*"]
        allow_credentials = False
    else:
        # Merge configured production frontend URLs with local dev fallback
        allowed_origins = list(dict.fromkeys(env_origins + default_local_origins))
        allow_credentials = True
else:
    allowed_origins = default_local_origins
    allow_credentials = True

cors_origin_regex = (
    r"https://.*\.onrender\.com"
    if is_prod_like
    else r"^(https://.*\.onrender\.com|http://(localhost|127\.0\.0\.1):(3000|517[3-9]))$"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_origin_regex=cors_origin_regex,
    allow_credentials=allow_credentials,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID", "Retry-After"],
)


@app.middleware("http")
async def correlation_id_middleware(request: Request, call_next):
    """Attach a normalized X-Request-ID to every request context, log record, and HTTP response."""
    req_id = normalize_request_id(request.headers.get("X-Request-ID"), prefix="req")
    request.state.request_id = req_id
    token = set_request_id(req_id)
    try:
        response = await call_next(request)
        response.headers["X-Request-ID"] = req_id
        return response
    finally:
        reset_request_id(token)

# Include Auth, Facility RBAC, and authoritative ML API Routers (zero dependency on chatbot microservice)
app.include_router(auth_router)
app.include_router(facility_router)
app.include_router(history_router)
app.include_router(supervised_router)
app.include_router(unsupervised_router)
app.include_router(deep_learning_router)
app.include_router(overview_router)
app.include_router(orchestrator_router)


def _resolve_req_id(request: Request) -> str:
    return (
        getattr(request.state, "request_id", None)
        or get_request_id()
        or normalize_request_id(request.headers.get("X-Request-ID"), prefix="req")
    )


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    """Normalize all HTTPException responses across 4xx/5xx codes into the canonical error envelope."""
    req_id = _resolve_req_id(request)
    status_code = int(exc.status_code)
    headers = dict(exc.headers or {})
    headers["X-Request-ID"] = req_id

    raw_detail = exc.detail
    if isinstance(raw_detail, dict):
        nested_err = raw_detail.get("error") if isinstance(raw_detail.get("error"), dict) else {}
        error_code = str(
            nested_err.get("code")
            or raw_detail.get("error_code")
            or default_error_code_for_status(status_code)
        )
        field = str(nested_err.get("field") or raw_detail.get("field") or "request")
        message = str(
            nested_err.get("message")
            or raw_detail.get("message")
            or raw_detail.get("detail")
            or default_error_code_for_status(status_code)
        )
        raw_errors = nested_err.get("details") or raw_detail.get("errors")
        errors = raw_errors if isinstance(raw_errors, list) else None
    else:
        error_code = default_error_code_for_status(status_code)
        field = "request"
        if status_code >= 500 and error_code == "INTERNAL_SERVER_ERROR":
            logger.error(
                "Internal HTTP 500 intercepted at %s (request_id=%s): %s",
                request.url.path,
                req_id,
                raw_detail,
            )
            message = "An internal error occurred while processing the request. Please try again later."
        else:
            message = str(raw_detail or default_error_code_for_status(status_code))
        errors = None

    return JSONResponse(
        status_code=status_code,
        headers=headers,
        content=build_structured_error_payload(
            error_code=error_code,
            field=field,
            message=message,
            http_status=status_code,
            errors=errors,
            request_id=req_id,
        ),
    )


@app.exception_handler(RequestValidationError)
async def request_validation_exception_handler(request: Request, exc: RequestValidationError):
    """Return structured, sanitized 422 payloads for schema validation errors."""
    req_id = _resolve_req_id(request)
    formatted_errors = []
    primary_field = "request"
    primary_message = "One or more operational input fields are invalid."
    primary_code = "VALIDATION_ERROR"

    for idx, err in enumerate(exc.errors()):
        loc = [str(part) for part in err.get("loc", []) if str(part) not in {"body", "query", "path"}]
        field_name = ".".join(loc) if loc else "request"
        raw_msg = str(err.get("msg", "Invalid input value"))
        clean_msg = sanitize_error_message(raw_msg)
        err_type = str(err.get("type", "validation_error"))
        code = "NULL_FIELD_NOT_ALLOWED" if "null" in clean_msg.lower() else f"INVALID_{err_type.upper()}"
        formatted_errors.append({
            "code": code,
            "error_code": code,
            "field": field_name,
            "message": clean_msg,
        })
        if idx == 0:
            primary_field = field_name
            primary_message = clean_msg
            primary_code = code

    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        headers={"X-Request-ID": req_id},
        content=build_structured_error_payload(
            error_code=primary_code,
            field=primary_field,
            message=primary_message,
            http_status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            errors=formatted_errors,
            request_id=req_id,
        ),
    )


@app.exception_handler(StructuredValidationError)
async def structured_validation_exception_handler(request: Request, exc: StructuredValidationError):
    """Return structured error payload for explicit domain/parameter validation failures."""
    req_id = _resolve_req_id(request)
    return JSONResponse(
        status_code=exc.http_status,
        headers={"X-Request-ID": req_id},
        content=build_structured_error_payload(
            error_code=exc.error_code,
            field=exc.field,
            message=exc.message,
            http_status=exc.http_status,
            errors=exc.errors,
            request_id=req_id,
        ),
    )


@app.exception_handler(ModelOutputValidationError)
async def model_output_validation_exception_handler(request: Request, exc: ModelOutputValidationError):
    """Return sanitized 502 payload when model output validation fails."""
    req_id = _resolve_req_id(request)
    logger.error(
        "Model output validation failed for %s at %s (request_id=%s): %s",
        exc.model_key,
        request.url.path,
        req_id,
        exc.error_code,
    )
    return JSONResponse(
        status_code=exc.http_status,
        headers={"X-Request-ID": req_id},
        content=build_structured_error_payload(
            error_code=exc.error_code,
            field=exc.field,
            message=exc.message,
            http_status=exc.http_status,
            request_id=req_id,
        ),
    )


@app.exception_handler(InferenceOverloadError)
async def inference_overload_exception_handler(request: Request, exc: InferenceOverloadError):
    """Return explicit 429/503 with Retry-After when bounded inference queue or overview capacity is saturated."""
    req_id = _resolve_req_id(request)
    logger.warning(
        "Inference capacity limit at %s (request_id=%s): %s (%s)",
        request.url.path,
        req_id,
        exc.error_code,
        exc.status_code,
    )
    return JSONResponse(
        status_code=exc.status_code,
        headers={"Retry-After": str(exc.retry_after_seconds), "X-Request-ID": req_id},
        content=build_structured_error_payload(
            error_code=exc.error_code,
            field="concurrency",
            message=str(exc),
            http_status=exc.status_code,
            request_id=req_id,
        ),
    )


@app.exception_handler(InferenceTimeoutError)
async def inference_timeout_exception_handler(request: Request, exc: InferenceTimeoutError):
    """Return 504 Gateway Timeout when inference exceeds its bounded execution budget."""
    req_id = _resolve_req_id(request)
    logger.warning("Inference execution timeout at %s (request_id=%s): %s", request.url.path, req_id, exc)
    return JSONResponse(
        status_code=status.HTTP_504_GATEWAY_TIMEOUT,
        headers={"X-Request-ID": req_id},
        content=build_structured_error_payload(
            error_code=exc.error_code,
            field="timeout",
            message=str(exc),
            http_status=status.HTTP_504_GATEWAY_TIMEOUT,
            request_id=req_id,
        ),
    )


@app.exception_handler(InferenceCancelledError)
async def inference_cancelled_exception_handler(request: Request, exc: InferenceCancelledError):
    """Return clean 499 status payload when an inference request is cancelled or client disconnects."""
    req_id = _resolve_req_id(request)
    logger.info("Inference cancelled at %s (request_id=%s): %s", request.url.path, req_id, exc)
    return JSONResponse(
        status_code=499,
        headers={"X-Request-ID": req_id},
        content=build_structured_error_payload(
            error_code=exc.error_code,
            field="request",
            message=str(exc),
            http_status=499,
            request_id=req_id,
        ),
    )


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """Global catch-all exception handler to avoid exposing raw tracebacks, paths, or secrets."""
    req_id = _resolve_req_id(request)
    logger.error(
        "Unhandled server error at %s (request_id=%s): %s",
        request.url.path,
        req_id,
        exc,
        exc_info=True,
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        headers={"X-Request-ID": req_id},
        content=build_structured_error_payload(
            error_code="INTERNAL_SERVER_ERROR",
            field="server",
            message="An unexpected internal service error occurred. Please check input parameters or retry.",
            http_status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            request_id=req_id,
        ),
    )


@app.get("/api/ready", tags=["System"])
async def readiness_check():
    """Lightweight readiness probe verifying ML model and database availability for zero-cold-start requests."""
    from .services.action_queue_service import action_queue_service

    db_health = action_queue_service.check_health()
    models_ready = bool(artifact_loader.is_loaded)
    is_ready = models_ready and bool(db_health.get("connected", False))
    if not is_ready:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "ready": False,
                "status": "initializing" if not models_ready else "degraded",
                "message": (
                    "ML inference engines are currently loading into memory."
                    if not models_ready
                    else "Action queue database is unavailable."
                ),
                "database": db_health,
            }
        )
    return {
        "ready": True,
        "status": "ready",
        "message": "ML inference engines and action queue database are fully operational.",
        "database": db_health,
    }


@app.get("/api/health", tags=["System"])
async def health_check():
    """Verify backend health, authentication/database connectivity, and ML model loading status independently."""
    from .services.action_queue_service import action_queue_service

    is_ready = bool(artifact_loader.is_loaded)
    db_health = action_queue_service.check_health()
    auth_health = auth_service.check_health()
    monitoring_report = monitoring_service.get_monitoring_report()

    model_health_map = {
        key: item.get("health_status", "UNKNOWN")
        for key, item in monitoring_report.items()
    }
    health_vals = list(model_health_map.values())
    if not is_ready or artifact_loader.last_load_error:
        prediction_status = "UNAVAILABLE"
        ml_models_status = "UNAVAILABLE"
    elif not artifact_loader.manifest_verified or any(v == "VALIDATION_FAILED" for v in health_vals):
        prediction_status = "DEGRADED"
        ml_models_status = "DEGRADED"
    elif any(v == "UNAVAILABLE" for v in health_vals) or any(v == "DEGRADED" for v in health_vals):
        prediction_status = "DEGRADED"
        ml_models_status = "DEGRADED"
    elif health_vals and all(v == "AVAILABLE" for v in health_vals):
        prediction_status = "AVAILABLE"
        ml_models_status = "AVAILABLE"
    else:
        prediction_status = "UNKNOWN"
        ml_models_status = "UNKNOWN"

    db_connected = bool(db_health.get("connected", False))
    auth_available = bool(auth_health.get("available", False))

    services_summary = {
        "main_api": {
            "status": "AVAILABLE",
            "detail": "ERFlow Core FastAPI server is responding.",
        },
        "auth_service": {
            "status": "AVAILABLE" if auth_available else "UNAVAILABLE",
            "detail": (
                "Authentication and role governance service is operational."
                if auth_available
                else (auth_health.get("error") or "Authentication database is unreachable.")
            ),
        },
        "prediction_services": {
            "status": prediction_status,
            "detail": (
                "All ML prediction pipelines are initialized and operational."
                if prediction_status == "AVAILABLE"
                else (
                    "One or more ML prediction models are degraded or awaiting recovery."
                    if prediction_status == "DEGRADED"
                    else (
                        "ML prediction services are currently unavailable."
                        if prediction_status == "UNAVAILABLE"
                        else "Prediction service health status is unknown."
                    )
                )
            ),
        },
        "ml_models": {
            "status": ml_models_status,
            "verified_count": sum(1 for v in health_vals if v == "AVAILABLE"),
            "total_count": len(health_vals),
        },
        "database": {
            "status": "AVAILABLE" if db_connected else "UNAVAILABLE",
            "connected": db_connected,
        },
    }

    return {
        "ready": is_ready and db_connected,
        "status": "healthy" if (is_ready and db_connected and prediction_status == "AVAILABLE") else ("degraded" if (db_connected or auth_available) else "unavailable"),
        "service": "ERFlow ML Inference Engine",
        "services": services_summary,
        "ml_model_available": is_ready,
        "artifacts_loaded": is_ready,
        "manifest_verified": bool(artifact_loader.manifest_verified),
        "manifest_version": artifact_loader.manifest.manifest_version if artifact_loader.manifest else None,
        "last_loaded_at": artifact_loader.last_loaded_at,
        "model_versions": (
            {m.monitoring_key: m.model_version for m in artifact_loader.manifest.models.values()}
            if artifact_loader.manifest
            else {}
        ),
        "model_health": model_health_map,
        "database": db_health,

        "registered_models": [
            "waiting_time_model",
            "crowding_model",
            "high_demand_model",
            "flow_pattern_model",
            "patient_volume_model"
        ],
        "monitoring": monitoring_report,
        "concurrency": inference_executor.get_concurrency_metrics(),
        "models": {
            "supervised": {
                "waiting_time_model": artifact_loader.xgb_regressor is not None,
                "crowding_model": artifact_loader.xgb_classifier is not None,
                "xgboost_regressor": artifact_loader.xgb_regressor is not None,
                "xgboost_classifier": artifact_loader.xgb_classifier is not None,
                "preprocessor": artifact_loader.supervised_preprocessor is not None,
                "label_encoder": artifact_loader.label_encoder is not None,
            },
            "unsupervised": {
                "flow_pattern_model": artifact_loader.kmeans_model is not None,
                "high_demand_model": (
                    artifact_loader.kmeans_model is not None
                    and artifact_loader.unsupervised_scaler is not None
                ),
                "kmeans_clusterer": artifact_loader.kmeans_model is not None,
                "scaler": artifact_loader.unsupervised_scaler is not None,
                "pca_projector": artifact_loader.pca_model is not None,
                "cluster_profiles_loaded": len(artifact_loader.cluster_profiles) > 0,
                "hybrid_surge_detector": (
                    artifact_loader.kmeans_model is not None
                    and artifact_loader.unsupervised_scaler is not None
                ),
            },
            "deep_learning": {
                "patient_volume_model": artifact_loader.ridge_forecaster is not None,
                "statistical_direct_ridge": artifact_loader.ridge_forecaster is not None,
                "lstm_keras_model": artifact_loader.lstm_model is not None,
                "feature_scaler": artifact_loader.lstm_feature_scaler is not None,
                "target_scaler": artifact_loader.lstm_target_scaler is not None,
                "config_loaded": len(artifact_loader.lstm_config) > 0,
            },
        },
    }


@app.get("/api/monitoring", tags=["System"])
async def get_monitoring_report(
    _principal=Depends(require_any_permission(Permission.MONITORING_VIEW, Permission.MONITORING_ADMIN_VIEW)),
):
    """Returns telemetry metrics, model health, input drift analysis, and system alerts."""
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "manifest_verified": bool(artifact_loader.manifest_verified),
        "manifest_version": artifact_loader.manifest.manifest_version if artifact_loader.manifest else None,
        "last_loaded_at": artifact_loader.last_loaded_at,
        "models": monitoring_service.get_monitoring_report(),
        "alerts": monitoring_service.get_system_alerts(),
        "concurrency": inference_executor.get_concurrency_metrics(),
    }


@app.get("/api/models/metadata", tags=["System"])
async def list_models_metadata(
    principal=Depends(require_any_permission(Permission.MONITORING_VIEW, Permission.MONITORING_ADMIN_VIEW)),
):
    """
    Authorized model artifact manifest and provenance inspection endpoint.
    Exposes internal artifact keys/full SHA-256 digests only to administrator monitoring roles.
    """
    is_admin = bool(
        principal.is_admin
        or (principal.user is not None and role_has_permission(principal.user.role, Permission.MONITORING_ADMIN_VIEW))
    )
    return artifact_loader.get_all_models_metadata(include_internal=is_admin)


@app.get("/api/models/{model_identifier}/metadata", tags=["System"])
async def get_single_model_metadata(
    model_identifier: str,
    principal=Depends(require_any_permission(Permission.MONITORING_VIEW, Permission.MONITORING_ADMIN_VIEW)),
):
    """Inspect verified manifest metadata for a specific model ID or monitoring key."""
    is_admin = bool(
        principal.is_admin
        or (principal.user is not None and role_has_permission(principal.user.role, Permission.MONITORING_ADMIN_VIEW))
    )
    meta = artifact_loader.get_model_metadata(model_identifier, include_internal=is_admin)
    if meta is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=build_structured_error_payload(
                error_code="MODEL_NOT_FOUND",
                field="model_identifier",
                message=f"Model metadata for '{sanitize_error_message(model_identifier)}' was not found.",
                http_status=status.HTTP_404_NOT_FOUND,
            ),
        )
    return {
        "manifest_verified": bool(artifact_loader.manifest_verified),
        "manifest_version": artifact_loader.manifest.manifest_version if artifact_loader.manifest else None,
        "model": meta,
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("backend.main:app", host="0.0.0.0", port=8000, reload=True)
