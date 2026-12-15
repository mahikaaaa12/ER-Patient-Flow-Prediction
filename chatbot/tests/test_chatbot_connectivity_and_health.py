"""Integration tests for chatbot startup imports, shared auth validation, health degradation, surge intent, and RBAC errors."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from main import app
from app.chatbot.intent_detector import IntentDetector
from app.core.auth import ChatbotAuthConfigurationError, validate_startup_auth_config
from app.schemas.prediction_schema import Intent
from tests.conftest import make_chatbot_auth_headers


def test_chatbot_directory_launch_imports_backend_rag():
    chatbot_dir = Path(__file__).resolve().parents[1]
    script = (
        "import main; "
        "from backend.rag.rag_service import rag_service; "
        "assert rag_service is not None; "
        "print('IMPORT_OK')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(chatbot_dir),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    assert "IMPORT_OK" in proc.stdout


def test_production_startup_requires_shared_jwt_and_internal_token(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("AUTH_JWT_SECRET", raising=False)
    monkeypatch.delenv("ERFLOW_AUTH_SECRET_KEY", raising=False)

    from app.core import config as cb_config
    from app.ml_service.backend_client import backend_client as global_bc

    monkeypatch.setattr(cb_config.settings, "AUTH_JWT_SECRET", None)
    monkeypatch.setattr(cb_config.settings, "ERFLOW_AUTH_SECRET_KEY", None)

    with pytest.raises(ChatbotAuthConfigurationError):
        validate_startup_auth_config()

    monkeypatch.setenv("AUTH_JWT_SECRET", "A" * 48)
    monkeypatch.delenv("BACKEND_INTERNAL_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("INTERNAL_SERVICE_TOKEN", raising=False)
    monkeypatch.setattr(cb_config.settings, "BACKEND_INTERNAL_AUTH_TOKEN", None)
    monkeypatch.setattr(global_bc, "_explicit_token", None)

    with pytest.raises(ChatbotAuthConfigurationError):
        validate_startup_auth_config()


def test_shared_jwt_accepted_and_invalid_jwt_rejected():
    client = TestClient(app)

    valid_headers = make_chatbot_auth_headers(role="DOCTOR")
    r_ok = client.post("/api/chat", json={"message": "hello"}, headers=valid_headers)
    assert r_ok.status_code == 200, r_ok.text

    bad_token = jwt.encode(
        {"sub": "u-bad", "type": "access"},
        "wrong-signing-secret-that-does-not-match-backend",
        algorithm="HS256",
    )
    r_bad = client.post(
        "/api/chat",
        json={"message": "hello"},
        headers={"Authorization": f"Bearer {bad_token}"},
    )
    assert r_bad.status_code == 401


def test_health_endpoints_report_healthy_vs_degraded_dependencies(monkeypatch):
    client = TestClient(app)

    def _healthy_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/health":
            return httpx.Response(status_code=200, json={"status": "healthy", "models": {"xgboost": True}})
        return httpx.Response(status_code=404, json={"detail": "not found"})

    def _unavailable_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("backend down", request=request)

    def _degraded_backend_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code=200, json={"status": "degraded", "models": {"xgboost": False}})

    from app.ml_service import backend_client as bc_mod

    monkeypatch.setattr(bc_mod.backend_client, "_transport", httpx.MockTransport(_healthy_handler))
    r_healthy = client.get("/api/chatbot/health")
    assert r_healthy.status_code == 200
    body_h = r_healthy.json()
    assert body_h["status"] == "healthy"
    assert body_h["backend_available"] is True
    assert body_h["rag_available"] is True
    assert body_h["dependencies"]["auth"]["jwt_configured"] is True

    monkeypatch.setattr(bc_mod.backend_client, "_transport", httpx.MockTransport(_unavailable_handler))
    r_down = client.get("/api/health")
    assert r_down.status_code == 200
    body_down = r_down.json()
    assert body_down["status"] == "degraded"
    assert body_down["backend_available"] is False

    monkeypatch.setattr(bc_mod.backend_client, "_transport", httpx.MockTransport(_degraded_backend_handler))
    r_deg = client.get("/api/chatbot/health")
    assert r_deg.status_code == 200
    assert r_deg.json()["status"] == "degraded"


def test_surge_intent_and_rbac_403_distinct_from_unavailable():
    from app.ml_service.backend_client import backend_client
    from app.ml_service.model_adapters import load_real_models

    load_real_models(backend_client)
    detector = IntentDetector()
    detected = detector.detect_intent("Is there any surge?")
    assert detected["intent"] == Intent.HIGH_DEMAND_PERIOD.value
    assert detected["confidence"] >= 0.9

    # Real end-to-end call using a real VIEWER account against the authoritative backend ASGI transport
    viewer_headers = make_chatbot_auth_headers(role="VIEWER")
    client = TestClient(app)
    resp = client.post(
        "/api/chat",
        json={"message": "Is there any surge?", "context": {"occupancy_percent": 92.0}},
        headers=viewer_headers,
    )
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["intent"] == Intent.HIGH_DEMAND_PERIOD.value
    assert "access denied" in payload["response"].lower()
    assert "not available" not in payload["response"].lower()
    assert payload["data"]["permission_denied"] is True
    assert payload["data"]["service_unavailable"] is False
