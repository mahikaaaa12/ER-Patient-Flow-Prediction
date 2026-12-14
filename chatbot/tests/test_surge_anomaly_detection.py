import pytest
from app.ml_service.backend_client import backend_client
from app.ml_service.model_adapters import HighDemandModelAdapter
from app.schemas.prediction_schema import PredictionInputData, Intent, PredictionRequest
from app.ml_service.prediction_service import prediction_service
from app.ml_service.model_registry import model_registry


@pytest.fixture
def surge_adapter():
    """Returns HighDemandModelAdapter proxying strictly to authoritative backend /api/surge/detect."""
    return HighDemandModelAdapter(backend_client=backend_client)


def test_surge_detection_normal_conditions(surge_adapter):
    """Normal daytime conditions within diurnal baseline (18 pts/hr, 50% occupancy) -> No surge."""
    inp = PredictionInputData(
        features={
            "arrival_rate": 18.0,
            "occupancy_percent": 50.0,
            "patients_waiting": 10,
            "available_beds": 10,
            "available_doctors": 5,
            "available_nurses": 8,
            "severity_level": 2.0,
            "hour_of_day": 14,
        }
    )
    res = surge_adapter.predict_high_demand_period(inp)

    assert res.is_available is True
    assert isinstance(res.prediction, dict)
    assert res.prediction["is_surge"] is False
    assert res.prediction["is_high_demand_expected"] is False
    assert res.prediction["status"] == "NORMAL OPERATIONAL LOAD"
    assert res.prediction["severity"] == "Low"
    assert res.prediction["model_name"] == "Hybrid K-Means and Statistical Surge Detector"


def test_surge_detection_high_arrival_rate(surge_adapter):
    """High arrival rate (42 pts/hr at hour 18 -> Z=+2.67 >= 2.5) triggers Moderate surge without high occupancy."""
    inp = PredictionInputData(
        features={
            "arrival_rate": 42.0,
            "occupancy_percent": 60.0,
            "patients_waiting": 15,
            "hour_of_day": 18,
        }
    )
    res = surge_adapter.predict_high_demand_period(inp)

    assert res.is_available is True
    assert res.prediction["is_surge"] is True
    assert res.prediction["is_high_demand_expected"] is True
    assert res.prediction["alert_state"] == "SURGE_DETECTED"
    assert res.prediction["status"] == "ANOMALOUS SURGE DETECTED"
    assert res.prediction["severity"] == "Moderate"
    assert "statistical_anomaly" in res.prediction["triggered_signals"]


def test_surge_detection_high_waiting_queue(surge_adapter):
    """Elevated arrival rate + queue strain triggers Hybrid K-Means + Statistical surge."""
    inp = PredictionInputData(
        features={
            "arrival_rate": 35.0,
            "occupancy_percent": 75.0,
            "patients_waiting": 60,
            "waiting_time_minutes": 110.0,
            "hour_of_day": 20,
        }
    )
    res = surge_adapter.predict_high_demand_period(inp)

    assert res.is_available is True
    assert res.prediction["is_high_demand_expected"] is True
    assert len(res.prediction["triggered_signals"]) >= 1


def test_surge_detection_extreme_occupancy(surge_adapter):
    """High occupancy (>88.0% backend threshold) triggers operational_threshold and ELEVATED_RISK without false surge alarm."""
    inp = PredictionInputData(
        features={
            "arrival_rate": 16.0,
            "occupancy_percent": 92.0,
            "patients_waiting": 20,
            "hour_of_day": 15,
        }
    )
    res = surge_adapter.predict_high_demand_period(inp)

    assert res.is_available is True
    assert res.prediction["alert_state"] == "ELEVATED_RISK"
    assert res.prediction["is_high_demand_expected"] is False
    assert "operational_threshold" in res.prediction["triggered_signals"]
    assert res.prediction["policy_thresholds"]["occupancy_elevated"] == 88.0


def test_surge_detection_end_to_end_via_prediction_service(surge_adapter):
    model_registry.register_model("high_demand_model", surge_adapter)
    req = PredictionRequest(
        intent=Intent.HIGH_DEMAND_PERIOD,
        parameters={"arrival_rate": 48.0, "occupancy_percent": 94.0, "hour_of_day": 19},
    )
    result = prediction_service.get_prediction(req)

    assert result.is_available is True
    assert result.payload["is_high_demand_expected"] is True
    assert result.payload["source_type"] == "backend_prediction"
    assert "dbscan" not in str(result.payload).lower()
