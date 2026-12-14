from typing import Dict, List, Any, Optional
from pydantic import BaseModel, Field
from .data_quality import DataQualityReport


class ClusterCoordinate(BaseModel):
    x: float
    y: float
    cluster_id: int


class FlowPatternResponse(BaseModel):
    pattern_name: str = Field(description="Identified pattern (e.g. High Demand, Medium Demand, Low Demand)")
    cluster_id: int = Field(description="Assigned KMeans cluster integer")
    description: str = Field(description="Clinical description of the pattern")
    current_point: Dict[str, float] = Field(description="Current 2D PCA point {x, y}")
    model_name: str = Field(default="K-Means Clustering")
    model_version: str = Field(default="1.0.0")
    mode: str = Field(default="REAL", description="Operating mode ('REAL' or 'DEMO')")
    generated_at: Optional[str] = Field(default=None, description="UTC ISO-8601 timestamp when pattern was generated")
    observation_timestamp: Optional[str] = Field(default=None, description="ISO-8601 snapshot observation timestamp when supplied")
    validation_status: Optional[str] = Field(default=None, description="Manifest validation status for the model")
    centroid_distance: Optional[float] = Field(
        default=None,
        description="Euclidean distance to assigned K-Means centroid in StandardScaler feature space",
    )
    similarity_score: Optional[float] = Field(
        default=None,
        description="Bounded inverse-distance similarity index 1/(1 + centroid_distance) in (0, 1]; NOT a probability",
    )
    distance_margin: Optional[float] = Field(
        default=None,
        description="Distance gap to the second-nearest centroid (d_2 - d_1); 0.0 indicates equidistant boundary ambiguity",
    )
    nearest_centroid_distances: Optional[Dict[str, float]] = Field(
        default=None,
        description="Euclidean distances to every cluster centroid in StandardScaler feature space",
    )
    is_calibrated_probability: bool = Field(
        default=False,
        description="Explicitly indicates K-Means outputs geometric distances rather than calibrated class probabilities",
    )
    metric_explanation: str = Field(
        default="Geometric distance and inverse-distance similarity 1/(1+d) in standardized 6-feature K-Means space (not a calibrated probability).",
        description="Clear explanation of cluster assignment and similarity scoring",
    )
    confidence: Optional[float] = Field(
        default=None,
        description="Deprecated uncalibrated percentage field; always None for K-Means geometric assignments",
    )
    data_quality: Optional[DataQualityReport] = Field(
        default=None,
        description="Input data quality, estimated field notices, and signal completeness metadata",
    )


class SurgeDetectionResponse(BaseModel):
    is_surge: bool = Field(description="True when acute surge criteria are met (SURGE_DETECTED)")
    alert_state: str = Field(
        default="NORMAL",
        description="4-state surge lifecycle state: NORMAL, ELEVATED_RISK, SURGE_DETECTED, or RECOVERY",
    )
    status: str = Field(description="Human-readable status banner")
    severity: str = Field(description="Low, Moderate, High")
    current_arrival_rate: float
    normal_arrival_rate: str
    deviation_percent: str
    arrival_z_score: Optional[float] = Field(
        default=None,
        description="Diurnal arrival Z-score relative to Train-calibrated (hour_of_day, day_type) baseline",
    )
    detected_at: str
    description: str
    model_name: str = Field(default="Hybrid K-Means and Statistical Surge Detector")
    model_version: str = Field(default="1.0.0")
    mode: str = Field(default="REAL", description="Operating mode ('REAL' or 'DEMO')")
    generated_at: Optional[str] = Field(default=None, description="UTC ISO-8601 timestamp when surge check was generated")
    observation_timestamp: Optional[str] = Field(default=None, description="ISO-8601 snapshot observation timestamp when supplied")
    validation_status: Optional[str] = Field(default=None, description="Manifest validation status for the model")
    detection_methodology: str = Field(
        default="4-State Hybrid K-Means Tail Distance (P99.5) + Diurnal Arrival Z-Score + Occupancy Risk Stratification",
        description="Summary of the hybrid detection logic executed at inference time",
    )
    triggered_signals: List[str] = Field(
        default_factory=list,
        description="Subset of [cluster_anomaly, statistical_anomaly, operational_threshold] that fired",
    )
    signals: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Detailed breakdown of cluster-based, statistical, and operational threshold signals",
    )
    policy_thresholds: Optional[Dict[str, float]] = Field(
        default=None,
        description="Canonical threshold values active on the authoritative backend detector",
    )
    data_quality: Optional[DataQualityReport] = Field(
        default=None,
        description="Signal availability and data completeness assessment for surge detection",
    )


class UnsupervisedPredictionResponse(BaseModel):
    flow_pattern: FlowPatternResponse
    surge_detection: SurgeDetectionResponse
