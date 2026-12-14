"""Tests for standardized error handling, sanitization, and X-Request-ID propagation in Chatbot."""

from __future__ import annotations

import httpx
from fastapi.testclient import TestClient

from main import app
from app.core.error_handling import sanitize_error_message
from app.ml_service.backend_client import BackendAPIClient
from tests.conftest import make_chatbot_auth_headers


def _assert_chatbot_canonical_error(resp, expected_status: int, *, expected_req_id: str | None = None):
    assert resp.status_code == expected_status, resp.text
    body = resp.json()
    assert body["success"] is False
    assert isinstance(body["error"], dict)
    assert body["error"]["status"] == expected_status
    assert body["error"]["code"] == body["error_code"]
    assert body["error"]["message"] == body["message"] == body["detail"]
    assert body["error"]["request_id"] == body["request_id"]
    assert resp.headers.get("X-Request-ID") == body["request_id"]
    if expected_req_id:
        assert body["request_id"] == expected_req_id
    return body


def test_chatbot_standardized_error_responses_and_redaction(monkeypatch):
    client = TestClient(app, raise_server_exceptions=False)
    headers = make_chatbot_auth_headers(role="ADMINISTRATOR")

    # 401 Unauthorized
    r401 = client.post("/api/chat", json={"message": "Hello"}, headers={"X-Request-ID": "cb-err-401"})
    _assert_chatbot_canonical_error(r401, 401, expected_req_id="cb-err-401")

    # 404 Not Found
    r404 = client.delete(
        "/api/chat/session/missing-session-999",
        headers={**headers, "X-Request-ID": "cb-err-404"},
    )
    _assert_chatbot_canonical_error(r404, 404, expected_req_id="cb-err-404")

    # 422 Validation Error
    r422 = client.post(
        "/api/chat",
        json={"message": ""},
        headers={**headers, "X-Request-ID": "cb-err-422"},
    )
    _assert_chatbot_canonical_error(r422, 422, expected_req_id="cb-err-422")

    # 500 Internal Error without leaking sensitive info
    from app.api import chat_routes

    monkeypatch.setattr(
        chat_routes.chatbot_service,
        "process_message",
        lambda _req: (_ for _ in ()).throw(
            RuntimeError(
                "Internal crash postgresql://cb:VerySecret88@db:5432/erflow "
                "C:\\secret\\weights.keras Bearer eyJhbGciOiJIUzI1NiJ9.a.b"
            )
        ),
    )
    r500 = client.post(
        "/api/chat",
        json={"message": "What is the waiting time?"},
        headers={**headers, "X-Request-ID": "cb-err-500"},
    )
    _assert_chatbot_canonical_error(r500, 500, expected_req_id="cb-err-500")
    assert "VerySecret88" not in r500.text
    assert "weights.keras" not in r500.text
    assert "eyJhbGciOiJIUzI1NiJ9" not in r500.text


def test_request_id_propagates_from_chatbot_to_backend_client():
    captured_headers = []

    def _mock_transport_handler(request: httpx.Request) -> httpx.Response:
        captured_headers.append(dict(request.headers))
        return httpx.Response(
            status_code=429,
            headers={"X-Request-ID": request.headers.get("x-request-id", "")},
            json={
                "success": False,
                "error": {
                    "code": "RATE_LIMIT_EXCEEDED",
                    "message": "Too many inference requests.",
                    "details": [],
                    "request_id": request.headers.get("x-request-id", ""),
                    "status": 429,
                },
                "error_code": "RATE_LIMIT_EXCEEDED",
                "message": "Too many inference requests.",
                "request_id": request.headers.get("x-request-id", ""),
            },
        )

    client = TestClient(app)
    headers = make_chatbot_auth_headers(role="ADMINISTRATOR")
    resp = client.post(
        "/api/chat",
        json={"message": "Hello"},
        headers={**headers, "X-Request-ID": "e2e-req-554433"},
    )
    assert resp.status_code == 200
    assert resp.headers.get("X-Request-ID") == "e2e-req-554433"
    assert resp.json()["request_id"] == "e2e-req-554433"

    # Also verify BackendAPIClient propagates explicit correlation ID and parses canonical error envelope
    proxy = BackendAPIClient(
        base_url="http://mock-backend",
        max_retries=0,
        transport=httpx.MockTransport(_mock_transport_handler),
    )
    result = proxy.predict_waiting_time({"arrival_rate": 20.0}, correlation_id="e2e-req-554433")
    assert result.ok is False
    assert result.status_code == 429
    assert result.error_code == "RATE_LIMIT_EXCEEDED"
    assert result.request_id == "e2e-req-554433"
    assert captured_headers[0]["x-request-id"] == "e2e-req-554433"

    # Check sanitizer helper
    assert "SecretToken9" not in sanitize_error_message("BACKEND_INTERNAL_AUTH_TOKEN=SecretToken9")
