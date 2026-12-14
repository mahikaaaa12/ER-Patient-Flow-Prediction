import pytest
from backend.services.artifact_loader import artifact_loader
from backend.services.unsupervised_service import unsupervised_service
from backend.schemas.hospital_state import HospitalState

if not artifact_loader.is_loaded:
    artifact_loader.load_all()


CANONICAL_SURGE_DETECTOR = "Hybrid K-Means and Statistical Surge Detector"


def test_backend_surge_normal_conditions():
    """1. Normal conditions: Arrival rate 16 pts/hr at hour 14, 50% occupancy -> Normal load."""
    state = HospitalState(
        arrival_rate=16.0,
        occupancy_percent=50.0,
        patients_waiting=10,
        available_beds=15,
        available_doctors=6,
        available_nurses=10,
        severity_level=2.5,
        hour_of_day=14,
    )
    res = unsupervised_service.detect_surge(state)

    assert res.is_surge is False
    assert res.status == "NORMAL OPERATIONAL LOAD"
    assert res.severity == "Low"
    assert res.model_name == CANONICAL_SURGE_DETECTOR
    assert res.triggered_signals == []
    assert res.signals["cluster_anomaly"]["triggered"] is False
    assert res.signals["statistical_anomaly"]["triggered"] is False
    assert res.signals["operational_threshold"]["triggered"] is False


def test_backend_surge_high_arrival_rate():
    """2. High arrival rate: 38 pts/hr at hour 14 (exceeds max baseline of 22*1.3 = 28.6) -> Surge Detected."""
    state = HospitalState(
        arrival_rate=38.0,
        occupancy_percent=60.0,
        patients_waiting=15,
        available_beds=10,
        available_doctors=5,
        available_nurses=8,
        severity_level=3.0,
        hour_of_day=14,
    )
    res = unsupervised_service.detect_surge(state)

    assert res.is_surge is True
    assert res.status == "ANOMALOUS SURGE DETECTED"
    assert res.model_name == CANONICAL_SURGE_DETECTOR
    assert "statistical_anomaly" in res.triggered_signals


def test_backend_surge_high_waiting_queue():
    """3. High waiting queue: Large queue size (45 waiting) & wait time -> Surge Detected via strain."""
    state = HospitalState(
        arrival_rate=30.0,
        occupancy_percent=80.0,
        patients_waiting=45,
        available_beds=4,
        available_doctors=3,
        available_nurses=5,
        severity_level=4.0,
        hour_of_day=18,
    )
    res = unsupervised_service.detect_surge(state)

    assert res.is_surge is True
    assert res.status == "ANOMALOUS SURGE DETECTED"


def test_backend_surge_high_occupancy():
    """4. High occupancy: Occupancy 92% > 88% -> Surge Detected."""
    state = HospitalState(
        arrival_rate=18.0,
        occupancy_percent=92.0,
        patients_waiting=20,
        available_beds=2,
        available_doctors=4,
        available_nurses=6,
        severity_level=3.0,
        hour_of_day=15,
    )
    res = unsupervised_service.detect_surge(state)

    assert res.is_surge is True
    assert res.status == "ANOMALOUS SURGE DETECTED"


def test_backend_surge_controlled_surge_scenario():
    """5. Controlled surge scenario: 45 pts/hr arrival + 94% occupancy -> High Severity Surge."""
    state = HospitalState(
        arrival_rate=45.0,
        occupancy_percent=94.0,
        patients_waiting=50,
        available_beds=2,
        available_doctors=3,
        available_nurses=5,
        severity_level=4.5,
        hour_of_day=19,
    )
    res = unsupervised_service.detect_surge(state)

    assert res.is_surge is True
    assert res.severity == "High"
    assert res.status == "ANOMALOUS SURGE DETECTED"


def test_backend_surge_invalid_inputs():
    """6. Invalid inputs: Out-of-bounds or zero values handle gracefully without throwing uncaught exceptions."""
    state = HospitalState(
        arrival_rate=10.0,
        occupancy_percent=25.0,
        patients_waiting=2,
        available_beds=18,
        available_doctors=8,
        available_nurses=12,
        severity_level=1.5,
        hour_of_day=3,
    )
    res = unsupervised_service.detect_surge(state)

    assert res.is_surge is False
    assert res.status == "NORMAL OPERATIONAL LOAD"
    assert res.model_name == CANONICAL_SURGE_DETECTOR


def test_surge_distinguishes_cluster_statistical_and_operational_signals():
    """Verify distinct signal attribution for occupancy threshold, cluster deviation, and no unsupported DBSCAN labels."""
    # Case A: Operational occupancy threshold violation alone (arrival rate normal = 18, occ = 92 > 88)
    # Must raise ELEVATED_RISK advisory without triggering an acute SURGE_DETECTED false positive
    occ_state = HospitalState(
        arrival_rate=18.0,
        occupancy_percent=92.0,
        patients_waiting=15,
        available_beds=10,
        available_doctors=6,
        available_nurses=10,
        severity_level=3.0,
        hour_of_day=15,
    )
    res_occ = unsupervised_service.detect_surge(occ_state)
    assert res_occ.is_surge is False
    assert res_occ.alert_state == "ELEVATED_RISK"
    assert res_occ.status == "ELEVATED OPERATIONAL RISK"
    assert "operational_threshold" in res_occ.triggered_signals
    assert "statistical_anomaly" not in res_occ.triggered_signals
    assert res_occ.signals["operational_threshold"]["triggered"] is True
    assert "dbscan" not in str(res_occ.model_dump()).lower()

    # Case B: Cluster tail anomaly (>= 3.67 P99.5) without arrival Z-score spike (>= 2.5) or occupancy threshold (> 88)
    cluster_state = HospitalState(
        arrival_rate=20.0,
        occupancy_percent=75.0,
        patients_waiting=65,
        available_beds=2,
        available_doctors=1,
        available_nurses=2,
        severity_level=4.9,
        hour_of_day=14,
    )
    res_cluster = unsupervised_service.detect_surge(cluster_state)
    assert res_cluster.is_surge is True
    assert res_cluster.alert_state == "SURGE_DETECTED"
    assert "cluster_anomaly" in res_cluster.triggered_signals
    assert "statistical_anomaly" not in res_cluster.triggered_signals
    assert "operational_threshold" not in res_cluster.triggered_signals
    assert res_cluster.signals["cluster_anomaly"]["value"] >= 3.67


def test_surge_recommendation_attribution_and_no_dbscan_claims(tmp_path):
    """Verify orchestrator, recommendation engine, and action queue attribute exact surge signals with zero DBSCAN claims."""
    from backend.services.orchestrator_service import orchestrator_service
    from backend.services.action_queue_service import EDActionQueueService

    state = HospitalState(
        arrival_rate=42.0,
        occupancy_percent=91.0,
        patients_waiting=35,
        available_beds=3,
        available_doctors=4,
        available_nurses=6,
        severity_level=4.0,
        hour_of_day=18,
    )
    orch = orchestrator_service.analyze_operations(state)
    assert CANONICAL_SURGE_DETECTOR in orch.data_sources_used

    surge_recs = [r for r in orch.recommended_actions if r.id == "rec-surge-mitigation"]
    assert len(surge_recs) == 1
    rec = surge_recs[0]
    assert rec.source_prediction == CANONICAL_SURGE_DETECTOR
    assert CANONICAL_SURGE_DETECTOR in rec.contributing_models
    assert "statistical_anomaly" in rec.contributing_signals
    assert "operational_threshold" in rec.contributing_signals
    assert "dbscan" not in str(orch.model_dump()).lower()

    queue = EDActionQueueService(data_dir=tmp_path)
    items = queue.sync_with_orchestrator(orch)
    surge_items = [it for it in items if it.id == "rec-surge-mitigation"]
    assert len(surge_items) == 1
    assert surge_items[0].source_prediction == CANONICAL_SURGE_DETECTOR
    assert "statistical_anomaly" in surge_items[0].contributing_signals
    assert "dbscan" not in str(surge_items[0].model_dump()).lower()


def test_surge_four_state_hysteresis_lifecycle_and_recovery_hold():
    """Verify 4-state transition lifecycle: NORMAL -> ELEVATED_RISK -> SURGE_DETECTED -> RECOVERY (2 calm steps) -> NORMAL."""
    fac = "FAC-HYST-TEST"
    base_kw = dict(available_beds=12, available_doctors=6, available_nurses=10, severity_level=2.5, hour_of_day=14, facility_id=fac)
    sequence = [
        HospitalState(arrival_rate=18.0, occupancy_percent=60.0, patients_waiting=10, **base_kw),  # 0: NORMAL
        HospitalState(arrival_rate=18.0, occupancy_percent=91.0, patients_waiting=14, **base_kw),  # 1: ELEVATED_RISK (occ>88)
        HospitalState(arrival_rate=42.0, occupancy_percent=93.0, patients_waiting=30, **base_kw),  # 2: SURGE_DETECTED (z>>2.5)
        HospitalState(arrival_rate=25.0, occupancy_percent=84.0, patients_waiting=14, **base_kw),  # 3: RECOVERY (z~2.04, boundary fluctuation)
        HospitalState(arrival_rate=18.0, occupancy_percent=70.0, patients_waiting=8, **base_kw),   # 4: RECOVERY step 1 of calm
        HospitalState(arrival_rate=17.0, occupancy_percent=65.0, patients_waiting=8, **base_kw),   # 5: NORMAL after 2 calm steps
    ]
    res = unsupervised_service.detect_surge_sequence(sequence, facility_id=fac, reset=True)
    assert [r.alert_state for r in res] == [
        "NORMAL",
        "ELEVATED_RISK",
        "SURGE_DETECTED",
        "RECOVERY",
        "RECOVERY",
        "NORMAL",
    ]
    assert [r.is_surge for r in res] == [False, False, True, False, False, False]
    unsupervised_service.reset_surge_state(fac)


def test_surge_monitoring_outcomes_precision_recall_and_delay():
    """Verify operational monitoring tracks alerts, confirmed surges, FP/FN, delay, and precision/recall over time."""
    from backend.services.monitoring_service import monitoring_service

    monitoring_service._reset_all()
    state = HospitalState(arrival_rate=40.0, occupancy_percent=92.0, patients_waiting=25, available_beds=4, available_doctors=4, available_nurses=6, hour_of_day=14)
    unsupervised_service.detect_surge(state)
    monitoring_service.record_surge_outcome(actual_is_surge=True, predicted_is_surge=True, detection_delay_hours=0.0, facility_id="FAC-A")
    monitoring_service.record_surge_outcome(actual_is_surge=False, predicted_is_surge=True, facility_id="FAC-A")
    monitoring_service.record_surge_outcome(actual_is_surge=True, predicted_is_surge=False, facility_id="FAC-A")

    rep = monitoring_service.get_monitoring_report()["high_demand_model"]["surge_operational_metrics"]
    assert rep["total_evaluations"] == 1
    assert rep["surge_alerts_generated"] == 1
    assert rep["confirmed_surge_events"] == 1
    assert rep["false_positives"] == 1
    assert rep["false_negatives"] == 1
    assert rep["precision"] == 0.5
    assert rep["recall"] == 0.5
    assert rep["mean_detection_delay_hours"] == 0.0
    assert len(rep["outcome_history"]) == 3


def test_surge_evaluation_pipeline_metrics_and_policy_consistency():
    """Verify unified policy thresholds and reproducible surge evaluation report."""
    import json
    import pathlib
    from backend.services.unsupervised_service import get_surge_policy_config
    from backend.utils.surge_evaluation import run_surge_evaluation

    root = pathlib.Path(__file__).resolve().parents[2]
    json_path = root / "ml_model" / "unsupervised" / "surge_comparative_evaluation.json"
    report = json.loads(json_path.read_text(encoding="utf-8")) if json_path.exists() else run_surge_evaluation(root)

    cfg = get_surge_policy_config()
    assert cfg["z_surge"] == 2.5
    assert cfg["cluster_dist_surge"] == 3.67
    assert cfg["occupancy_elevated"] == 88.0

    leg = report["legacy_reproduction"]["final_test"]["hybrid_or_combined"]
    assert leg["fp"] == 1080
    assert leg["precision"] < 0.02

    imp = report["improved_final_test_results"]["hybrid_4state_with_hysteresis"]
    assert imp["tp"] == 20
    assert imp["fn"] == 0
    assert imp["recall"] == 1.0
    assert imp["precision"] > 0.50
    assert imp["fp"] < 25
    assert imp["episodes_detected"] == 5
    assert imp["mean_detection_delay_hours"] == 0.0
    assert imp["pr_auc"] > 0.99

    chart = root / report["chart_generated"]
    assert chart.exists() and chart.stat().st_size > 10_000
