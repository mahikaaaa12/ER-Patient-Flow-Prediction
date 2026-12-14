import types
import numpy as np
import pandas as pd
import pytest

from backend.schemas.hospital_state import HospitalState
from backend.schemas.overview import AssistantQueryRequest
from backend.services.artifact_loader import artifact_loader
from backend.services.overview_service import overview_service
from backend.services.recommendation_engine import EDRecommendationEngine
from backend.services.unsupervised_service import unsupervised_service
from backend.utils.feature_engineering import engineer_unsupervised_features


class _IdentityScaler:
    def transform(self, df):
        return np.asarray(df, dtype=np.float64)


class _DummyPCA:
    def transform(self, X):
        return np.zeros((len(X), 2), dtype=np.float64)


class _DummyKMeans:
    def __init__(self, centers):
        self.cluster_centers_ = np.asarray(centers, dtype=np.float64)


def _base_state(**overrides) -> HospitalState:
    payload = dict(
        occupancy_percent=70.0,
        patients_waiting=20.0,
        available_beds=10.0,
        arrival_rate=20.0,
        available_doctors=5.0,
        available_nurses=8.0,
        severity_level=3.0,
        waiting_time_minutes=40.0,
        hour_of_day=14,
        day_of_week=2,
        month=6,
    )
    payload.update(overrides)
    return HospitalState(**payload)


def test_identical_cluster_centroid_zero_distance(monkeypatch):
    """Exact centroid input yields centroid_distance=0.0, similarity_score=1.0 (no 96% cap), and confidence=None."""
    state = _base_state()
    feat = engineer_unsupervised_features(state.model_dump()).to_numpy(dtype=np.float64)[0]
    far_c0 = feat + 5.0
    far_c2 = feat + 10.0
    kmeans = _DummyKMeans([far_c0, feat, far_c2])

    monkeypatch.setattr(artifact_loader, "unsupervised_scaler", _IdentityScaler())
    monkeypatch.setattr(artifact_loader, "kmeans_model", kmeans)
    monkeypatch.setattr(artifact_loader, "pca_model", _DummyPCA())

    res = unsupervised_service.predict_flow_pattern(state)
    assert res.cluster_id == 1
    assert res.centroid_distance == 0.0
    assert res.similarity_score == 1.0
    assert res.distance_margin > 0.0
    assert res.confidence is None
    assert res.is_calibrated_probability is False


def test_equidistant_centroids_zero_margin(monkeypatch):
    """Equidistant centroids report distance_margin=0.0 without fake confidence inflation."""
    state = _base_state()
    feat = engineer_unsupervised_features(state.model_dump()).to_numpy(dtype=np.float64)[0]
    offset0 = np.zeros_like(feat)
    offset0[0] = 2.0
    offset1 = np.zeros_like(feat)
    offset1[1] = 2.0
    offset2 = np.zeros_like(feat)
    offset2[2] = 2.0
    kmeans = _DummyKMeans([feat + offset0, feat + offset1, feat + offset2])

    monkeypatch.setattr(artifact_loader, "unsupervised_scaler", _IdentityScaler())
    monkeypatch.setattr(artifact_loader, "kmeans_model", kmeans)
    monkeypatch.setattr(artifact_loader, "pca_model", _DummyPCA())

    res = unsupervised_service.predict_flow_pattern(state)
    assert res.centroid_distance == 2.0
    assert res.distance_margin == 0.0
    assert res.similarity_score == round(1.0 / 3.0, 4)
    assert res.confidence is None


def test_very_distant_observation_has_no_artificial_floor(monkeypatch):
    """Distant outliers yield similarity near 0 rather than clipping at an artificial 65% floor."""
    state = _base_state()
    feat = engineer_unsupervised_features(state.model_dump()).to_numpy(dtype=np.float64)[0]
    c0 = feat + 20.0
    c1 = feat + 30.0
    c2 = feat + 40.0
    kmeans = _DummyKMeans([c0, c1, c2])

    monkeypatch.setattr(artifact_loader, "unsupervised_scaler", _IdentityScaler())
    monkeypatch.setattr(artifact_loader, "kmeans_model", kmeans)
    monkeypatch.setattr(artifact_loader, "pca_model", _DummyPCA())

    res = unsupervised_service.predict_flow_pattern(state)
    assert res.centroid_distance > 40.0
    assert 0.0 < res.similarity_score < 0.05
    assert res.confidence is None


def test_single_cluster_zero_distance_safe_margin(monkeypatch):
    """Single-cluster zero-distance case handles sorted_dists length == 1 cleanly without IndexError."""
    state = _base_state()
    feat = engineer_unsupervised_features(state.model_dump()).to_numpy(dtype=np.float64)[0]
    kmeans = _DummyKMeans([feat])

    monkeypatch.setattr(artifact_loader, "unsupervised_scaler", _IdentityScaler())
    monkeypatch.setattr(artifact_loader, "kmeans_model", kmeans)
    monkeypatch.setattr(artifact_loader, "pca_model", _DummyPCA())

    res = unsupervised_service.predict_flow_pattern(state)
    assert res.cluster_id == 0
    assert res.centroid_distance == 0.0
    assert res.distance_margin == 0.0
    assert res.similarity_score == 1.0


def test_non_finite_features_raise_explicit_error(monkeypatch):
    """Non-finite feature inputs or centroid values raise ValueError rather than failing silently."""
    state = _base_state()
    bad_df = pd.DataFrame(
        [[np.nan, 40.0, 3.0, 70.0, 2.0, 1.5]],
        columns=[
            "arrival_rate",
            "waiting_time_minutes",
            "severity_level",
            "occupancy_percent",
            "patients_per_bed",
            "patients_per_staff",
        ],
    )
    monkeypatch.setattr(artifact_loader, "unsupervised_scaler", _IdentityScaler())
    monkeypatch.setattr(artifact_loader, "kmeans_model", _DummyKMeans([[0.0] * 6]))
    monkeypatch.setattr(artifact_loader, "pca_model", _DummyPCA())
    monkeypatch.setattr(unsupervised_service, "_prepare_features", lambda _s: bad_df)

    with pytest.raises(ValueError, match="Non-finite"):
        unsupervised_service.predict_flow_pattern(state)


def test_missing_cluster_artifacts_raise_runtime_error(monkeypatch):
    """Missing K-Means artifacts raise RuntimeError explicitly instead of returning fallback confidence."""
    state = _base_state()
    monkeypatch.setattr(artifact_loader, "kmeans_model", None)

    with pytest.raises(RuntimeError, match="not loaded"):
        unsupervised_service.predict_flow_pattern(state)


def test_recommendation_engine_and_assistant_never_treat_kmeans_as_probability():
    """Recommendation engine keeps K-Means confidence=None and assistant text avoids '% confidence'."""
    if not artifact_loader.is_loaded:
        artifact_loader.load_all()

    state = _base_state()
    overview = overview_service.get_overview(state)
    assert overview.flow_pattern.confidence is None
    assert overview.flow_pattern.is_calibrated_probability is False
    assert overview.flow_pattern.centroid_distance is not None
    assert 0.0 < overview.flow_pattern.similarity_score <= 1.0

    engine = EDRecommendationEngine()
    assert engine.extract_native_confidence("flow_pattern", overview) is None

    assistant_resp = overview_service.answer_assistant_query(
        AssistantQueryRequest(
            question="What flow pattern are we seeing?",
            hospital_state=state.model_dump(),
        )
    )
    assert "% confidence" not in assistant_resp.text.lower()
    assert "centroid distance" in assistant_resp.text.lower()
