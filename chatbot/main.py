import asyncio
import logging
from contextlib import asynccontextmanager
import os
from pathlib import Path
import sys
import threading
import uvicorn

# Ensure both chatbot/ and repository root are importable regardless of launch directory
_CHATBOT_ROOT = Path(__file__).resolve().parent
_PROJECT_ROOT = _CHATBOT_ROOT.parent
for _p in (str(_PROJECT_ROOT), str(_CHATBOT_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from app.api.chat_routes import router as chat_router
from app.core.auth import validate_startup_auth_config
from app.core.config import settings
from app.core.error_handling import (
    build_error_payload,
    default_error_code_for_status,
    get_request_id,
    normalize_request_id,
    reset_request_id,
    sanitize_error_message,
    set_request_id,
)
from app.core.logging_config import setup_logging
from app.ml_service.backend_client import backend_client
from app.ml_service.model_adapters import load_real_models
from app.ml_service.model_registry import model_registry

# Initialize logging configuration
setup_logging()
logger = logging.getLogger("chatbot.main")


def _prewarm_rag_background() -> None:
    """Best-effort background warmup so the first RAG query avoids cold embedding latency."""
    try:
        from backend.rag.rag_service import rag_service as _rag
        if _rag is not None:
            store = getattr(getattr(_rag, "retriever", None), "store", None)
            embedder = getattr(store, "embedder", None)
            if embedder is not None and hasattr(embedder, "load_model"):
                embedder.load_model()
            logger.info("Background RAG knowledge base & embedding pre-warm completed.")
    except Exception as exc:
        logger.warning("Background RAG pre-warm skipped/degraded (%s): %s", type(exc).__name__, exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    mode_str = "MOCK MODE (DEVELOPMENT PIPELINE)" if (settings.USE_MOCK_MODE or settings.USE_MOCK_MODELS) else "REAL MODEL PROXY MODE"
    auth_diag = validate_startup_auth_config()
    logger.info(
        "Starting %s in [%s] targeting ML backend %s (jwt_configured=%s, internal_token_configured=%s, strict_introspection=%s)...",
        settings.APP_NAME,
        mode_str,
        backend_client.base_url,
        auth_diag["jwt_configured"],
        auth_diag["internal_token_configured"],
        auth_diag["strict_introspection"],
    )

    if not (settings.USE_MOCK_MODE or settings.USE_MOCK_MODELS):
        load_real_models()

    if settings.RAG_ENABLED:
        threading.Thread(target=_prewarm_rag_background, name="rag-prewarm", daemon=True).start()

    registered = model_registry.list_models()
    logger.info("[%s] Registered backend proxy adapters: %s (Count: %d)", mode_str, registered, len(registered))
    yield
    logger.info("Shutting down %s...", settings.APP_NAME)


app = FastAPI(
    title=settings.APP_NAME,
    description=(
        "ERFlow Conversational & RAG Assistant Microservice. "
        "Owns conversation memory, knowledge-base retrieval, safety classification, "
        "and response formatting while delegating all ML inference to the authoritative ML Backend."
    ),
    version="0.2.0",
    lifespan=lifespan,
)

# Flexible, environment-driven CORS configuration
raw_origins = (
    os.getenv("ALLOWED_ORIGINS")
    or os.getenv("CORS_ORIGINS")
    or os.getenv("FRONTEND_URL")
    or ""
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
    "http://localhost:8001",
    "https://erflow-frontend.onrender.com",
]

_cb_env = (os.getenv("APP_ENV") or os.getenv("ENVIRONMENT") or settings.APP_ENV or "development").strip().lower()
_cb_prod_like = _cb_env in ("production", "staging")

if raw_origins:
    env_origins = [o.strip().rstrip("/") for o in raw_origins.split(",") if o.strip()]
    if "*" in env_origins:
        allowed_origins = ["*"]
        allow_credentials = False
    else:
        allowed_origins = list(dict.fromkeys(env_origins + default_local_origins))
        allow_credentials = True
else:
    allowed_origins = default_local_origins
    allow_credentials = True

_cb_origin_regex = (
    r"https://.*\.onrender\.com"
    if _cb_prod_like
    else r"^(https://.*\.onrender\.com|http://(localhost|127\.0\.0\.1):(3000|517[3-9]))$"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_origin_regex=_cb_origin_regex,
    allow_credentials=allow_credentials,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID", "Retry-After"],
)


def _resolve_req_id(request: Request) -> str:
    return (
        getattr(request.state, "request_id", None)
        or get_request_id()
        or normalize_request_id(request.headers.get("X-Request-ID"), prefix="cb")
    )


@app.middleware("http")
async def correlation_id_middleware(request: Request, call_next):
    """Attach a normalized X-Request-ID across chatbot logs, backend proxy calls, and responses."""
    req_id = normalize_request_id(request.headers.get("X-Request-ID"), prefix="cb")
    request.state.request_id = req_id
    token = set_request_id(req_id)
    try:
        response = await call_next(request)
        response.headers["X-Request-ID"] = req_id
        return response
    finally:
        reset_request_id(token)


@app.exception_handler(StarletteHTTPException)
async def chatbot_http_exception_handler(request: Request, exc: StarletteHTTPException):
    """Normalize all chatbot HTTPException responses into the canonical error envelope."""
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
                "Internal HTTP 500 in chatbot at %s (request_id=%s): %s",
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
        content=build_error_payload(
            error_code=error_code,
            field=field,
            message=message,
            http_status=status_code,
            errors=errors,
            request_id=req_id,
        ),
    )


@app.exception_handler(RequestValidationError)
async def chatbot_validation_exception_handler(request: Request, exc: RequestValidationError):
    """Return canonical, sanitized 422 payload for chatbot schema validation failures."""
    req_id = _resolve_req_id(request)
    formatted_errors = []
    primary_field = "request"
    primary_message = "One or more request fields are invalid."
    primary_code = "VALIDATION_ERROR"

    for idx, err in enumerate(exc.errors()):
        loc = [str(part) for part in err.get("loc", []) if str(part) not in {"body", "query", "path"}]
        field_name = ".".join(loc) if loc else "request"
        clean_msg = sanitize_error_message(str(err.get("msg", "Invalid input value")), fallback="Invalid input value.")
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
        content=build_error_payload(
            error_code=primary_code,
            field=primary_field,
            message=primary_message,
            http_status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            errors=formatted_errors,
            request_id=req_id,
        ),
    )


@app.exception_handler(Exception)
async def chatbot_global_exception_handler(request: Request, exc: Exception):
    """Catch-all chatbot exception handler preventing leakage of tracebacks, paths, or secrets."""
    req_id = _resolve_req_id(request)
    logger.error(
        "Unhandled chatbot server error at %s (request_id=%s): %s",
        request.url.path,
        req_id,
        exc,
        exc_info=True,
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        headers={"X-Request-ID": req_id},
        content=build_error_payload(
            error_code="INTERNAL_SERVER_ERROR",
            field="server",
            message="An internal error occurred while processing the request. Please try again later.",
            http_status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            request_id=req_id,
        ),
    )

# Register Chatbot & RAG API routes ONLY (authoritative ML prediction routes belong exclusively to backend/)
app.include_router(chat_router, prefix="/api")


@app.get("/health", tags=["Health"])
@app.get("/api/health", tags=["Health"])
@app.get("/api/chatbot/health", tags=["Health"])
async def global_health_check():
    """
    Chatbot microservice health endpoint.
    Reports local proxy/RAG/auth readiness and checks connectivity to the authoritative ML backend.
    Distinguishes degraded dependencies from process unavailability without exposing secrets.
    """
    registered = model_registry.list_models()
    has_unified = model_registry.get_unified_interface() is not None
    active_mode = "MOCK" if (settings.USE_MOCK_MODE or settings.USE_MOCK_MODELS) else "REAL"

    backend_health = await asyncio.to_thread(backend_client.check_health) if active_mode == "REAL" else None
    backend_available = bool(backend_health and backend_health.ok)
    backend_data = backend_health.data if (backend_available and isinstance(backend_health.data, dict)) else {}
    backend_models = backend_data.get("models", {}) if backend_available else {}
    backend_status = str(backend_data.get("status") or ("unavailable" if active_mode == "REAL" else "mock")).lower()

    rag_available = False
    rag_error = None
    if settings.RAG_ENABLED:
        try:
            from backend.rag.rag_service import rag_service as _rag
            rag_available = _rag is not None
        except Exception as err:
            rag_available = False
            rag_error = type(err).__name__

    auth_ok = False
    auth_diag = {"jwt_configured": False, "internal_token_configured": False}
    try:
        auth_diag = validate_startup_auth_config()
        auth_ok = True
    except Exception:
        auth_ok = False

    backend_auth_issue = bool(backend_health and backend_health.status_code in (401, 403))
    ml_models_healthy = (
        isinstance(backend_models, dict)
        and len(backend_models) > 0
        and any(bool(v) for v in backend_models.values())
    ) if backend_available else False
    if active_mode == "MOCK":
        overall_status = "healthy" if (len(registered) > 0 or has_unified) and auth_ok else "degraded"
    else:
        backend_fully_ok = backend_available and backend_status == "healthy" and not backend_auth_issue
        rag_ok = (not settings.RAG_ENABLED) or rag_available
        overall_status = "healthy" if (backend_fully_ok and rag_ok and auth_ok) else "degraded"

    return {
        "status": overall_status,
        "service": settings.APP_NAME,
        "service_role": "chatbot_and_rag",
        "environment": settings.APP_ENV,
        "mode": active_mode,
        "ml_mode": active_mode,
        "chatbot_available": True,
        "backend_url": backend_client.base_url,
        "backend_available": backend_available,
        "ml_model_available": (len(registered) > 0 or has_unified) if active_mode == "MOCK" else (backend_available and (ml_models_healthy or backend_status == "healthy")),
        "registered_proxy_adapters": registered,
        "rag_available": rag_available,
        "backend_models": backend_models,
        "dependencies": {
            "chatbot": {
                "available": True,
                "status": "healthy",
            },
            "backend": {
                "available": backend_available,
                "status": backend_status,
                "status_code": backend_health.status_code if backend_health else None,
                "error_code": backend_health.error_code if (backend_health and not backend_available) else None,
                "auth_error": backend_auth_issue,
            },
            "ml_inference": {
                "available": bool(backend_available and (ml_models_healthy or backend_status == "healthy")) if active_mode == "REAL" else True,
                "status": "healthy" if (backend_available and backend_status == "healthy") else ("degraded" if backend_available else "unavailable"),
                "models": backend_models,
            },
            "ai_provider": {
                "available": True,
                "provider": "erflow_grounded_synthesizer",
                "status": "healthy",
            },
            "rag": {
                "enabled": bool(settings.RAG_ENABLED),
                "available": rag_available,
                "error_type": rag_error,
            },
            "auth": {
                "valid": auth_ok,
                "jwt_configured": bool(auth_diag.get("jwt_configured")),
                "internal_token_configured": bool(auth_diag.get("internal_token_configured")),
                "strict_introspection": bool(settings.AUTH_STRICT_INTROSPECTION),
            },
        },
    }


@app.get("/", tags=["Root"])
async def root():
    active_mode = "MOCK" if (settings.USE_MOCK_MODE or settings.USE_MOCK_MODELS) else "REAL"
    return {
        "message": f"Welcome to {settings.APP_NAME}",
        "service_role": "chatbot_and_rag",
        "version": "0.2.0",
        "mode": active_mode,
        "endpoints": {
            "chat": "POST /api/chat",
            "rag_query": "POST /api/rag/query",
            "health": "GET /api/health",
            "chat_health": "GET /api/chat/health",
            "docs": "/docs",
        },
    }


if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host=settings.API_HOST or settings.HOST,
        port=settings.API_PORT or settings.PORT,
        reload=settings.DEBUG,
    )
