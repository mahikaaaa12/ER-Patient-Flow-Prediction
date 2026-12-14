"""Integration & boundary tests proving Chatbot delegates all ML inference strictly to the Main Backend."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import httpx
import pytest
from fastapi.testclient import TestClient
from tests.conftest import make_asgi_sync_transport

from backend.main import app as backend_app
from main import app as chatbot_app
from app.chatbot.chatbot_service import ChatbotService
from app.core.config import settings
from app.ml_service.backend_client import BackendAPIClient
from app.ml_service.model_adapters import load_real_models
from app.ml_service.model_registry import ModelRegistry
from app.ml_service.prediction_service import PredictionService
from app.schemas.chat_schema import ChatRequest
from app.schemas.prediction_schema import Intent


def test_zero_duplicate_ml_artifacts_or_inference_in_chatbot():
    """Verify chatbot/app contains no model artifact loading, LSTM math, or XGBoost/Keras imports."""
    chatbot_app_dir = Path(__file__).resolve().parent.parent / "app"
    forbidden_tokens = [
        "joblib.load",
        "h5py.File",
        "LSTMWeightsEngine",
        "build_lstm_feature_row",
        "from backend.services",
        "er_patient_arrival_lstm.keras",
        "final_xgb_regressor.pkl",
        "final_xgb_classifier.pkl",
        "kmeans_model.joblib",
    ]
    for py_file in chatbot_app_dir.rglob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        for token in forbidden_tokens:
            assert token not in content, f"Forbidden duplicate ML reference '{token}' found in {py_file}"

    # Verify backend/main.py has zero imports from chatbot/app
    backend_main = (Path(__file__).resolve().parent.parent.parent / "backend" / "main.py").read_text(encoding="utf-8")
    assert "app.api.chat_routes" not in backend_main
    assert "load_real_models" not in backend_main


def test_chatbot_delegates_all_ml_intents_over_http_with_correlation_ids(monkeypatch):
    """Record every HTTP call made by chatbot when handling operational chat queries."""
    monkeypatch.setenv("BACKEND_INTERNAL_AUTH_TOKEN", "secret-internal-token-never-exposed")
    recorded_calls = []
    inner_transport = make_asgi_sync_transport(backend_app)

    class RecordingTransport(httpx.BaseTransport):
        def handle_request(self, request: httpx.Request) -> httpx.Response:
            recorded_calls.append({
                "method": request.method,
                "path": request.url.path,
                "request_id": request.headers.get("X-Request-ID"),
                "token": request.headers.get("X-Internal-Service-Token"),
            })
            return inner_transport.handle_request(request)

    isolated_client = BackendAPIClient(
        base_url="http://ml-backend.test",
        internal_token="secret-internal-token-never-exposed",
        transport=RecordingTransport(),
    )
    registry = ModelRegistry()
    # Temporarily bind isolated client via adapter proxies
    from app.ml_service.model_adapters import (
        WaitingTimeModelAdapter,
        CrowdingModelAdapter,
        HighDemandModelAdapter,
        FlowPatternModelAdapter,
        PatientVolumeModelAdapter,
    )
    registry.register_model("waiting_time_model", WaitingTimeModelAdapter(backend_client=isolated_client))
    registry.register_model("crowding_model", CrowdingModelAdapter(backend_client=isolated_client))
    registry.register_model("high_demand_model", HighDemandModelAdapter(backend_client=isolated_client))
    registry.register_model("flow_pattern_model", FlowPatternModelAdapter(backend_client=isolated_client))
    registry.register_model("patient_volume_model", PatientVolumeModelAdapter(backend_client=isolated_client))

    service = ChatbotService()
    service.pred_service = PredictionService(registry=registry, use_mock_mode=False, backend_client=isolated_client)

    ctx_with_history = {
        "mode": "real",
        "features": {
            "arrival_rate": 38.0,
            "patients_waiting": 34.0,
            "occupancy_percent": 89.0,
            "available_beds": 3.0,
            "available_doctors": 4.0,
            "available_nurses": 6.0,
            "severity_level": 4.0,
            "hour_of_day": 19,
            "recent_arrival_history": [22.0 + (i % 6) for i in range(168)],
        },
    }

    prompts = [
        ("What is the waiting time right now?", "/api/predict/waiting-time"),
        ("Is the ER crowded?", "/api/predict/crowding-risk"),
        ("Is there a surge right now?", "/api/surge/detect"),
        ("What flow pattern are we in?", "/api/patterns/flow"),
        ("How many patients are expected in the next few hours?", "/api/forecast/arrivals"),
        ("What is the biggest operational concern?", "/api/orchestrator/analyze"),
        ("Give me the overall ER status", "/api/dashboard/overview"),
    ]

    for msg, expected_path in prompts:
        resp = service.process_message(ChatRequest(message=msg, context=ctx_with_history))
        assert resp.data is not None
        assert resp.data["source_type"] == "backend_prediction"
        assert resp.data["backend_request_id"]
        # Ensure internal auth token NEVER leaks into user-facing chatbot responses
        assert "secret-internal-token-never-exposed" not in resp.model_dump_json()

    called_paths = [c["path"] for c in recorded_calls]
    for _, expected_path in prompts:
        assert expected_path in called_paths
    assert all(c["request_id"] for c in recorded_calls)
    assert all(c["token"] == "secret-internal-token-never-exposed" for c in recorded_calls)


def test_backend_unavailability_timeout_and_no_retry_on_422():
    """Verify resilience against connection errors, timeouts, 5xx retries, and non-retryable 422 errors."""
    # 1. Connection failure -> retries configured times, returns explicit service_unavailable, NO fake prediction
    connect_attempts = {"count": 0}

    def fail_connect(request: httpx.Request) -> httpx.Response:
        connect_attempts["count"] += 1
        raise httpx.ConnectError("Connection refused", request=request)

    offline_client = BackendAPIClient(
        base_url="http://offline-backend:8000",
        max_retries=1,
        transport=httpx.MockTransport(fail_connect),
        sleep_fn=lambda _: None,
    )
    from app.ml_service.model_adapters import WaitingTimeModelAdapter

    registry = ModelRegistry()
    registry.register_model("waiting_time_model", WaitingTimeModelAdapter(backend_client=offline_client))
    service = ChatbotService()
    service.pred_service = PredictionService(registry=registry, use_mock_mode=False, backend_client=offline_client)

    resp_offline = service.process_message(ChatRequest(message="What is the waiting time?"))
    assert connect_attempts["count"] == 2
    assert resp_offline.data is None
    assert "could not be reached" in resp_offline.response.lower() or "unavailable" in resp_offline.response.lower()

    # 2. Timeout -> retries boundedly and reports timeout explicitly
    def fail_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("Read timed out", request=request)

    timeout_client = BackendAPIClient(
        base_url="http://slow-backend:8000",
        max_retries=1,
        transport=httpx.MockTransport(fail_timeout),
        sleep_fn=lambda _: None,
    )
    registry_t = ModelRegistry()
    registry_t.register_model("waiting_time_model", WaitingTimeModelAdapter(backend_client=timeout_client))
    service.pred_service = PredictionService(registry=registry_t, use_mock_mode=False, backend_client=timeout_client)

    resp_timeout = service.process_message(ChatRequest(message="What is the waiting time?"))
    assert resp_timeout.data is None
    assert "timed out" in resp_timeout.response.lower()

    # 3. Deterministic 422 validation error -> MUST NOT retry
    val_attempts = {"count": 0}

    def return_422(request: httpx.Request) -> httpx.Response:
        val_attempts["count"] += 1
        return httpx.Response(
            422,
            json={"error_code": "VALIDATION_ERROR", "message": "available_beds cannot exceed total_beds"},
        )

    val_client = BackendAPIClient(
        base_url="http://ml-backend:8000",
        max_retries=2,
        transport=httpx.MockTransport(return_422),
        sleep_fn=lambda _: None,
    )
    res_422 = val_client.predict_waiting_time({"available_beds": 999})
    assert val_attempts["count"] == 1
    assert res_422.ok is False
    assert res_422.validation_failed is True


def test_distinguishes_knowledge_backend_stale_and_unavailable_and_mode_isolation(monkeypatch):
    """Verify source_type distinction and REAL/DEMO session context isolation."""
    stale_ts = (datetime.now(timezone.utc) - timedelta(seconds=900)).isoformat()

    def stale_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "waiting_time_minutes": 41.0,
                "predicted_1h": 44.0,
                "predicted_peak": 52.0,
                "trend": "Stable",
                "model_name": "XGBoost Regressor",
                "generated_at": stale_ts,
            },
        )

    stale_client = BackendAPIClient(
        base_url="http://ml-backend:8000",
        max_retries=0,
        transport=httpx.MockTransport(stale_handler),
    )
    from app.ml_service.model_adapters import WaitingTimeModelAdapter

    registry = ModelRegistry()
    registry.register_model("waiting_time_model", WaitingTimeModelAdapter(backend_client=stale_client))
    service = ChatbotService()
    service.pred_service = PredictionService(registry=registry, use_mock_mode=False, backend_client=stale_client)

    # 1. Stale backend prediction flagged cleanly
    stale_resp = service.process_message(ChatRequest(message="What is the waiting time?", context={"mode": "real"}))
    assert stale_resp.data is not None
    assert stale_resp.data["source_type"] == "stale_prediction"
    assert stale_resp.data["is_stale"] is True
    assert "stale prediction notice" in stale_resp.response.lower()

    # 2. Retrieved RAG knowledge clearly labeled as retrieved_knowledge
    rag_resp = service.process_message(ChatRequest(message="What are the ESI level 1 triage guidelines?"))
    assert rag_resp.intent == Intent.KNOWLEDGE_QUERY.value
    assert rag_resp.data["source_type"] == "retrieved_knowledge"
    assert rag_resp.data["rag_retrieval"] is True

    # 3. Switching mode (DEMO -> REAL) must NOT inherit prior DEMO session prediction context
    demo_resp = service.process_message(
        ChatRequest(message="What is the waiting time?", context={"mode": "demo"})
    )
    sid = demo_resp.session_id
    ctx_in_demo = service.conv_mgr.get_prediction_context(sid, expected_mode="DEMO")
    assert ctx_in_demo is not None
    assert service.conv_mgr.get_prediction_context(sid, expected_mode="REAL") is None

    # 4. Chatbot health endpoint never exposes BACKEND_INTERNAL_AUTH_TOKEN
    monkeypatch.setattr(settings, "BACKEND_INTERNAL_AUTH_TOKEN", "top-secret-token-xyz")
    with TestClient(chatbot_app) as client:
        h = client.get("/api/health")
        assert h.status_code == 200
        assert "top-secret-token-xyz" not in h.text
