"""Comprehensive tests for persistent arrival history ingestion, validation, Alembic migration, forecasting integration, and RBAC."""

from __future__ import annotations

import math
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List

import numpy as np
import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from backend.auth.rbac import DEFAULT_FACILITY_ID, Permission, Role, role_has_permission
from backend.auth.service import auth_service
from backend.db.session import DatabaseUnavailableError
from backend.main import app
from backend.schemas.hospital_state import HospitalState
from backend.services.artifact_loader import artifact_loader
from backend.services.deep_learning_service import DeepLearningService
from backend.services.history_provider import HospitalHistoryProvider
from backend.tests.conftest import make_authenticated_headers

ROOT_DIR = Path(__file__).resolve().parents[2]


def _make_hourly_obs(
    count: int,
    *,
    start: datetime = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc),
    base_rate: float = 20.0,
) -> List[Dict[str, object]]:
    return [
        {
            "timestamp": (start + timedelta(hours=i)).isoformat().replace("+00:00", "Z"),
            "arrival_rate": float(round(base_rate + 6.0 * math.sin(2.0 * math.pi * (i % 24) / 24.0), 1)),
        }
        for i in range(count)
    ]


@pytest.fixture()
def isolated_history_env(tmp_path):
    """Create a fresh SQLite DB and isolated HospitalHistoryProvider / router wiring per test."""
    import importlib

    history_router_mod = importlib.import_module("backend.routers.history_router")
    from backend.services import history_provider as hp_mod

    db_file = tmp_path / "arrival_history_test.db"
    db_url = f"sqlite:///{db_file.resolve().as_posix()}"

    provider = HospitalHistoryProvider(database_url=db_url, cache_ttl_seconds=10.0)
    orig_global_provider = hp_mod.history_provider
    orig_router_provider = history_router_mod.history_provider

    # Point singleton & deep_learning_service provider to the fresh isolated DB
    from backend.services.deep_learning_service import deep_learning_service

    orig_dl_provider = deep_learning_service.history_provider
    deep_learning_service.history_provider = provider
    history_router_mod.history_provider = provider
    hp_mod.history_provider = provider

    yield db_url, provider

    deep_learning_service.history_provider = orig_dl_provider
    history_router_mod.history_provider = orig_router_provider
    hp_mod.history_provider = orig_global_provider
    if provider._engine is not None:
        provider._engine.dispose()


def test_alembic_0007_hospital_arrival_observations_migration(tmp_path):
    mig_db = f"sqlite:///{(tmp_path / 'alembic_hist.db').resolve().as_posix()}"
    alembic_cfg = AlembicConfig(str(ROOT_DIR / "backend" / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(ROOT_DIR / "backend" / "migrations"))
    prev = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = mig_db
    try:
        alembic_command.upgrade(alembic_cfg, "head")
        alembic_command.downgrade(alembic_cfg, "0006_immediate_operational_signup")
        alembic_command.upgrade(alembic_cfg, "head")
    finally:
        if prev is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = prev


def test_full_persisted_168h_pipeline_restart_ridge_and_lstm(isolated_history_env):
    db_url, provider = isolated_history_env
    artifact_loader.load_all()
    client = TestClient(app)

    admin_headers = make_authenticated_headers(role="SUPER_ADMIN", facility_ids=[DEFAULT_FACILITY_ID])
    nurse_headers = make_authenticated_headers(role="NURSE", facility_ids=[DEFAULT_FACILITY_ID])

    # Before ingestion: forecast and overview report MISSING_HISTORY honestly
    pre_fc = client.post(
        "/api/predict/deep-learning?horizon=24h&mode=real",
        json={"arrival_rate": 25.0},
        headers=nurse_headers,
    )
    assert pre_fc.status_code == 200
    pre_body = pre_fc.json()
    assert pre_body["is_available"] is False
    assert pre_body["error_code"] == "MISSING_HISTORY"
    assert pre_body["forecast_source"] == "UNAVAILABLE"

    # Ingest 168 valid hourly observations via authorized History API
    obs_168 = _make_hourly_obs(168, base_rate=24.0)
    ingest_resp = client.post(
        "/api/history/arrivals",
        json={"observations": obs_168, "facility_id": DEFAULT_FACILITY_ID},
        headers=admin_headers,
    )
    assert ingest_resp.status_code == 200, ingest_resp.text
    ingest_data = ingest_resp.json()
    assert ingest_data["inserted_count"] == 168
    assert ingest_data["coverage"]["sufficient_for_forecast"] is True
    assert ingest_data["coverage"]["contiguous_latest_hours"] == 168

    # Retrieve history chronologically & verify validation endpoint
    hist_list = client.get("/api/history/arrivals", headers=nurse_headers)
    assert hist_list.status_code == 200
    assert hist_list.json()["count"] == 168
    val_resp = client.get("/api/history/arrivals/validate", headers=nurse_headers)
    assert val_resp.status_code == 200
    assert val_resp.json()["ready_for_forecast"] is True

    # Simulate backend restart: brand-new provider instance pointing at the same DB
    restarted_provider = HospitalHistoryProvider(database_url=db_url, auto_create_tables=False)
    try:
        restarted_svc = DeepLearningService(provider=restarted_provider)
        restarted_fc = restarted_svc.forecast_arrivals(HospitalState(), horizon="24h", mode="real")
        assert restarted_fc.is_available is True
        assert restarted_fc.status == "available"
        assert restarted_fc.forecast_source == "PERSISTED_HOSPITAL_HISTORY"
        assert restarted_fc.prediction_interval is not None
        assert restarted_fc.prediction_interval.is_available is True
        assert len(restarted_fc.series) > 0

        # Verify legacy LSTM compatibility using persisted sequence tensor
        hist_res = restarted_provider.resolve_history(HospitalState(), mode="real", required_length=168)
        assert hist_res.is_valid is True
        seq_tensor = restarted_svc._prepare_scaled_sequence(
            hist_res.rates, hist_res.hours, hist_res.days, hist_res.months, seq_len=168
        )
        assert seq_tensor.shape == (1, 168, 17)
        assert np.all(np.isfinite(seq_tensor))
        lstm_out = restarted_svc._run_recursive_forecasting(
            hist_res.rates, hist_res.hours, hist_res.days, hist_res.months, steps=3, seq_len=168
        )
        assert len(lstm_out) == 3
        assert all(math.isfinite(v) and v >= 0.0 for v in lstm_out)
    finally:
        if restarted_provider._engine is not None:
            restarted_provider._engine.dispose()

    # Nurse GET & POST /api/predict/deep-learning + Dashboard Overview succeed using persisted history
    post_fc = client.post(
        "/api/predict/deep-learning?horizon=24h&mode=real",
        json={"arrival_rate": 25.0},
        headers=nurse_headers,
    )
    assert post_fc.status_code == 200
    post_fc_json = post_fc.json()
    assert post_fc_json["is_available"] is True
    assert post_fc_json["forecast_source"] == "PERSISTED_HOSPITAL_HISTORY"
    assert len(post_fc_json["series"]) > 0

    get_fc = client.get("/api/predict/deep-learning?horizon=24h&mode=real", headers=nurse_headers)
    assert get_fc.status_code == 200
    assert get_fc.json()["is_available"] is True

    overview_resp = client.post(
        "/api/dashboard/overview",
        json={
            "hour_of_day": 18,
            "day_of_week": 4,
            "month": 7,
            "arrival_rate": 28.0,
            "available_beds": 8.0,
            "available_doctors": 5.0,
            "available_nurses": 9.0,
            "patients_waiting": 24.0,
            "severity_level": 3.0,
            "occupancy_percent": 78.0,
        },
        headers=nurse_headers,
    )
    assert overview_resp.status_code == 200
    ov_json = overview_resp.json()
    assert ov_json["engine_status"]["forecast"] == "success"
    assert ov_json["forecast"]["is_available"] is True
    assert ov_json["forecast"]["forecast_source"] == "PERSISTED_HOSPITAL_HISTORY"


def test_insufficient_history_missing_hours_duplicates_and_invalid_inputs(isolated_history_env):
    _, _ = isolated_history_env
    artifact_loader.load_all()
    client = TestClient(app)

    mgr_headers = make_authenticated_headers(role="ER_MANAGER", facility_ids=[DEFAULT_FACILITY_ID])

    # 1. Invalid patient count (negative) & bad interval (minute != 0) rejected with 422
    neg_resp = client.post(
        "/api/history/arrivals",
        json={"observations": [{"timestamp": "2026-12-01T00:00:00Z", "arrival_rate": -5.0}]},
        headers=mgr_headers,
    )
    assert neg_resp.status_code == 422

    bad_interval = client.post(
        "/api/history/arrivals",
        json={"observations": [{"timestamp": "2026-12-01T00:30:00Z", "arrival_rate": 14.0}]},
        headers=mgr_headers,
    )
    assert bad_interval.status_code == 422
    assert bad_interval.json()["error"]["code"] == "INVALID_TIME_INTERVAL"

    # 2. Fewer than 168 observations (e.g. 100 hours) -> forecast returns INSUFFICIENT_HISTORY cleanly
    obs_100 = _make_hourly_obs(100)
    r_100 = client.post("/api/history/arrivals", json={"observations": obs_100}, headers=mgr_headers)
    assert r_100.status_code == 200
    assert r_100.json()["coverage"]["contiguous_latest_hours"] == 100
    assert r_100.json()["coverage"]["sufficient_for_forecast"] is False

    fc_short = client.post(
        "/api/predict/deep-learning?horizon=24h&mode=real",
        json={"arrival_rate": 20.0},
        headers=mgr_headers,
    )
    assert fc_short.status_code == 200
    assert fc_short.json()["is_available"] is False
    assert fc_short.json()["error_code"] == "INSUFFICIENT_HISTORY"
    assert fc_short.json()["history_window"]["provided_hours"] == 100

    # 3. Duplicate observation with allow_update=False returns 409; allow_update=True updates corrected value
    dup_resp = client.post(
        "/api/history/arrivals",
        json={"observations": [obs_100[0]], "allow_update": False},
        headers=mgr_headers,
    )
    assert dup_resp.status_code == 409

    upd_resp = client.post(
        "/api/history/arrivals",
        json={"observations": [{"timestamp": obs_100[0]["timestamp"], "arrival_rate": 99.5}], "allow_update": True},
        headers=mgr_headers,
    )
    assert upd_resp.status_code == 200
    assert upd_resp.json()["updated_count"] == 1

    # 4. Adding observations with a 2-hour gap triggers MISSING_TIMESTAMPS explicitly (no fake fill)
    gap_obs = _make_hourly_obs(
        70,
        start=datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc) + timedelta(hours=102),
    )
    r_gap = client.post("/api/history/arrivals", json={"observations": gap_obs}, headers=mgr_headers)
    assert r_gap.status_code == 200
    assert r_gap.json()["coverage"]["status"] == "MISSING_TIMESTAMPS"
    assert r_gap.json()["coverage"]["sufficient_for_forecast"] is False

    fc_gap = client.post(
        "/api/predict/deep-learning?horizon=24h&mode=real",
        json={"arrival_rate": 20.0},
        headers=mgr_headers,
    )
    assert fc_gap.status_code == 200
    assert fc_gap.json()["is_available"] is False
    assert fc_gap.json()["error_code"] == "MISSING_TIMESTAMPS"


def test_history_db_unavailable_and_unauthorized_rbac_guards(isolated_history_env, monkeypatch):
    _, provider = isolated_history_env
    artifact_loader.load_all()
    client = TestClient(app)

    # Unauthenticated ingestion rejected with 401
    r_401 = client.post(
        "/api/history/arrivals",
        json={"observations": _make_hourly_obs(1)},
    )
    assert r_401.status_code == 401

    # Role checks: NURSE can read forecast/coverage/validation, cannot ingest history
    assert role_has_permission(Role.NURSE, Permission.FORECAST_VIEW) is True
    assert role_has_permission(Role.NURSE, Permission.HISTORY_INGEST) is False

    nurse_headers = make_authenticated_headers(role="NURSE", facility_ids=[DEFAULT_FACILITY_ID])
    viewer_headers = make_authenticated_headers(role="VIEWER", facility_ids=[DEFAULT_FACILITY_ID])

    assert client.post("/api/history/arrivals", json={"observations": _make_hourly_obs(1)}, headers=nurse_headers).status_code == 403
    assert client.post("/api/history/arrivals", json={"observations": _make_hourly_obs(1)}, headers=viewer_headers).status_code == 403
    assert client.get("/api/history/arrivals/coverage", headers=nurse_headers).status_code == 200

    # Database connection failure handled explicitly
    def _boom(*_args, **_kwargs):
        raise DatabaseUnavailableError("Simulated PostgreSQL outage")

    monkeypatch.setattr(provider, "get_persisted_observations", _boom)
    monkeypatch.setattr(provider, "get_history_coverage", _boom)

    cov_err = client.get("/api/history/arrivals/coverage", headers=nurse_headers)
    assert cov_err.status_code == 503

    fc_db_err = client.post(
        "/api/predict/deep-learning?horizon=24h&mode=real",
        json={"arrival_rate": 22.0},
        headers=nurse_headers,
    )
    assert fc_db_err.status_code == 200
    assert fc_db_err.json()["is_available"] is False
    assert fc_db_err.json()["error_code"] == "HISTORY_DATABASE_UNAVAILABLE"
