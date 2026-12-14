import pytest
from app.schemas.prediction_schema import PredictionInputData
from app.ml_service.model_registry import model_registry


def test_lstm_model_registered_and_loaded():
    model = model_registry.get_model("patient_volume_model")
    assert model is not None
    assert hasattr(model, "predict_patient_volume")


def test_lstm_real_mode_requires_history_and_never_fabricates():
    """Without 168h observations in REAL mode, chatbot proxy must preserve backend unavailability."""
    model = model_registry.get_model("patient_volume_model")
    input_data = PredictionInputData(
        features={"arrival_rate": 32.0, "hour_of_day": 14, "day_of_week": 2, "month": 5, "mode": "real"},
        triage_level="Standard",
        time_window="24h",
    )
    resp = model.predict_patient_volume(input_data)
    assert resp.is_available is False
    assert resp.prediction is None
    assert (resp.metadata or {}).get("error_code") == "MISSING_HISTORY"


def test_lstm_inference_outputs_deterministic_with_explicit_history():
    model = model_registry.get_model("patient_volume_model")
    history_168 = [20.0 + (i % 10) for i in range(168)]
    input_data = PredictionInputData(
        features={
            "arrival_rate": 25.0,
            "hour_of_day": 10,
            "day_of_week": 1,
            "month": 3,
            "mode": "real",
            "recent_arrival_history": history_168,
        },
        triage_level="Standard",
        time_window="24h",
    )

    resp1 = model.predict_patient_volume(input_data)
    resp2 = model.predict_patient_volume(input_data)

    assert resp1.is_available is True
    assert resp2.is_available is True
    assert resp1.prediction["horizons"] == resp2.prediction["horizons"]
    assert resp1.prediction["predicted_volume"] == resp2.prediction["predicted_volume"]
    forecast_pts = [p for p in resp1.prediction["series"] if p.get("kind") == "forecast"]
    assert len(forecast_pts) == 24


def test_lstm_horizons_cumulative_monotonicity():
    model = model_registry.get_model("patient_volume_model")
    history_168 = [22.0 + (i % 12) for i in range(168)]
    input_data = PredictionInputData(
        features={
            "arrival_rate": 35.0,
            "hour_of_day": 18,
            "day_of_week": 4,
            "month": 8,
            "mode": "real",
            "recent_arrival_history": history_168,
        },
        triage_level="Standard",
        time_window="24h",
    )
    resp = model.predict_patient_volume(input_data)
    h = resp.prediction["horizons"]

    assert h["1h"] >= 1
    assert h["3h"] >= h["1h"]
    assert h["6h"] >= h["3h"]
    assert h["24h"] >= h["6h"]
