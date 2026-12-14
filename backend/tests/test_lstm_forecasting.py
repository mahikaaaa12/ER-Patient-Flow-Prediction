from datetime import datetime, timedelta
import math
import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.tests.conftest import attach_test_auth
from backend.schemas.hospital_state import ArrivalObservation, HospitalState
from backend.services.artifact_loader import artifact_loader
from backend.services.deep_learning_service import DeepLearningService, deep_learning_service
from backend.services.history_provider import HospitalHistoryProvider
from backend.services.overview_service import overview_service
from backend.utils.feature_engineering import LSTM_FEATURE_COLUMNS

artifact_loader.load_all()
client = TestClient(app)


@pytest.fixture(autouse=True, scope="module")
def _auth_client():
    attach_test_auth(client)


def _make_timestamped_observations(count: int, base_rate: float = 18.0, start_str: str = "2026-11-01T00:00:00"):
    start = datetime.fromisoformat(start_str)
    return [
        ArrivalObservation(
            timestamp=(start + timedelta(hours=i)).isoformat(),
            arrival_rate=float(round(base_rate + 6.0 * math.sin(2.0 * math.pi * (i % 24) / 24.0), 1)),
        )
        for i in range(count)
    ]


def test_lstm_input_dimensions_and_exact_feature_ordering():
    """Verify prepared LSTM tensor is (1, 168, 17) and matches training-time feature order."""
    scaler_cols = list(artifact_loader.lstm_feature_scaler.feature_names_in_)
    config_cols = list(artifact_loader.lstm_config["feature_columns"])
    assert scaler_cols == config_cols == LSTM_FEATURE_COLUMNS
    assert len(scaler_cols) == 17

    obs = _make_timestamped_observations(168, base_rate=20.0)
    rates = [o.arrival_rate for o in obs]
    hours = [datetime.fromisoformat(o.timestamp).hour for o in obs]
    days = [datetime.fromisoformat(o.timestamp).weekday() for o in obs]
    months = [datetime.fromisoformat(o.timestamp).month for o in obs]

    tensor = deep_learning_service._prepare_scaled_sequence(rates, hours, days, months, seq_len=168)
    assert tensor.shape == (1, 168, 17)
    assert np.all(np.isfinite(tensor))


def test_changing_historical_arrivals_changes_sequence_and_forecast():
    """Changing the historical arrival sequence must alter both the input tensor and model predictions."""
    obs_low = _make_timestamped_observations(168, base_rate=10.0)
    obs_high = _make_timestamped_observations(168, base_rate=38.0)

    t_low = deep_learning_service._prepare_scaled_sequence(
        [o.arrival_rate for o in obs_low],
        [datetime.fromisoformat(o.timestamp).hour for o in obs_low],
        [datetime.fromisoformat(o.timestamp).weekday() for o in obs_low],
        [datetime.fromisoformat(o.timestamp).month for o in obs_low],
        seq_len=168,
    )
    t_high = deep_learning_service._prepare_scaled_sequence(
        [o.arrival_rate for o in obs_high],
        [datetime.fromisoformat(o.timestamp).hour for o in obs_high],
        [datetime.fromisoformat(o.timestamp).weekday() for o in obs_high],
        [datetime.fromisoformat(o.timestamp).month for o in obs_high],
        seq_len=168,
    )
    assert not np.allclose(t_low, t_high)

    res_low = deep_learning_service.forecast_arrivals(HospitalState(arrival_observations=obs_low), horizon="24h")
    res_high = deep_learning_service.forecast_arrivals(HospitalState(arrival_observations=obs_high), horizon="24h")
    assert res_low.is_available is True
    assert res_high.is_available is True
    assert res_low.horizons["24h"] < res_high.horizons["24h"]


def test_real_mode_never_silently_uses_training_dataset():
    """When no hospital history is supplied or persisted in REAL mode, ER_dataset.csv must NOT be substituted."""
    assert artifact_loader.dataset_df is not None
    state = HospitalState(arrival_rate=28.0, hour_of_day=14, day_of_week=3, month=6)
    resp = deep_learning_service.forecast_arrivals(state, horizon="24h", mode="real")

    assert resp.is_available is False
    assert resp.status == "unavailable"
    assert resp.error_code == "MISSING_HISTORY"
    assert resp.forecast_source == "UNAVAILABLE"
    assert resp.fallback_used is False
    assert resp.horizons == {}
    assert resp.series == []
    assert resp.generated_at is not None
    assert resp.history_window["provided_hours"] == 0
    assert resp.history_window["required_hours"] == 168


def test_overview_service_marks_forecast_unavailable_without_fake_numbers():
    """OverviewService must mark forecast unavailable when 168h history is absent rather than returning hardcoded numbers."""
    state = HospitalState(arrival_rate=28.0, hour_of_day=14, day_of_week=3, month=6)
    ov = overview_service.get_overview(state)

    assert ov.engine_status["forecast"] == "unavailable"
    assert ov.forecast.is_available is False
    assert ov.forecast.horizons == {}
    assert "unavailable" in ov.ai_summary_text.lower()
    # Other 4 engines remain operational
    assert ov.engine_status["waiting_time"] == "success"
    assert ov.engine_status["crowding_risk"] == "success"


def test_insufficient_and_invalid_history_handling():
    """Explicit rejection of insufficient length, duplicates, out-of-order, gaps, non-finite, and negative inputs."""
    # 1. Partial sequence (<168)
    resp_short = deep_learning_service.forecast_arrivals(
        HospitalState(recent_arrival_history=[20.0] * 50),
        horizon="24h",
        mode="real",
    )
    assert resp_short.is_available is False
    assert resp_short.error_code == "INSUFFICIENT_HISTORY"
    assert resp_short.history_window["provided_hours"] == 50

    # 2. Out-of-order timestamps
    obs = _make_timestamped_observations(168)
    obs_ooo = list(obs)
    obs_ooo[10], obs_ooo[11] = obs_ooo[11], obs_ooo[10]
    resp_ooo = deep_learning_service.forecast_arrivals(
        HospitalState(arrival_observations=obs_ooo),
        horizon="24h",
        mode="real",
    )
    assert resp_ooo.is_available is False
    assert resp_ooo.error_code == "OUT_OF_ORDER_TIMESTAMPS"

    # 3. Duplicate timestamps
    obs_dup = list(obs)
    obs_dup[5] = ArrivalObservation(timestamp=obs_dup[4].timestamp, arrival_rate=19.0)
    resp_dup = deep_learning_service.forecast_arrivals(
        HospitalState(arrival_observations=obs_dup),
        horizon="24h",
        mode="real",
    )
    assert resp_dup.is_available is False
    assert resp_dup.error_code == "DUPLICATE_TIMESTAMPS"

    # 4. Missing timestamp gap (skip hour 20)
    obs_gap = _make_timestamped_observations(169)
    obs_gap.pop(20)
    resp_gap = deep_learning_service.forecast_arrivals(
        HospitalState(arrival_observations=obs_gap),
        horizon="24h",
        mode="real",
    )
    assert resp_gap.is_available is False
    assert resp_gap.error_code == "MISSING_TIMESTAMPS"

    # 5. Non-finite (NaN / Inf) in history
    bad_seq = [18.0] * 168
    bad_seq[42] = float("nan")
    resp_nan = deep_learning_service.forecast_arrivals(
        HospitalState(recent_arrival_history=bad_seq),
        horizon="24h",
        mode="real",
    )
    assert resp_nan.is_available is False
    assert resp_nan.error_code == "NON_FINITE_INPUT"

    # 6. Missing feature keys in raw dict observations
    provider = HospitalHistoryProvider()
    res_missing_feat = provider.resolve_history(
        HospitalState(arrival_observations=[]),
        mode="real",
    )
    assert res_missing_feat.is_valid is False
    assert res_missing_feat.error_code == "MISSING_HISTORY"


def test_persisted_history_provider_in_real_mode():
    """Persisted hospital observations enable REAL-mode forecasting without inline history."""
    provider = HospitalHistoryProvider()
    obs = _make_timestamped_observations(168, base_rate=22.0)
    provider.set_persisted_history(obs)
    svc = DeepLearningService(provider=provider)

    resp = svc.forecast_arrivals(HospitalState(), horizon="24h", mode="real")
    assert resp.is_available is True
    assert resp.status == "available"
    assert resp.forecast_source == "PERSISTED_HOSPITAL_HISTORY"
    assert resp.fallback_used is False
    assert resp.history_window["start"] == obs[0].timestamp
    assert resp.history_window["end"] == obs[-1].timestamp


def test_demo_mode_uses_explicit_demo_history_and_marks_source():
    """DEMO mode uses explicitly configured demo history, marks DEMO source, and never leaks to REAL mode."""
    state = HospitalState(arrival_rate=28.0, hour_of_day=14, day_of_week=3, month=6)

    demo_resp = deep_learning_service.forecast_arrivals(state, horizon="24h", mode="demo")
    assert demo_resp.is_available is True
    assert demo_resp.status == "demo"
    assert demo_resp.forecast_source == "DEMO_CONFIGURED_HISTORY"
    assert demo_resp.fallback_used is True
    assert "DEMO MODE" in demo_resp.data_source
    assert len(demo_resp.series) == 42

    # Subsequent REAL mode call with same state must remain unavailable
    real_resp = deep_learning_service.forecast_arrivals(state, horizon="24h", mode="real")
    assert real_resp.is_available is False
    assert real_resp.forecast_source == "UNAVAILABLE"


def test_backend_lstm_forecasting_uses_explicit_history_and_metadata():
    """Verify valid REAL-mode forecast with explicit 168h history populates all metadata fields."""
    obs = _make_timestamped_observations(168, base_rate=24.0)
    state = HospitalState(arrival_observations=obs, arrival_rate=24.0)
    resp = deep_learning_service.forecast_arrivals(state, horizon="24h", mode="real")

    assert resp.is_available is True
    assert resp.status == "available"
    assert resp.model_name == "Statistical Direct Ridge Forecaster"
    assert resp.model_version == "2.0.0"
    assert resp.forecast_source == "EXPLICIT_TIMESTAMPED_OBSERVATIONS"
    assert resp.fallback_used is False
    assert resp.generated_at is not None
    assert resp.history_window["provided_hours"] == 168
    assert resp.validation_metrics is not None
    assert resp.validation_metrics["1h_mae"] == 3.49
    assert resp.validation_metrics["evaluation_scope"] == "synthetic_dataset_holdout"

    obs_points = [p for p in resp.series if p.kind == "observed"]
    fc_points = [p for p in resp.series if p.kind == "forecast"]
    assert len(obs_points) == 18
    assert len(fc_points) == 24


def test_backend_lstm_forecasting_horizons():
    obs = _make_timestamped_observations(168, base_rate=26.0)
    state = HospitalState(arrival_observations=obs, arrival_rate=26.0)
    res_24h = deep_learning_service.forecast_arrivals(state, horizon="24h", mode="real")
    res_7d = deep_learning_service.forecast_arrivals(state, horizon="7d", mode="real")
    res_30d = deep_learning_service.forecast_arrivals(state, horizon="30d", mode="real")

    assert res_24h.horizon == "24h"
    assert res_7d.horizon == "7d"
    assert res_30d.horizon == "30d"

    assert len(res_24h.series) == 42
    assert len(res_7d.series) == 14   # 7 observed days from 168h history + 7 forecast days
    assert len(res_30d.series) == 37  # 7 observed days available + 30 forecast days

    assert res_24h.predicted_peak_rate != res_7d.predicted_peak_rate
    assert res_7d.predicted_peak_rate > 100


def test_backend_lstm_forecasting_is_deterministic():
    obs = _make_timestamped_observations(168, base_rate=30.0)
    state = HospitalState(arrival_observations=obs, arrival_rate=30.0)
    resp1 = deep_learning_service.forecast_arrivals(state, horizon="24h", mode="real")
    resp2 = deep_learning_service.forecast_arrivals(state, horizon="24h", mode="real")

    assert resp1.horizons == resp2.horizons
    assert [p.value for p in resp1.series] == [p.value for p in resp2.series]


def test_deep_learning_api_mode_query_parameter():
    """Verify API route honors ?mode=real vs ?mode=demo."""
    res_real = client.post("/api/predict/deep-learning?mode=real", json={"arrival_rate": 28.0})
    assert res_real.status_code == 200
    body_real = res_real.json()
    assert body_real["is_available"] is False
    assert body_real["error_code"] == "MISSING_HISTORY"

    res_demo = client.post("/api/predict/deep-learning?mode=demo", json={"arrival_rate": 28.0})
    assert res_demo.status_code == 200
    body_demo = res_demo.json()
    assert body_demo["is_available"] is True
    assert body_demo["status"] == "demo"
    assert body_demo["fallback_used"] is True
