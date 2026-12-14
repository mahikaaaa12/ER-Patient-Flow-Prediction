from typing import List, Dict, Optional, Any
from pydantic import BaseModel, Field
from .data_quality import DataQualityReport


class PredictionInterval(BaseModel):
    is_available: bool = True
    lower: Optional[float] = Field(default=None, description="Domain-valid (>= 0) lower prediction bound")
    upper: Optional[float] = Field(default=None, description="Upper prediction bound")
    raw_lower: Optional[float] = Field(default=None, description="Pre-truncation lower bound prior to zero floor")
    domain_bounded: bool = Field(default=False, description="True only when raw_lower < 0.0 required count domain floor")
    nominal_coverage: float = Field(default=0.90, description="Target nominal coverage (0.80, 0.90, or 0.95)")
    empirical_coverage: Optional[float] = Field(default=None, description="Out-of-sample holdout empirical coverage")
    high_arrival_empirical_coverage: Optional[float] = Field(default=None, description="Empirical coverage on >= P90 arrivals")
    interval_width: Optional[float] = Field(default=None, description="Width (upper - lower)")
    calibration_sample_count: Optional[int] = Field(default=None, description="Out-of-sample calibration observations used")
    calibration_method: str = Field(default="normalized_split_conformal")
    quality_status: str = Field(default="calibrated", description="calibrated | wide_interval | undercovered_warning | unavailable")
    quality_warning: Optional[str] = None
    unavailable_reason: Optional[str] = None


class HorizonPredictionWithInterval(BaseModel):
    predicted_arrivals: float
    prediction_interval: PredictionInterval
    forecast_horizon_hours: int
    model_version: str


class ForecastHorizon(BaseModel):
    id: str
    label: str
    value: float
    unit: str = "patients"
    prediction_interval: Optional[PredictionInterval] = None


class TimeSeriesPoint(BaseModel):
    t: str
    value: float
    kind: str = "forecast"  # observed | forecast
    lower: Optional[float] = None
    upper: Optional[float] = None


class ArrivalForecastResponse(BaseModel):
    is_available: bool = Field(default=True, description="Whether valid historical input allowed arrival forecast generation")
    status: str = Field(default="available", description="available | unavailable | demo")
    error: Optional[str] = Field(default=None, description="Explicit reason when forecast is unavailable")
    error_code: Optional[str] = Field(default=None, description="Machine-readable unavailability/validation error code")

    horizon: str = Field(default="24h", description="Selected forecast horizon (24h, 7d, 30d)")
    forecast_horizon_hours: Optional[int] = Field(default=24, description="Primary numeric horizon span in hours")
    predicted_arrivals: Optional[float] = Field(default=None, description="Central arrival forecast matching prediction_interval")
    prediction_interval: Optional[PredictionInterval] = Field(default=None, description="Calibrated uncertainty interval for primary horizon")
    horizon_intervals: Dict[str, PredictionInterval] = Field(default_factory=dict, description="Calibrated intervals indexed by 1h/3h/6h/24h")
    horizon_predictions: List[HorizonPredictionWithInterval] = Field(default_factory=list, description="Structured per-horizon forecast + calibrated interval entries")
    uncertainty_method: Optional[str] = Field(default="normalized_split_conformal")
    uncertainty_disclaimer: Optional[str] = Field(
        default=None,
        description="Explicit distinction between empirical out-of-sample prediction intervals and model confidence",
    )

    horizons: Dict[str, Any] = Field(default_factory=dict, description="Cumulative or aggregated arrival metrics for the horizon")
    forecast_cards: List[ForecastHorizon] = Field(default_factory=list, description="Pre-formatted forecast metric cards")
    predicted_peak_time: Optional[str] = Field(default=None, description="Predicted peak arrival time or day")
    predicted_peak_rate: Optional[float] = Field(default=None, description="Highest forecasted arrivals per hour or day")
    trend: str = Field(default="Unavailable", description="Increasing, Stable, Decreasing, or Unavailable")
    series: List[TimeSeriesPoint] = Field(default_factory=list, description="Timeline projection for requested horizon")

    model_name: str = Field(default="Statistical Direct Ridge Forecaster")
    model_version: str = Field(default="2.0.0")
    mode: str = Field(default="REAL", description="Operating mode ('REAL' or 'DEMO')")
    forecast_source: str = Field(
        default="EXPLICIT_HOSPITAL_HISTORY",
        description="Origin of forecast history input (EXPLICIT_TIMESTAMPED_OBSERVATIONS, EXPLICIT_HOURLY_SEQUENCE, PERSISTED_HOSPITAL_HISTORY, DEMO_CONFIGURED_HISTORY, UNAVAILABLE)",
    )
    history_window: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Metadata describing the historical arrival window used (start, end, length, required_length)",
    )
    generated_at: Optional[str] = Field(
        default=None,
        description="UTC ISO-8601 timestamp when the forecast was generated",
    )
    observation_timestamp: Optional[str] = Field(
        default=None,
        description="ISO-8601 timestamp of the latest historical observation powering this forecast",
    )
    forecast_target_timestamp: Optional[str] = Field(
        default=None,
        description="ISO-8601 target end timestamp for forecast_horizon_hours when observation_timestamp is available",
    )
    freshness_thresholds: Optional[Dict[str, int]] = Field(
        default=None,
        description="Backend-configured staleness thresholds in seconds (recent_max_seconds, older_max_seconds, stale_after_seconds)",
    )
    fallback_used: bool = Field(
        default=False,
        description="True only when explicitly configured demo/fallback history was used instead of real hospital observations",
    )
    data_source: Optional[str] = Field(default=None)
    validation_status: Optional[str] = Field(default=None, description="Manifest validation status for the model")
    validation_metrics: Optional[Dict[str, Any]] = Field(default=None)
    data_quality: Optional[DataQualityReport] = Field(default=None, description="History sufficiency and calibration completeness report")
