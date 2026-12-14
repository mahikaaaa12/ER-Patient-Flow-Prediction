"""Comprehensive backend input and output validation tests for ERFlow."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import numpy as np
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.main import app
from backend.tests.conftest import attach_test_auth
from backend.schemas.hospital_state import HospitalState
from backend.services.artifact_loader import artifact_loader
from backend.services.monitoring_service import monitoring_service
from backend.utils.feature_engineering import (
    engineer_supervised_features,
    engineer_unsupervised_features,
)
from backend.utils.validation import sanitize_error_message


def _assert_structured_error(res, expected_status: int) -> dict:
    assert res.status_code == expected_status
    body = res.json()
    for key in ("error_code", "field", "message", "detail", "http_status", "request_id", "errors"):
        assert key in body, f"Missing '{key}' in structured error payload: {body}"
    assert body["http_status"] == expected_status
    serialized = str(body)
    assert "Traceback" not in serialized
    assert "d:\\" not in serialized.lower()
    assert "c:\\" not in serialized.lower()
    return body


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield attach_test_auth(test_client)


@pytest.mark.parametrize(
    "payload",
    [
        {"arrival_rate": -1},
        {"available_beds": -2},
        {"available_doctors": -1},
        {"available_nurses": -1},
        {"patients_waiting": -5},
        {"occupancy_percent": -0.1},
    ],
)
def test_negative_inputs_rejected(client, payload):
    for endpoint in ("/api/predict/waiting-time", "/api/predict/crowding-risk", "/api/patterns/flow"):
        res = client.post(endpoint, json=payload)
        _assert_structured_error(res, 422)


@pytest.mark.parametrize(
    "payload",
    [
        {"hour_of_day": 24},
        {"hour_of_day": -1},
        {"day_of_week": 7},
        {"month": 13},
        {"month": 0},
        {"occupancy_percent": 101},
        {"season": "Monsoon"},
        {"time_period": "Midnight"},
        {"forecast_mode": "invalid"},
    ],
)
def test_out_of_range_and_invalid_enum_inputs_rejected(client, payload):
    res = client.post("/api/predict/waiting-time", json=payload)
    _assert_structured_error(res, 422)


def test_invalid_forecast_query_params_rejected(client):
    res_horizon = client.post("/api/forecast/arrivals?horizon=999h&mode=real", json={})
    _assert_structured_error(res_horizon, 422)

    res_mode = client.post("/api/forecast/arrivals?horizon=24h&mode=invalid", json={})
    _assert_structured_error(res_mode, 422)


def test_omitted_vs_null_vs_explicit_zero_semantics(client):
    # Omitted fields use explicit configured defaults
    res_empty = client.post("/api/predict/waiting-time", json={})
    assert res_empty.status_code == 200

    # Explicit null values on core operational fields are rejected (422)
    for field in ("available_beds", "occupancy_percent", "arrival_rate", "patients_waiting"):
        res_null = client.post("/api/predict/waiting-time", json={field: None})
        body = _assert_structured_error(res_null, 422)
        assert body["error_code"] == "NULL_FIELD_NOT_ALLOWED"

    # Explicit 0 values are valid and preserved accurately (never overwritten by `or` defaults)
    zero_state = {
        "hour_of_day": 0,
        "day_of_week": 0,
        "available_beds": 0,
        "available_doctors": 0,
        "available_nurses": 0,
        "patients_waiting": 0,
        "arrival_rate": 0.0,
        "occupancy_percent": 0.0,
    }
    res_zero = client.post("/api/predict/waiting-time", json=zero_state)
    assert res_zero.status_code == 200

    sup_df = engineer_supervised_features(zero_state)
    assert sup_df["hour_of_day"].iloc[0] == 0
    assert sup_df["day_of_week"].iloc[0] == 0
    assert sup_df["available_beds"].iloc[0] == 0.0
    assert sup_df["patients_waiting"].iloc[0] == 0.0
    assert sup_df["arrival_rate"].iloc[0] == 0.0
    assert sup_df["occupancy_percent"].iloc[0] == 0.0

    unsup_df = engineer_unsupervised_features({**zero_state, "waiting_time_minutes": 0.0})
    assert unsup_df["arrival_rate"].iloc[0] == 0.0
    assert unsup_df["waiting_time_minutes"].iloc[0] == 0.0
    assert unsup_df["occupancy_percent"].iloc[0] == 0.0


def test_invalid_timestamps_and_chronology_handling(client):
    res_bad_ts = client.post(
        "/api/predict/waiting-time",
        json={"observation_timestamp": "not-a-valid-iso-timestamp"},
    )
    _assert_structured_error(res_bad_ts, 422)

    base = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    obs = [
        {"timestamp": (base + timedelta(hours=i)).isoformat(), "arrival_rate": 18.0}
        for i in range(168)
    ]
    # Swap two timestamps to violate strict chronological order
    obs[10], obs[11] = obs[11], obs[10]
    res_ooo = client.post(
        "/api/forecast/arrivals?horizon=24h&mode=real",
        json={"arrival_observations": obs},
    )
    assert res_ooo.status_code == 200
    data = res_ooo.json()
    assert data["is_available"] is False
    assert data["error_code"] == "OUT_OF_ORDER_TIMESTAMPS"


def test_severity_scale_respects_configuration(client, monkeypatch):
    # Default scale is [1, 5]
    res_low = client.post("/api/predict/waiting-time", json={"severity_level": 0.5})
    _assert_structured_error(res_low, 422)
    res_high = client.post("/api/predict/waiting-time", json={"severity_level": 5.5})
    _assert_structured_error(res_high, 422)

    # Configured custom scale [0, 10]
    monkeypatch.setenv("ERFLOW_SEVERITY_MIN", "0")
    monkeypatch.setenv("ERFLOW_SEVERITY_MAX", "10")
    model = HospitalState(severity_level=8.5)
    assert model.severity_level == 8.5

    res_custom_ok = client.post("/api/predict/waiting-time", json={"severity_level": 8.5})
    assert res_custom_ok.status_code == 200

    res_custom_bad = client.post("/api/predict/waiting-time", json={"severity_level": 10.5})
    _assert_structured_error(res_custom_bad, 422)


def test_capacity_and_occupancy_consistency(client, monkeypatch):
    # Universal logical contradiction: 100% occupancy cannot coexist with available beds > 0
    res_full = client.post(
        "/api/predict/waiting-time",
        json={"occupancy_percent": 100, "available_beds": 3},
    )
    _assert_structured_error(res_full, 422)

    # Explicit request total_beds capacity limit
    res_exceeds = client.post(
        "/api/predict/waiting-time",
        json={"total_beds": 20, "available_beds": 25},
    )
    _assert_structured_error(res_exceeds, 422)

    # Configured facility ERFLOW_TOTAL_BEDS consistency check
    monkeypatch.setenv("ERFLOW_TOTAL_BEDS", "20")
    monkeypatch.setenv("ERFLOW_OCCUPANCY_TOLERANCE_PCT", "15")

    res_env_exceeds = client.post("/api/predict/waiting-time", json={"available_beds": 22})
    _assert_structured_error(res_env_exceeds, 422)

    # With total_beds=20 and available_beds=18, implied occupancy is 10%, far from 95%
    res_occ_mismatch = client.post(
        "/api/predict/waiting-time",
        json={"available_beds": 18, "occupancy_percent": 95},
    )
    _assert_structured_error(res_occ_mismatch, 422)

    # Consistent occupancy (total=20, available=4 => implied 80% vs reported 82%) passes
    res_ok = client.post(
        "/api/predict/waiting-time",
        json={"available_beds": 4, "occupancy_percent": 82},
    )
    assert res_ok.status_code == 200


def test_boolean_and_non_finite_values_rejected(client):
    res_bool = client.post("/api/predict/waiting-time", json={"available_beds": True})
    _assert_structured_error(res_bool, 422)

    res_bool_occ = client.post("/api/predict/crowding-risk", json={"occupancy_percent": False})
    _assert_structured_error(res_bool_occ, 422)

    with pytest.raises(ValidationError):
        HospitalState(arrival_rate=float("nan"))
    with pytest.raises(ValidationError):
        HospitalState(occupancy_percent=float("inf"))


def test_boundary_valid_inputs_accepted(client):
    low_boundary = {
        "hour_of_day": 0,
        "day_of_week": 0,
        "month": 1,
        "severity_level": 1.0,
        "occupancy_percent": 0.0,
        "available_beds": 5,
    }
    high_boundary = {
        "hour_of_day": 23,
        "day_of_week": 6,
        "month": 12,
        "severity_level": 5.0,
        "occupancy_percent": 100.0,
        "available_beds": 0,
    }
    assert client.post("/api/predict/waiting-time", json=low_boundary).status_code == 200
    assert client.post("/api/predict/crowding-risk", json=high_boundary).status_code == 200


def test_output_validation_and_monitoring_on_corrupted_models(client, monkeypatch):
    def _total_validation_failures() -> int:
        return sum(
            m.get("validation_failures", 0)
            for m in monitoring_service.get_monitoring_report().values()
        )

    before_failures = _total_validation_failures()

    # 1. Corrupt regressor output with NaN and implausible negative wait time
    bad_reg = MagicMock()
    bad_reg.predict.return_value = np.array([float("nan")])
    monkeypatch.setattr(artifact_loader, "xgb_regressor", bad_reg)
    res_nan = client.post("/api/predict/waiting-time", json={})
    body_nan = _assert_structured_error(res_nan, 502)
    assert body_nan["error_code"] == "NON_FINITE_MODEL_OUTPUT"

    bad_reg.predict.return_value = np.array([-100.0])
    res_neg = client.post("/api/predict/waiting-time", json={})
    body_neg = _assert_structured_error(res_neg, 502)
    assert body_neg["error_code"] == "IMPOSSIBLE_MODEL_OUTPUT"

    # 2. Corrupt classifier probabilities (do not sum to 1.0)
    bad_clf = MagicMock()
    bad_clf.predict.return_value = np.array([1])
    bad_clf.predict_proba.return_value = np.array([[0.2, 0.2, 0.2, 0.2]])
    monkeypatch.setattr(artifact_loader, "xgb_classifier", bad_clf)
    res_probs = client.post("/api/predict/crowding-risk", json={})
    body_probs = _assert_structured_error(res_probs, 502)
    assert body_probs["error_code"] == "INVALID_PROBABILITY_DISTRIBUTION"

    # 3. Corrupt Statistical Direct Ridge output with Inf
    bad_reg_fc = MagicMock()
    bad_reg_fc.predict.return_value = np.array([float("inf")])
    bad_bundle = {
        **artifact_loader.ridge_forecaster,
        "cumulative_models": {
            **artifact_loader.ridge_forecaster["cumulative_models"],
            1: {
                **artifact_loader.ridge_forecaster["cumulative_models"][1],
                "model": bad_reg_fc,
            },
        },
    }
    monkeypatch.setattr(artifact_loader, "ridge_forecaster", bad_bundle)
    res_fc = client.post("/api/forecast/arrivals?horizon=24h&mode=demo", json={})
    body_fc = _assert_structured_error(res_fc, 502)
    assert body_fc["error_code"] == "INVALID_FORECAST_OUTPUT"

    after_failures = _total_validation_failures()
    assert after_failures >= before_failures + 3


def test_orchestrator_and_assistant_schema_validation(client):
    res_orch = client.post("/api/operations/orchestrator", json={"hospital_state": {"occupancy_percent": 150}})
    _assert_structured_error(res_orch, 422)

    res_orch_flat = client.post("/api/orchestrator/analyze", json={"hospital_state": {"available_beds": -1}})
    _assert_structured_error(res_orch_flat, 422)

    res_assistant = client.post("/api/ai-assistant/query", json={"question": "   "})
    _assert_structured_error(res_assistant, 422)


def test_error_sanitization_removes_paths_and_tracebacks():
    raw = (
        "Failed reading C:\\Users\\admin\\erflow\\model.pkl at /opt/app/backend/service.py\n"
        "Traceback (most recent call last):\n"
        "  File \"secret.py\", line 12\n"
        "RuntimeError: boom"
    )
    cleaned = sanitize_error_message(raw)
    assert "C:\\Users" not in cleaned
    assert "/opt/app/backend" not in cleaned
    assert "Traceback" not in cleaned
    assert "[internal-path]" in cleaned
