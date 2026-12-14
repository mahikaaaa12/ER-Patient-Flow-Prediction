"""Regression tests for ERFlow Calibrated Forecast Uncertainty Intervals."""

from __future__ import annotations

import json
import pathlib
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.schemas.hospital_state import ArrivalObservation, HospitalState
from backend.services.artifact_loader import artifact_loader
from backend.services.deep_learning_service import deep_learning_service
from backend.tests.conftest import attach_test_auth
from backend.utils.forecast_uncertainty import (
    MIN_CALIBRATION_SAMPLES,
    SUPPORTED_COVERAGE_LEVELS,
    classify_interval_quality,
    compute_calibrated_prediction_interval,
    fit_split_conformal_calibration,
)
from backend.utils.forecasting_models import (
    HORIZON_LABELS,
    predict_from_ridge_bundle,
    train_statistical_direct_ridge_bundle,
)

PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[2]
DATASET_PATH = PROJECT_ROOT / "ml_model" / "data" / "ER_dataset.csv"
UNCERTAINTY_JSON = PROJECT_ROOT / "ml_model" / "deep_learning" / "forecast_uncertainty_report.json"


def _make_obs(count: int = 168, base_rate: float = 22.0):
    start = datetime(2026, 11, 1, 0, 0, 0)
    return [
        ArrivalObservation(
            timestamp=(start + timedelta(hours=i)).isoformat(),
            arrival_rate=float(round(base_rate + 6.0 * np.sin(2.0 * np.pi * (i % 24) / 24.0), 1)),
        )
        for i in range(count)
    ]


def test_calibration_data_strictly_excluded_from_point_model_fitting():
    """Verify Statistical Direct Ridge point models never fit on calibration or test rows."""
    artifact_loader.load_all()
    bundle = artifact_loader.ridge_forecaster
    assert bundle["pre_test_anchor_range"][-1] + 24 < bundle["calibration_anchor_range"][0]
    assert bundle["calibration_anchor_range"][-1] + 24 < bundle["final_test_anchor_range"][0]

    # Retraining with corrupted calibration/test rows in a tmp copy leaves weights & scalers bit-identical?
    # Verify bundled calibration counts match unseen splits.calibration (816 rows).
    cal_spec = bundle["uncertainty_calibration"]
    assert cal_spec["calibration_sample_count"] == 816
    assert cal_spec["method"] == "normalized_split_conformal"
    for lvl_str in ("80%", "90%", "95%"):
        assert lvl_str in cal_spec["quantiles_by_level"]
        assert set(cal_spec["quantiles_by_level"][lvl_str]["cumulative"].keys()) == set(HORIZON_LABELS)
        assert len(cal_spec["quantiles_by_level"][lvl_str]["hourly_steps"]) == 24


def test_coverage_levels_monotonicity_empirical_report_and_high_arrival():
    """Verify 80% < 90% < 95% widths, non-negative bounds, and empirical holdout evaluation."""
    assert UNCERTAINTY_JSON.exists(), "Run `python -m backend.utils.forecast_uncertainty` first."
    report = json.loads(UNCERTAINTY_JSON.read_text(encoding="utf-8"))

    assert report["chronological_isolation"]["calibration_rows_unseen_by_model"] == 816
    assert report["chronological_isolation"]["point_model_fit_range"][1] + 24 < report["chronological_isolation"]["calibration_range"][0]
    assert report["chronological_isolation"]["calibration_range"][1] + 24 < report["chronological_isolation"]["final_test_range"][0]

    cal_spec = report["calibration_spec"]
    prev_w = 0.0
    for cov in SUPPORTED_COVERAGE_LEVELS:
        iv = compute_calibrated_prediction_interval(
            predicted_value=25.0,
            horizon_label="1h",
            calibration_spec=cal_spec,
            coverage_level=cov,
        )
        assert iv["is_available"] is True
        assert 0.0 <= iv["lower"] <= 25.0 <= iv["upper"]
        w = iv["upper"] - iv["lower"]
        assert w > prev_w
        prev_w = w

    # Empirical out-of-sample coverage >= nominal for all 4 horizons at 80%, 90%, 95%
    eval_tbl = report["holdout_interval_evaluation"]
    for cov_str, nom in (("80%", 0.80), ("90%", 0.90), ("95%", 0.95)):
        for h in HORIZON_LABELS:
            norm_m = eval_tbl[cov_str][h]["normalized_split_conformal"]
            assert norm_m["overall"]["empirical_coverage"] >= nom
            assert norm_m["overall"]["interval_score"] > 0.0
            assert norm_m["high_arrival_ge_p90"]["sample_count"] == 193

    # Verify normalized conformal improves high-arrival surge coverage at 1h 90% vs constant-width symmetric
    hi_norm_90 = eval_tbl["90%"]["1h"]["normalized_split_conformal"]["high_arrival_ge_p90"]["empirical_coverage"]
    hi_sym_90 = eval_tbl["90%"]["1h"]["symmetric_split_conformal"]["high_arrival_ge_p90"]["empirical_coverage"]
    assert hi_norm_90 > hi_sym_90

    for chart_rel in report["charts_generated"]:
        p = PROJECT_ROOT / chart_rel
        assert p.exists()
        assert p.stat().st_size > 10_000


def test_domain_boundaries_invalid_bounds_and_insufficient_calibration():
    """Verify domain bounds never go negative silently and insufficient calibration returns unavailable."""
    artifact_loader.load_all()
    cal_spec = artifact_loader.ridge_forecaster["uncertainty_calibration"]

    # Near-zero predicted count triggers explicit domain_bounded=True and preserves raw_lower
    low_iv = compute_calibrated_prediction_interval(
        predicted_value=1.0,
        horizon_label="1h",
        calibration_spec=cal_spec,
        coverage_level=0.95,
    )
    assert low_iv["is_available"] is True
    assert low_iv["lower"] == 0.0
    assert low_iv["raw_lower"] < 0.0
    assert low_iv["domain_bounded"] is True

    # Invalid/inverted/non-finite bounds detected cleanly
    st_inv, msg_inv = classify_interval_quality(predicted_val=20.0, lower=25.0, upper=15.0, nominal_coverage=0.90)
    assert st_inv == "invalid"
    assert "inverted" in msg_inv.lower()

    st_wide, msg_wide = classify_interval_quality(
        predicted_val=20.0, lower=0.0, upper=40.0, nominal_coverage=0.95, empirical_coverage=0.98
    )
    assert st_wide == "wide_interval"
    assert msg_wide is not None

    # Insufficient calibration data (< 30 samples) raises in fit and returns explicit unavailable in compute
    with pytest.raises(ValueError, match="Insufficient out-of-sample"):
        fit_split_conformal_calibration(
            y_cal_cum=np.ones((10, 4)),
            pred_cal_cum=np.ones((10, 4)),
        )

    unavail = compute_calibrated_prediction_interval(
        predicted_value=20.0,
        horizon_label="1h",
        calibration_spec={"calibration_sample_count": MIN_CALIBRATION_SAMPLES - 1},
        coverage_level=0.90,
    )
    assert unavail["is_available"] is False
    assert unavail["quality_status"] == "unavailable"
    assert unavail["lower"] is None and unavail["upper"] is None

    unavail_none = compute_calibrated_prediction_interval(
        predicted_value=20.0, horizon_label="1h", calibration_spec=None, coverage_level=0.90
    )
    assert unavail_none["is_available"] is False


def test_api_and_service_intervals_coverage_levels_and_unavailable_cases(monkeypatch):
    """Test 80%/90%/95% intervals in REAL API, unavailable in DEMO/7d/30d, and 422 on invalid coverage."""
    client = TestClient(app)
    attach_test_auth(client)

    obs = _make_obs(168, base_rate=24.0)
    payload = HospitalState(
        arrival_rate=24.0,
        arrival_observations=obs,
    ).model_dump()

    r_80 = client.post("/api/forecast/arrivals?horizon=24h&mode=real&coverage_level=0.80", json=payload)
    r_90 = client.post("/api/forecast/arrivals?horizon=24h&mode=real&coverage_level=0.90", json=payload)
    r_95 = client.post("/api/forecast/arrivals?horizon=24h&mode=real&coverage_level=0.95", json=payload)
    assert r_80.status_code == 200 and r_90.status_code == 200 and r_95.status_code == 200

    b80, b90, b95 = r_80.json(), r_90.json(), r_95.json()
    for body, cov in ((b80, 0.80), (b90, 0.90), (b95, 0.95)):
        assert body["forecast_horizon_hours"] == 24
        assert body["predicted_arrivals"] == body["horizons"]["24h"]
        pi = body["prediction_interval"]
        assert pi["is_available"] is True
        assert pi["nominal_coverage"] == cov
        assert pi["empirical_coverage"] >= cov
        assert 0.0 <= pi["lower"] <= body["predicted_arrivals"] <= pi["upper"]
        assert len(body["horizon_predictions"]) == 4
        assert body["horizon_predictions"][2]["forecast_horizon_hours"] == 6
        assert "NOT model confidence" in body["uncertainty_disclaimer"]

    assert b80["prediction_interval"]["interval_width"] < b90["prediction_interval"]["interval_width"]
    assert b90["prediction_interval"]["interval_width"] < b95["prediction_interval"]["interval_width"]

    # Hourly forecast timeline points include calibrated lower/upper band
    fc_pts = [p for p in b90["series"] if p["kind"] == "forecast"]
    assert len(fc_pts) == 24
    assert all(0.0 <= p["lower"] <= p["value"] <= p["upper"] for p in fc_pts)

    # Unsupported coverage level rejected cleanly (422)
    r_bad = client.post("/api/forecast/arrivals?horizon=24h&mode=real&coverage_level=0.50", json=payload)
    assert r_bad.status_code == 422

    # DEMO mode and 7d/30d multi-day extrapolations explicitly mark interval unavailable
    r_demo = client.post("/api/forecast/arrivals?horizon=24h&mode=demo", json={"arrival_rate": 24.0})
    assert r_demo.status_code == 200
    assert r_demo.json()["prediction_interval"]["is_available"] is False
    assert r_demo.json()["prediction_interval"]["quality_status"] == "unavailable"

    r_7d = client.post("/api/forecast/arrivals?horizon=7d&mode=real", json=payload)
    assert r_7d.status_code == 200
    assert r_7d.json()["prediction_interval"]["is_available"] is False

    # Simulated insufficient calibration bundle in REAL mode -> explicit unavailable interval rather than inventing bounds
    monkeypatch.setitem(
        artifact_loader.ridge_forecaster,
        "uncertainty_calibration",
        {"calibration_sample_count": 5, "quantiles_by_level": {}},
    )
    resp_uncal = deep_learning_service.forecast_arrivals(HospitalState(arrival_observations=obs), horizon="24h", mode="real")
    assert resp_uncal.is_available is True
    assert resp_uncal.prediction_interval.is_available is False
    assert "Insufficient" in (resp_uncal.prediction_interval.unavailable_reason or "")
