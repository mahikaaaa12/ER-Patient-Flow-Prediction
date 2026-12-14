from fastapi.testclient import TestClient
from tests.conftest import attach_chatbot_auth
from backend.main import app as backend_app
from main import app as chatbot_app


def test_authoritative_backend_health_and_prediction_routes():
    with TestClient(backend_app) as client:
        attach_chatbot_auth(client)
        res = client.get("/api/health")
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "healthy"
        assert data["ml_model_available"] is True
        assert data["artifacts_loaded"] is True
        assert data["models"]["supervised"]["waiting_time_model"] is True
        assert data["models"]["supervised"]["crowding_model"] is True
        assert data["models"]["unsupervised"]["flow_pattern_model"] is True
        assert data["models"]["unsupervised"]["high_demand_model"] is True
        assert data["models"]["deep_learning"]["patient_volume_model"] is True

        ov_get = client.get("/api/dashboard/overview")
        assert ov_get.status_code == 422
        assert ov_get.json()["error_code"] == "MISSING_OPERATIONAL_INPUTS"

        ov_post = client.post(
            "/api/dashboard/overview",
            json={
                "hour_of_day": 18,
                "day_of_week": 4,
                "month": 7,
                "arrival_rate": 28,
                "available_beds": 8,
                "available_doctors": 5,
                "available_nurses": 9,
                "patients_waiting": 30,
                "severity_level": 3,
                "occupancy_percent": 85,
            },
        )
        assert ov_post.status_code == 200

        assert client.post("/api/predict/deep-learning", json={}).status_code == 200
        assert client.post("/api/predict/waiting-time", json={}).status_code == 200
        assert client.post("/api/predict/crowding-risk", json={}).status_code == 200
        assert client.post("/api/patterns/flow", json={}).status_code == 200
        assert client.post("/api/surge/detect", json={}).status_code == 200


def test_chatbot_service_excludes_duplicate_ml_routes_and_proxies_health():
    with TestClient(chatbot_app) as client:
        attach_chatbot_auth(client)
        health = client.get("/api/health")
        assert health.status_code == 200
        hdata = health.json()
        assert hdata["service_role"] == "chatbot_and_rag"
        assert hdata["backend_available"] is True
        assert "backend_models" in hdata

        # Duplicate ML prediction endpoints must NOT exist on the chatbot microservice
        assert client.post("/api/predict/waiting-time", json={}).status_code == 404
        assert client.post("/api/predict/crowding-risk", json={}).status_code == 404
        assert client.post("/api/patterns/flow", json={}).status_code == 404
        assert client.post("/api/surge/detect", json={}).status_code == 404
        assert client.post("/api/dashboard/overview", json={}).status_code == 404
