"""Concurrency, bounded queuing, overload protection, timeout, cancellation, and lifecycle tests."""

from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.schemas.hospital_state import HospitalState
from backend.services.artifact_loader import artifact_loader
from backend.services.inference_executor import (
    InferenceCancelledError,
    InferenceConcurrencyConfig,
    InferenceOverloadError,
    InferenceTimeoutError,
    ManagedInferenceExecutor,
    inference_executor,
    is_current_inference_cancelled,
)
from backend.services.monitoring_service import monitoring_service
from backend.services.overview_service import overview_service
from backend.tests.conftest import make_authenticated_headers


@pytest.fixture(autouse=True)
def _restore_executor_and_monitoring():
    """Ensure inference_executor and monitoring_service start clean and restore defaults after each test."""
    artifact_loader.load_all()
    monitoring_service._reset_all()
    inference_executor.reset_metrics()
    inference_executor.startup(reload_config=True)
    yield
    inference_executor.shutdown(wait=True, cancel_futures=True)
    inference_executor.reset_metrics()
    inference_executor.startup(reload_config=True)
    monitoring_service._reset_all()


def _sample_state_payload(*, occupancy: float = 78.0, waiting: int = 24, rate: float = 28.0) -> dict:
    return {
        "available_beds": 12,
        "occupied_beds": 43,
        "occupancy_percent": occupancy,
        "available_doctors": 4,
        "available_nurses": 11,
        "patients_waiting": waiting,
        "arrival_rate": rate,
        "hour_of_day": 18,
        "day_of_week": 2,
        "month": 10,
        "severity_level": 3.0,
        "triage_level": 3.0,
    }


def test_lifespan_startup_shutdown_and_monitoring_telemetry():
    """Verify FastAPI lifespan initializes pools, exposes concurrency telemetry, and shuts down cleanly."""
    headers = make_authenticated_headers(role="ADMINISTRATOR")
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        health_data = health.json()
        assert "concurrency" in health_data
        assert health_data["concurrency"]["pool_initialized"] is True
        assert health_data["concurrency"]["is_shutting_down"] is False

        mon = client.get("/api/monitoring", headers=headers)
        assert mon.status_code == 200
        mon_data = mon.json()
        assert "concurrency" in mon_data
        assert mon_data["concurrency"]["limits"]["max_workers"] >= 1

        admin_mon = client.get("/api/admin/monitoring", headers=headers)
        assert admin_mon.status_code == 200
        assert "concurrency" in admin_mon.json()

    # After exiting TestClient lifespan, executor must be shut down and reject late tasks with 503
    snap = inference_executor.get_concurrency_metrics()
    assert snap["is_shutting_down"] is True
    assert snap["pool_initialized"] is False

    async def _call_during_shutdown():
        await inference_executor.run_async(lambda: 42, operation_name="late_call")

    with pytest.raises(InferenceOverloadError) as exc_info:
        asyncio.run(_call_during_shutdown())
    assert exc_info.value.status_code == 503
    assert exc_info.value.error_code == "SERVICE_SHUTTING_DOWN"


def test_concurrent_overview_requests_match_sequential_baseline_and_preserve_isolation():
    """Run simultaneous REAL and DEMO overview requests and verify deterministic predictions with zero cross-talk."""
    headers = make_authenticated_headers(role="HOSPITAL_ADMINISTRATOR")
    payload_a = _sample_state_payload(occupancy=65.0, waiting=14, rate=18.0)
    payload_b = _sample_state_payload(occupancy=92.0, waiting=42, rate=44.0)

    baseline_a = overview_service.get_overview(HospitalState(**payload_a))
    baseline_b = overview_service.get_overview(HospitalState(**payload_b))

    async def _run_batch():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            tasks = [
                ac.post("/api/dashboard/overview", json=payload_a, headers=headers),
                ac.post("/api/dashboard/overview", json=payload_b, headers=headers),
                ac.post("/api/dashboard/overview", json=payload_a, headers=headers),
                ac.post("/api/dashboard/overview", json=payload_b, headers=headers),
                ac.post("/api/predict/deep-learning?horizon=24h&mode=demo", json=payload_a, headers=headers),
                ac.post("/api/predict/deep-learning?horizon=24h&mode=real", json=payload_b, headers=headers),
            ]
            return await asyncio.gather(*tasks)

    responses = asyncio.run(_run_batch())
    for resp in responses:
        assert resp.status_code == 200, resp.text

    for idx in (0, 2):
        body = responses[idx].json()
        assert body["waiting_time"]["waiting_time_minutes"] == pytest.approx(
            baseline_a.waiting_time.waiting_time_minutes, abs=1e-4
        )
        assert body["crowding_risk"]["crowding_level"] == baseline_a.crowding_risk.crowding_level
        assert body["flow_pattern"]["cluster_id"] == baseline_a.flow_pattern.cluster_id
        assert body["surge_detection"]["is_surge"] == baseline_a.surge_detection.is_surge

    for idx in (1, 3):
        body = responses[idx].json()
        assert body["waiting_time"]["waiting_time_minutes"] == pytest.approx(
            baseline_b.waiting_time.waiting_time_minutes, abs=1e-4
        )
        assert body["crowding_risk"]["crowding_level"] == baseline_b.crowding_risk.crowding_level
        assert body["flow_pattern"]["cluster_id"] == baseline_b.flow_pattern.cluster_id
        assert body["surge_detection"]["is_surge"] == baseline_b.surge_detection.is_surge

    # Verify strict REAL vs DEMO isolation under concurrent execution
    demo_resp = responses[4].json()
    real_resp = responses[5].json()
    assert demo_resp["status"] == "demo"
    assert real_resp["status"] == "unavailable"
    assert real_resp["error_code"] == "MISSING_HISTORY"

    conc = inference_executor.get_concurrency_metrics()
    assert conc["completed_requests"] >= 6
    assert conc["active_tasks"] == 0
    assert conc["pending_tasks"] == 0


def test_queue_saturation_and_overview_overload_return_429_with_retry_after(monkeypatch):
    """Verify bounded queue and max_concurrent_overview return deterministic HTTP 429 with Retry-After."""
    headers = make_authenticated_headers(role="HOSPITAL_ADMINISTRATOR")

    # Configure strict limit: 1 worker, 1 pending slot
    monkeypatch.setenv("ERFLOW_INFERENCE_MAX_WORKERS", "1")
    monkeypatch.setenv("ERFLOW_MAX_PENDING_TASKS", "1")
    monkeypatch.setenv("ERFLOW_INFERENCE_QUEUE_TIMEOUT_SECONDS", "2.0")
    monkeypatch.setenv("ERFLOW_INFERENCE_REQUEST_TIMEOUT_SECONDS", "5.0")
    monkeypatch.setenv("ERFLOW_RETRY_AFTER_SECONDS", "3")
    inference_executor.shutdown(wait=True, cancel_futures=True)
    inference_executor.reset_metrics()
    inference_executor.startup(reload_config=True)

    entered = threading.Event()
    release = threading.Event()

    from backend.services.supervised_service import supervised_service as sup_svc

    orig_wt = sup_svc.predict_waiting_time

    def _blocking_wt(state: HospitalState):
        entered.set()
        release.wait(timeout=3.0)
        return orig_wt(state)

    monkeypatch.setattr(sup_svc, "predict_waiting_time", _blocking_wt)

    async def _overload_scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            payload = _sample_state_payload()
            t1 = asyncio.create_task(
                ac.post("/api/predict/waiting-time", json=payload, headers=headers)
            )
            # Wait until request 1 actually occupies the sole worker
            for _ in range(100):
                if entered.is_set():
                    break
                await asyncio.sleep(0.01)
            assert entered.is_set()

            # Request 2 takes the sole pending queue slot
            t2 = asyncio.create_task(
                ac.post("/api/predict/waiting-time", json=payload, headers=headers)
            )
            await asyncio.sleep(0.05)

            # Request 3 must immediately fail with 429 + Retry-After
            r3 = await ac.post("/api/predict/waiting-time", json=payload, headers=headers)
            release.set()
            r1, r2 = await asyncio.gather(t1, t2)
            return r1, r2, r3

    r1, r2, r3 = asyncio.run(_overload_scenario())
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r3.status_code == 429
    assert r3.headers.get("retry-after") == "3"
    assert r3.json()["error_code"] == "INFERENCE_QUEUE_FULL"

    metrics = inference_executor.get_concurrency_metrics()
    assert metrics["rejected_requests"] == 1
    assert metrics["active_tasks"] == 0
    assert metrics["pending_tasks"] == 0


def test_single_model_execution_timeout_returns_504_and_updates_telemetry(monkeypatch):
    """Verify slow single-model inference aborts at request timeout with 504 and records timeout metrics."""
    headers = make_authenticated_headers(role="ADMINISTRATOR")
    monkeypatch.setenv("ERFLOW_INFERENCE_REQUEST_TIMEOUT_SECONDS", "0.15")
    inference_executor.shutdown(wait=True, cancel_futures=True)
    inference_executor.reset_metrics()
    inference_executor.startup(reload_config=True)

    done_sleeping = threading.Event()
    from backend.services.supervised_service import supervised_service as sup_svc

    orig_wt = sup_svc.predict_waiting_time

    def _slow_wt(state: HospitalState):
        time.sleep(0.35)
        done_sleeping.set()
        return orig_wt(state)

    monkeypatch.setattr(sup_svc, "predict_waiting_time", _slow_wt)

    with TestClient(app) as client:
        # Note: TestClient lifespan runs startup(reload_config=True) reading our monkeypatched env var
        resp = client.post(
            "/api/predict/waiting-time",
            json=_sample_state_payload(),
            headers=headers,
        )
        assert resp.status_code == 504
        assert resp.json()["error_code"] == "INFERENCE_EXECUTION_TIMEOUT"

        done_sleeping.wait(timeout=1.0)
        mon_resp = client.get("/api/monitoring", headers=headers)
        assert mon_resp.status_code == 200, mon_resp.text
        mon = mon_resp.json()
        assert mon["models"]["waiting_time_model"]["timeout_count"] >= 1
        assert mon["concurrency"]["timeout_count"] >= 1


def test_overview_partial_timeout_and_partial_exception_preserve_healthy_engines(monkeypatch):
    """When one sub-engine times out or fails inside overview, other 4 engines must still succeed."""
    headers = make_authenticated_headers(role="HOSPITAL_ADMINISTRATOR")
    monkeypatch.setenv("ERFLOW_ENGINE_TIMEOUT_SECONDS", "0.15")
    monkeypatch.setenv("ERFLOW_INFERENCE_REQUEST_TIMEOUT_SECONDS", "5.0")

    from backend.services.deep_learning_service import deep_learning_service as dl_svc
    from backend.services.unsupervised_service import unsupervised_service as unsup_svc

    def _slow_forecast(state: HospitalState, **kwargs):
        time.sleep(0.4)
        raise RuntimeError("Should have already timed out at engine deadline")

    def _failing_surge(state: HospitalState):
        raise RuntimeError("Simulated surge exception")

    monkeypatch.setattr(dl_svc, "forecast_arrivals", _slow_forecast)
    monkeypatch.setattr(unsup_svc, "detect_surge", _failing_surge)

    with TestClient(app) as client:
        resp = client.post(
            "/api/dashboard/overview",
            json=_sample_state_payload(),
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["engine_status"]["forecast"] == "timeout"
        assert data["engine_status"]["surge_detection"] == "failed"
        assert data["engine_status"]["waiting_time"] == "success"
        assert data["engine_status"]["crowding_risk"] == "success"
        assert data["engine_status"]["flow_pattern"] == "success"
        assert data["waiting_time"]["waiting_time_minutes"] > 0


def test_cooperative_cancellation_and_client_disconnect():
    """Verify asyncio task cancellation and disconnect signals propagate via cancel_event without leaking slots."""
    local_exec = ManagedInferenceExecutor(
        InferenceConcurrencyConfig(
            max_workers=2,
            overview_engine_workers=2,
            max_pending_tasks=4,
            max_concurrent_overview=2,
            request_timeout_seconds=5.0,
            queue_timeout_seconds=1.0,
            engine_timeout_seconds=2.0,
        )
    )
    local_exec.startup()
    started = threading.Event()
    observed_cancel = threading.Event()

    def _cooperative_worker():
        started.set()
        for _ in range(100):
            if is_current_inference_cancelled():
                observed_cancel.set()
                raise InferenceCancelledError("Cancelled cleanly")
            time.sleep(0.02)
        return "finished"

    async def _run_and_cancel():
        task = asyncio.create_task(local_exec.run_async(_cooperative_worker, operation_name="coop"))
        for _ in range(50):
            if started.is_set():
                break
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        # Allow worker thread brief moment to observe cancel_event and exit cleanly
        for _ in range(50):
            if observed_cancel.is_set() and local_exec.get_concurrency_metrics()["active_tasks"] == 0:
                break
            await asyncio.sleep(0.01)

    try:
        asyncio.run(_run_and_cancel())
        assert observed_cancel.is_set()
        snap = local_exec.get_concurrency_metrics()
        assert snap["cancelled_requests"] >= 1
        assert snap["active_tasks"] == 0
        assert snap["pending_tasks"] == 0

        # Disconnect simulation via minimal fake Request
        fake_req = SimpleNamespace(is_disconnected=asyncio.coroutine(lambda: True) if hasattr(asyncio, "coroutine") else None)

        async def _always_disconnected():
            return True

        fake_req = SimpleNamespace(is_disconnected=_always_disconnected)

        async def _disconnect_run():
            return await local_exec.run_async(lambda: "ok", request=fake_req, operation_name="disc")

        with pytest.raises(InferenceCancelledError):
            asyncio.run(_disconnect_run())
    finally:
        local_exec.shutdown(wait=True, cancel_futures=True)


def test_max_concurrent_overview_limit_rejects_excess_overviews(monkeypatch):
    """Verify max_concurrent_overview caps heavy overview fan-outs independently of worker count."""
    headers = make_authenticated_headers(role="HOSPITAL_ADMINISTRATOR")
    monkeypatch.setenv("ERFLOW_INFERENCE_MAX_WORKERS", "4")
    monkeypatch.setenv("ERFLOW_MAX_CONCURRENT_OVERVIEW", "1")
    monkeypatch.setenv("ERFLOW_MAX_PENDING_TASKS", "0")
    inference_executor.shutdown(wait=True, cancel_futures=True)
    inference_executor.reset_metrics()
    inference_executor.startup(reload_config=True)

    entered = threading.Event()
    release = threading.Event()
    from backend.services.supervised_service import supervised_service as sup_svc

    orig_wt = sup_svc.predict_waiting_time

    def _blocking_wt(state: HospitalState):
        entered.set()
        release.wait(timeout=3.0)
        return orig_wt(state)

    monkeypatch.setattr(sup_svc, "predict_waiting_time", _blocking_wt)

    async def _run_overview_cap():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            payload = _sample_state_payload()
            t1 = asyncio.create_task(ac.post("/api/dashboard/overview", json=payload, headers=headers))
            for _ in range(100):
                if entered.is_set():
                    break
                await asyncio.sleep(0.01)
            assert entered.is_set()
            r2 = await ac.post("/api/dashboard/overview", json=payload, headers=headers)
            release.set()
            r1 = await t1
            return r1, r2

    r1, r2 = asyncio.run(_run_overview_cap())
    assert r1.status_code == 200
    assert r2.status_code == 429
    assert r2.json()["error_code"] == "OVERVIEW_CAPACITY_EXHAUSTED"
    assert "retry-after" in r2.headers
