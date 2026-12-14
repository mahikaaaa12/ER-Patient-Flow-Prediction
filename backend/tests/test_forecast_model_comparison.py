"""Regression tests for ERFlow Comparative Forecast Evaluation, Seasonal Naive,
Alignment Fix, Production Ridge Replacement, and Chatbot Delegation.
"""

from __future__ import annotations

import json
import pathlib
from datetime import datetime

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.schemas.hospital_state import ArrivalObservation, HospitalState
from backend.services.artifact_loader import artifact_loader
from backend.services.deep_learning_service import deep_learning_service
from backend.tests.conftest import attach_test_auth
from backend.utils.forecasting_models import (
    REQUIRED_HISTORY_HOURS,
    SeasonalNaiveForecaster,
    predict_from_ridge_bundle,
)
from backend.utils.time_series_validation import create_chronological_splits, validate_and_align_series

PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[2]
DATASET_PATH = PROJECT_ROOT / "ml_model" / "data" / "ER_dataset.csv"
COMPARISON_JSON = PROJECT_ROOT / "ml_model" / "deep_learning" / "forecast_comparison_report.json"
CHARTS_DIR = PROJECT_ROOT / "ml_model" / "charts"


def test_seasonal_naive_period_selection_and_forecasting():
    """Verify seasonal naive chooses empirical 168h weekly periodicity from validation data and rejects short history."""
    df, _ = validate_and_align_series(pd.read_csv(DATASET_PATH), strict_continuity=True)
    splits = create_chronological_splits(df, history_length=336, max_horizon=24, purge_gap=24)

    forecaster, period_scores = SeasonalNaiveForecaster.select_period_from_data(
        df, splits.validation, candidate_periods=(24, 48, 168)
    )
    assert forecaster.period_hours == 168
    assert period_scores[168]["1h_mae"] < period_scores[24]["1h_mae"]

    sample_idx = int(splits.final_test[0])
    rates_hist = df["arrival_rate"].iloc[sample_idx - 167 : sample_idx + 1].to_list()
    out = forecaster.predict_horizons(rates_hist)
    assert set(out.keys()) == {"1h", "3h", "6h", "24h"}
    assert out["1h"] == float(round(rates_hist[0], 1))
    assert out["24h"] == float(round(sum(rates_hist[:24]), 1))

    with pytest.raises(ValueError, match="requires >= 168 hours"):
        forecaster.predict_horizons(rates_hist[:50])


def test_production_end_offset_alignment_and_artifact_parity():
    """
    Verify DeepLearningService executes Statistical Direct Ridge with exact end_offset=0 alignment
    matching direct artifact inference over the exact same ER_dataset 168h slice.
    """
    artifact_loader.load_all()
    df = pd.read_csv(DATASET_PATH)
    anchor_idx = 7550  # Inside untouched holdout region (>= 7500)
    hist_slice = df.iloc[anchor_idx - REQUIRED_HISTORY_HOURS + 1 : anchor_idx + 1]

    obs = [
        ArrivalObservation(
            timestamp=datetime.fromisoformat(str(r.timestamp)).isoformat(),
            arrival_rate=float(r.arrival_rate),
        )
        for r in hist_slice.itertuples(index=False)
    ]
    last_row = hist_slice.iloc[-1]
    state = HospitalState(
        arrival_rate=float(last_row["arrival_rate"]),
        hour_of_day=int(last_row["hour_of_day"]),
        day_of_week=int(last_row["day_of_week"]),
        month=int(last_row["month"]),
        arrival_observations=obs,
    )

    resp = deep_learning_service.forecast_arrivals(state, horizon="24h", mode="real")
    assert resp.is_available is True
    assert resp.model_name == "Statistical Direct Ridge Forecaster"
    assert resp.model_version == "2.0.0"
    assert "PASS" in (resp.validation_status or "")
    assert resp.forecast_source == "EXPLICIT_TIMESTAMPED_OBSERVATIONS"

    raw_cum, _ = predict_from_ridge_bundle(
        artifact_loader.ridge_forecaster,
        hist_slice["arrival_rate"].to_list(),
        hist_slice["hour_of_day"].to_list(),
        hist_slice["day_of_week"].to_list(),
        hist_slice["month"].to_list(),
    )
    assert resp.horizons["1h"] == pytest.approx(round(float(max(1.0, raw_cum[0])), 1), abs=0.2)
    assert resp.horizons["24h"] == pytest.approx(round(float(max(1.0, raw_cum[3])), 1), abs=1.0)


def test_comparative_report_charts_and_ridge_superiority_verified():
    """Verify reproducible comparison JSON + 3 charts exist and justify LSTM replacement."""
    assert COMPARISON_JSON.exists(), "Run `python -m backend.utils.forecast_model_comparison` first."
    report = json.loads(COMPARISON_JSON.read_text(encoding="utf-8"))

    assert report["recommendation"]["replace_lstm_in_production"] is True
    assert report["recommendation"]["selected_production_model"] == "Statistical Direct Ridge Forecaster"
    assert report["seasonality_analysis"]["selected_seasonal_period_hours"] == 168
    assert report["alignment_investigation"]["max_abs_diff_vs_csv_end_offset_minus1_first15"] == 0.0
    assert report["alignment_investigation"]["max_abs_diff_vs_csv_end_offset_0_first15"] > 0.0

    comp = report["final_untouched_test_comparison"]
    ridge_h = comp["statistical_direct_ridge"]["horizons"]
    lstm_h = comp["lstm_prod_runtime"]["horizons"]
    for lbl in ("1h", "3h", "6h", "24h"):
        assert ridge_h[lbl]["mae"] < lstm_h[lbl]["mae"]
        assert ridge_h[lbl]["rmse"] < lstm_h[lbl]["rmse"]

    # High-arrival period superiority (>= P90)
    ridge_hi = comp["statistical_direct_ridge"]["slices"]["arrival_regimes"]["high_arrival_ge_p90"]
    lstm_hi = comp["lstm_prod_runtime"]["slices"]["arrival_regimes"]["high_arrival_ge_p90"]
    assert ridge_hi["1h"]["mae"] < lstm_hi["1h"]["mae"]
    assert ridge_hi["24h"]["mae"] < lstm_hi["24h"]["mae"]

    for chart_rel in report["charts_generated"]:
        p = PROJECT_ROOT / chart_rel
        assert p.exists(), f"Missing generated chart: {chart_rel}"
        assert p.stat().st_size > 10_000


def test_chatbot_adapter_and_backend_routes_expose_updated_forecaster_metadata(monkeypatch):
    """Ensure API endpoints and Chatbot PatientVolumeModelAdapter surface authoritative Ridge metadata."""
    import os
    import httpx

    client = TestClient(app)
    attach_test_auth(client)

    res = client.post("/api/forecast/arrivals?horizon=24h&mode=demo", json={"arrival_rate": 24.0})
    assert res.status_code == 200
    body = res.json()
    assert body["model_name"] == "Statistical Direct Ridge Forecaster"
    assert body["model_version"] == "2.0.0"
    assert body["forecast_source"] == "DEMO_CONFIGURED_HISTORY"

    # Verify chatbot HTTP client adapter maps authoritative backend metadata identically via MockTransport
    monkeypatch.syspath_prepend(str(PROJECT_ROOT / "chatbot"))
    from app.ml_service.ml_interface import PredictionInputData
    from app.ml_service.model_adapters import BackendAPIClient, PatientVolumeModelAdapter

    def _asgi_handler(request: httpx.Request) -> httpx.Response:
        tc_resp = client.request(
            request.method,
            str(request.url.raw_path, "ascii"),
            content=request.content,
            headers={"Authorization": client.headers["Authorization"], "Content-Type": "application/json"},
        )
        return httpx.Response(tc_resp.status_code, json=tc_resp.json(), headers=dict(tc_resp.headers))

    bridge_client = BackendAPIClient(
        base_url="http://testserver",
        internal_token=os.environ.get("BACKEND_INTERNAL_AUTH_TOKEN"),
        transport=httpx.MockTransport(_asgi_handler),
    )
    adapter = PatientVolumeModelAdapter(backend_client=bridge_client)
    cb_resp = adapter.predict_patient_volume(
        PredictionInputData(features={"arrival_rate": 24.0, "mode": "demo"}, time_window="24h")
    )
    assert cb_resp.is_available is True
    assert cb_resp.model_name == "Statistical Direct Ridge Forecaster"
    assert cb_resp.model_version == "2.0.0"
    assert cb_resp.metadata["source_type"] == "backend_prediction"
    assert cb_resp.metadata["forecast_source"] == "DEMO_CONFIGURED_HISTORY"
