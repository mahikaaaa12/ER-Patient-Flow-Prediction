import pytest
from app.ml_service.backend_client import backend_client
from app.ml_service.model_adapters import WaitingTimeModelAdapter, CrowdingModelAdapter
from app.schemas.prediction_schema import PredictionInputData


@pytest.fixture
def loaded_adapters():
    return (
        WaitingTimeModelAdapter(backend_client=backend_client),
        CrowdingModelAdapter(backend_client=backend_client),
    )


def test_xai_does_not_change_prediction(loaded_adapters):
    wt_adapter, cr_adapter = loaded_adapters
    inp = PredictionInputData(
        features={
            "arrival_rate": 32.0,
            "occupancy_percent": 82.0,
            "patients_waiting": 24,
            "available_beds": 8,
            "available_doctors": 5,
            "available_nurses": 9,
            "severity_level": 3.0,
            "hour_of_day": 18,
            "day_of_week": 4,
            "month": 7,
        }
    )

    res1 = wt_adapter.predict_waiting_time(inp)
    res2 = wt_adapter.predict_waiting_time(inp)
    assert res1.is_available is True
    assert res1.prediction["estimated_wait_minutes"] == res2.prediction["estimated_wait_minutes"]

    cr_res1 = cr_adapter.predict_crowding(inp)
    cr_res2 = cr_adapter.predict_crowding(inp)
    assert cr_res1.is_available is True
    assert cr_res1.prediction["crowding_level"] == cr_res2.prediction["crowding_level"]
    assert cr_res1.prediction["crowding_score"] == cr_res2.prediction["crowding_score"]


def test_xai_explanation_fields_validity(loaded_adapters):
    wt_adapter, cr_adapter = loaded_adapters
    inp = PredictionInputData(
        features={
            "arrival_rate": 35.0,
            "occupancy_percent": 85.0,
            "patients_waiting": 30,
            "available_beds": 5,
            "available_doctors": 4,
            "available_nurses": 8,
            "severity_level": 3.5,
            "hour_of_day": 19,
        }
    )

    res = wt_adapter.predict_waiting_time(inp)
    assert res.is_available is True
    assert "explanation" in res.prediction
    explanation = res.prediction["explanation"]
    assert "top_factors" in explanation
    assert len(explanation["top_factors"]) > 0

    for factor in explanation["top_factors"]:
        assert isinstance(factor["feature"], str)
        assert factor["direction"] in ["increases", "decreases"]

    cr_res = cr_adapter.predict_crowding(inp)
    assert cr_res.is_available is True
    assert "explanation" in cr_res.prediction
    assert len(cr_res.prediction["explanation"]["top_factors"]) > 0
