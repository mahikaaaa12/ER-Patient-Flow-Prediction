from datetime import datetime, timezone

from fastapi.testclient import TestClient

from backend.main import app
from backend.tests.conftest import attach_test_auth


def _sample_timestamped_observations(n: int = 168):
    from datetime import timedelta

    base = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    return [
        {
            "timestamp": (base + timedelta(hours=i)).isoformat().replace("+00:00", "Z"),
            "arrival_rate": float(15 + (i % 12)),
        }
        for i in range(n)
    ]


def test_real_overview_rejects_schema_defaults_for_missing_operational_inputs():
    with TestClient(app) as raw_client:
        client = attach_test_auth(raw_client)
        for payload in ({}, {"arrival_rate": 24, "occupancy_percent": 75}):
            response = client.post("/api/dashboard/overview", json=payload)
            assert response.status_code == 422
            body = response.json()
            assert body["error_code"] == "MISSING_OPERATIONAL_INPUTS"
            assert body["http_status"] == 422
            assert body["errors"]


def test_supervised_and_unsupervised_predictions_include_metadata_without_fabricating_observation_ts():
    with TestClient(app) as raw_client:
        client = attach_test_auth(raw_client)
        wt_resp = client.post("/api/predict/waiting-time", json={"arrival_rate": 24, "occupancy_percent": 75})
        assert wt_resp.status_code == 200
        wt = wt_resp.json()
        assert wt["mode"] == "REAL"
        assert wt["model_name"]
        assert wt["generated_at"]
        assert wt["observation_timestamp"] is None

        cr_resp = client.post(
            "/api/predict/crowding-risk",
            json={
                "arrival_rate": 24,
                "occupancy_percent": 75,
                "observation_timestamp": "2026-12-10T04:00:00+05:30",
                "forecast_mode": "demo",
            },
        )
        assert cr_resp.status_code == 200
        cr = cr_resp.json()
        assert cr["mode"] == "DEMO"
        assert cr["observation_timestamp"] == "2026-12-10T04:00:00+05:30"
        assert cr["generated_at"]

        sg_resp = client.post("/api/surge/detect", json={"arrival_rate": 24, "occupancy_percent": 75})
        assert sg_resp.status_code == 200
        sg = sg_resp.json()
        assert sg["mode"] == "REAL"
        assert sg["generated_at"]
        assert sg["observation_timestamp"] is None


def test_forecast_and_overview_preserve_observation_and_compute_target_timestamp_and_thresholds():
    obs = _sample_timestamped_observations(168)
    expected_obs_end = "2026-12-07T23:00:00+00:00"

    with TestClient(app) as raw_client:
        client = attach_test_auth(raw_client)
        fc_resp = client.post(
            "/api/predict/deep-learning?horizon=24h&mode=real",
            json={
                "arrival_rate": 24,
                "occupancy_percent": 75,
                "arrival_observations": obs,
            },
        )
        assert fc_resp.status_code == 200
        fc = fc_resp.json()
        assert fc["mode"] == "REAL"
        assert fc["generated_at"]
        assert fc["observation_timestamp"] == expected_obs_end
        assert fc["forecast_target_timestamp"] == "2026-12-08T23:00:00+00:00"
        assert fc["freshness_thresholds"]["recent_max_seconds"] >= 1
        assert fc["freshness_thresholds"]["stale_after_seconds"] >= fc["freshness_thresholds"]["older_max_seconds"]

        ov_resp = client.post(
            "/api/dashboard/overview",
            json={
                "hour_of_day": 12,
                "day_of_week": 1,
                "month": 12,
                "arrival_rate": 24,
                "available_beds": 8,
                "available_doctors": 5,
                "available_nurses": 9,
                "patients_waiting": 14,
                "severity_level": 3,
                "occupancy_percent": 75,
                "arrival_observations": obs,
            },
        )
        assert ov_resp.status_code == 200
        ov = ov_resp.json()
        assert ov["mode"] == "REAL"
        assert ov["generated_at"]
        assert ov["observation_timestamp"] == expected_obs_end
        assert ov["forecast_target_timestamp"] == "2026-12-08T23:00:00+00:00"
        assert ov["freshness_thresholds"]["stale_after_seconds"] >= 1
        assert ov["data_quality"]["status"] == "complete"

        # 2. Zero operational counts are valid (NOT missing), and omitted optional fields stay complete
        zero_resp = client.post(
            "/api/dashboard/overview",
            json={
                "arrival_rate": 0,
                "occupancy_percent": 0,
                "patients_waiting": 0,
                "available_beds": 0,
                "available_doctors": 0,
                "available_nurses": 0,
                "hour_of_day": 0,
                "day_of_week": 0,
                "month": 1,
                "severity_level": 1,
            },
        )
        assert zero_resp.status_code == 200
        zero_ov = zero_resp.json()
        assert zero_ov["waiting_time"]["data_quality"]["status"] == "complete"
        assert zero_ov["crowding_risk"]["data_quality"]["status"] == "complete"
        assert zero_ov["flow_pattern"]["data_quality"]["status"] == "complete"
        assert zero_ov["surge_detection"]["data_quality"]["status"] == "complete"
        # Missing 168h history triggers insufficient_history ONLY on forecast & partial on overview
        assert zero_ov["forecast"]["data_quality"]["status"] == "insufficient_history"
        assert zero_ov["forecast"]["is_available"] is False
        assert zero_ov["forecast"]["error_code"] == "MISSING_HISTORY"
        assert zero_ov["engine_status"]["forecast"] == "unavailable"
        assert zero_ov["data_quality"]["status"] == "partial"

        # The standalone forecast endpoint also returns a structured unavailable result,
        # rather than inventing a forecast when no REAL observations exist.
        missing_history = client.post(
            "/api/predict/deep-learning?horizon=24h&mode=real",
            json={"arrival_rate": 24, "occupancy_percent": 75},
        )
        assert missing_history.status_code == 200
        missing_payload = missing_history.json()
        assert missing_payload["is_available"] is False
        assert missing_payload["error_code"] == "MISSING_HISTORY"
        assert missing_payload["forecast_source"] == "UNAVAILABLE"
        assert missing_payload["horizons"] == {}

        # 3. Short real-mode history reports exact insufficient_history counts without fabricating
        short_resp = client.post(
            "/api/predict/deep-learning?horizon=24h&mode=real",
            json={"recent_arrival_history": [20.0] * 48, "arrival_rate": 20.0},
        )
        assert short_resp.status_code == 200
        short_fc = short_resp.json()
        assert short_fc["is_available"] is False
        assert short_fc["data_quality"]["status"] == "insufficient_history"
        assert short_fc["data_quality"]["history_status"]["provided_hours"] == 48
        assert short_fc["data_quality"]["history_status"]["required_hours"] == 168

        # 4. Explicit null core field rejected rather than coerced
        null_resp = client.post(
            "/api/dashboard/overview",
            json={"arrival_rate": 20.0, "occupancy_percent": None},
        )
        assert null_resp.status_code == 422
