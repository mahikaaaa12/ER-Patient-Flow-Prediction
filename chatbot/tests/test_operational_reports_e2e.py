"""End-to-end verification of the ERFlow Operations Assistant, ML delegation, 10-section reporting, partial resilience, RBAC, and follow-up context."""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient
from tests.conftest import make_asgi_sync_transport, make_chatbot_auth_headers

from backend.main import app as backend_app
from main import app as chatbot_app
from app.chatbot.intent_detector import IntentDetector
from app.ml_service.backend_client import BackendAPIClient, backend_client as global_bc
from app.ml_service.model_adapters import load_real_models
from app.schemas.prediction_schema import Intent


TOP_LEVEL_LIVE_CONTEXT = {
    "mode": "real",
    "facility_id": "default-ed",
    "occupancy_percent": 89.0,
    "patients_waiting": 34,
    "arrival_rate": 38.0,
    "available_beds": 3,
    "available_doctors": 4,
    "available_nurses": 6,
    "severity_level": 4.0,
    "hour_of_day": 19,
    "day_of_week": 4,
    "month": 7,
}


def test_intent_detector_maps_all_required_operational_phrasings():
    detector = IntentDetector()
    cases = [
        ("Generate a complete report on the current emergency department situation.", Intent.GENERAL_STATUS.value),
        ("What is the biggest operational problem right now?", Intent.OPERATIONAL_COMMAND.value),
        ("Generate a patient arrival forecast for the next 24 hours.", Intent.PATIENT_VOLUME.value),
        ("Analyze the current waiting-time situation.", Intent.WAITING_TIME.value),
        ("Is there any possibility of a patient surge?", Intent.HIGH_DEMAND_PERIOD.value),
        ("Analyze the current crowding situation.", Intent.CROWDING.value),
        ("Generate a report on patient-flow patterns.", Intent.FLOW_PATTERN.value),
        ("Which operational areas require immediate attention?", Intent.OPERATIONAL_COMMAND.value),
        ("Compare the current workload with the predicted workload.", Intent.OPERATIONAL_COMMAND.value),
        ("Provide recommendations to improve emergency department efficiency.", Intent.OPERATIONAL_COMMAND.value),
    ]
    for query, expected in cases:
        res = detector.detect_intent(query)
        assert res["intent"] == expected, f"Query '{query}' detected {res['intent']}, expected {expected}"
        assert res["confidence"] >= 0.85

    # Verify 24h entity extraction
    fc_det = detector.detect_intent("Generate a patient arrival forecast for the next 24 hours.")
    assert fc_det["entities"]["time_window"] == "24h"


def test_complete_and_partial_operational_reports_over_real_http_chain():
    client = TestClient(chatbot_app)
    headers = make_chatbot_auth_headers(role="ER_MANAGER")
    load_real_models(global_bc)

    # Scenario 1: Partial operational report (top-level React context, missing 168h history -> forecast MISSING_HISTORY)
    partial_ctx = dict(TOP_LEVEL_LIVE_CONTEXT)
    r_partial = client.post(
        "/api/chat",
        json={
            "message": "Generate a complete report on the current emergency department situation.",
            "context": partial_ctx,
        },
        headers=headers,
    )
    assert r_partial.status_code == 200, r_partial.text
    p_json = r_partial.json()
    assert p_json["intent"] == Intent.GENERAL_STATUS.value
    assert p_json["mode"] == "REAL"
    assert "### 1. Executive Summary" in p_json["response"]
    assert "### 2. Current Operational Status" in p_json["response"]
    assert "### 3. Patient Arrival Forecast" in p_json["response"]
    assert "### 9. Recommended Actions" in p_json["response"]
    assert "### 10. Data Limitations" in p_json["response"]
    assert "89.0%" in p_json["response"] or "89%" in p_json["response"]
    assert "34" in p_json["response"]

    rep_partial = p_json["data"]["report"]
    assert rep_partial["status"] == "partial"
    assert rep_partial["report_type"] == "operational_assessment"
    assert any("168" in lim for lim in rep_partial["limitations"])
    assert len(rep_partial["metrics"]) >= 3
    assert len(rep_partial["findings"]) >= 1
    assert len(rep_partial["recommendations"]) >= 1

    # Turn 2 & Turn 3 follow-ups reuse stored session report without dropping context
    sid = p_json["session_id"]
    r_followup_issue = client.post(
        "/api/chat",
        json={
            "message": "What is the biggest issue identified?",
            "session_id": sid,
            "context": partial_ctx,
        },
        headers=headers,
    )
    assert r_followup_issue.status_code == 200
    f1 = r_followup_issue.json()
    assert f1["data"].get("from_session_context") is True
    assert "Primary Issue Identified" in f1["response"]

    r_followup_reduce = client.post(
        "/api/chat",
        json={
            "message": "How can we reduce that risk?",
            "session_id": sid,
            "context": partial_ctx,
        },
        headers=headers,
    )
    assert r_followup_reduce.status_code == 200
    f2 = r_followup_reduce.json()
    assert f2["data"].get("from_session_context") is True
    assert "Recommendations" in f2["response"]

    # Cross-user session isolation check
    other_headers = make_chatbot_auth_headers(role="DOCTOR")
    r_cross = client.post(
        "/api/chat",
        json={"message": "What is the biggest issue identified?", "session_id": sid, "context": partial_ctx},
        headers=other_headers,
    )
    assert r_cross.status_code == 403

    # Scenario 2: Complete operational report when 168h arrival history is supplied
    complete_ctx = {
        **TOP_LEVEL_LIVE_CONTEXT,
        "recent_arrival_history": [22.0 + (i % 8) for i in range(168)],
    }
    r_complete = client.post(
        "/api/chat",
        json={
            "message": "Generate a complete report on the current emergency department situation.",
            "context": complete_ctx,
        },
        headers=headers,
    )
    assert r_complete.status_code == 200, r_complete.text
    c_json = r_complete.json()
    rep_complete = c_json["data"]["report"]
    assert rep_complete["status"] == "success"
    assert c_json["data"]["engine_status"]["forecast"] == "available"
    assert c_json["data"]["engine_status"]["waiting_time"] == "available"
    assert c_json["data"]["engine_status"]["crowding_risk"] == "available"
    assert c_json["data"]["engine_status"]["flow_pattern"] == "available"
    assert c_json["data"]["engine_status"]["surge_detection"] == "available"


def test_overview_outage_falls_back_gracefully_to_available_individual_engines(monkeypatch):
    inner_transport = make_asgi_sync_transport(backend_app)

    def _overview_503_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/dashboard/overview":
            return httpx.Response(status_code=503, json={"detail": "Overview aggregator overloaded"})
        return inner_transport.handle_request(request)

    monkeypatch.setattr(global_bc, "_transport", httpx.MockTransport(_overview_503_handler))
    load_real_models(global_bc)

    client = TestClient(chatbot_app)
    headers = make_chatbot_auth_headers(role="ER_MANAGER")
    resp = client.post(
        "/api/chat",
        json={
            "message": "Generate a complete report on the current emergency department situation.",
            "context": TOP_LEVEL_LIVE_CONTEXT,
        },
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["data"] is not None
    rep = body["data"]["report"]
    assert rep["status"] == "partial"
    assert body["data"]["engine_status"]["waiting_time"] == "available"
    assert body["data"]["engine_status"]["crowding_risk"] == "available"
    assert any("overview" in l.lower() for l in rep["limitations"])


def test_complete_backend_outage_returns_explicit_unavailable_and_no_fabricated_metrics(monkeypatch):
    def _all_down(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/internal/auth/introspect":
            return make_asgi_sync_transport(backend_app).handle_request(request)
        raise httpx.ConnectError("Connection refused", request=request)

    monkeypatch.setattr(global_bc, "_transport", httpx.MockTransport(_all_down))
    load_real_models(global_bc)

    client = TestClient(chatbot_app)
    headers = make_chatbot_auth_headers(role="ER_MANAGER")
    resp = client.post(
        "/api/chat",
        json={
            "message": "Generate a complete report on the current emergency department situation.",
            "context": TOP_LEVEL_LIVE_CONTEXT,
        },
        headers=headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["data"] is None
    assert "could not be reached" in body["response"].lower()
    assert "42" not in body["response"]


def test_24h_forecast_query_forwards_horizon_and_top_level_context():
    client = TestClient(chatbot_app)
    headers = make_chatbot_auth_headers(role="DOCTOR")
    load_real_models(global_bc)

    ctx = {
        **TOP_LEVEL_LIVE_CONTEXT,
        "recent_arrival_history": [20.0 + (i % 7) for i in range(168)],
    }
    resp = client.post(
        "/api/chat",
        json={"message": "Generate a patient arrival forecast for the next 24 hours.", "context": ctx},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["intent"] == Intent.PATIENT_VOLUME.value
    assert body["data"]["requested_horizon"] == "24h"
    assert body["data"]["predicted_volume"] is not None
    assert "24h" in body["response"]
    assert "report" in body["data"]
