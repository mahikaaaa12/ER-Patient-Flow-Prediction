import math
from typing import Any, List, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..config import get_facility_config
from ..utils.validation import validate_finite_number, validate_iso_timestamp

CORE_OPERATIONAL_NON_NULL_FIELDS = {
    "hour_of_day",
    "day_of_week",
    "month",
    "arrival_rate",
    "available_beds",
    "available_doctors",
    "available_nurses",
    "patients_waiting",
    "severity_level",
    "occupancy_percent",
}

VALID_SEASONS = {"Winter", "Spring", "Summer", "Fall"}
VALID_TIME_PERIODS = {"Morning", "Afternoon", "Evening", "Night"}
VALID_FORECAST_MODES = {"real", "demo"}


class ArrivalObservation(BaseModel):
    """Single timestamped hourly patient-arrival observation."""

    timestamp: str = Field(description="ISO-8601 hourly timestamp of the observation")
    arrival_rate: float = Field(ge=0.0, description="Observed patient arrivals during this hour")

    @field_validator("timestamp")
    @classmethod
    def _check_timestamp(cls, v: str) -> str:
        return validate_iso_timestamp(v, "arrival_observations.timestamp")

    @field_validator("arrival_rate", mode="before")
    @classmethod
    def _check_rate(cls, v: Any) -> float:
        if isinstance(v, bool):
            raise ValueError("arrival_rate must be a finite number, not boolean.")
        num = float(v)
        if not math.isfinite(num):
            raise ValueError("arrival_rate must be finite (no NaN or Infinity).")
        return num


class HospitalState(BaseModel):
    """Current snapshot of Emergency Room operational variables."""
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "hour_of_day": 18,
                "day_of_week": 4,
                "month": 7,
                "arrival_rate": 28.0,
                "available_beds": 8.0,
                "available_doctors": 5.0,
                "available_nurses": 9.0,
                "patients_waiting": 24.0,
                "severity_level": 3.0,
                "occupancy_percent": 78.0
            }
        }
    )

    hour_of_day: int = Field(default=18, ge=0, le=23, description="Hour of the day (0-23)")
    day_of_week: int = Field(default=4, ge=0, le=6, description="Day of week (0=Mon, 6=Sun)")
    is_weekend: Optional[int] = Field(default=None, ge=0, le=1, description="1 if weekend else 0")
    month: int = Field(default=7, ge=1, le=12, description="Month of year (1-12)")
    season: Optional[str] = Field(default=None, description="Summer, Fall, Winter, Spring")
    time_period: Optional[str] = Field(default=None, description="Morning, Afternoon, Evening, Night")

    arrival_rate: float = Field(default=28.0, ge=0.0, description="Current patient arrivals per hour")
    available_beds: float = Field(default=8.0, ge=0.0, description="Available staffed ER beds")
    available_doctors: float = Field(default=5.0, ge=0.0, description="Currently active physicians")
    available_nurses: float = Field(default=9.0, ge=0.0, description="Currently active nursing staff")
    patients_waiting: float = Field(default=24.0, ge=0.0, description="Patients waiting in triage/queue")
    severity_level: float = Field(default=3.0, description="Average acuity/severity on configured facility scale (default 1.0-5.0)")
    occupancy_percent: float = Field(default=78.0, ge=0.0, le=100.0, description="ER bed occupancy rate (0-100%)")
    total_beds: Optional[float] = Field(default=None, gt=0.0, description="Optional explicit facility total staffed ER bed capacity")
    waiting_time_minutes: Optional[float] = Field(default=None, ge=0.0, description="Known or current wait time in min")

    recent_arrival_history: Optional[List[float]] = Field(
        default=None,
        description="Optional list of consecutive past hourly arrival rates (>=168 entries) for LSTM sequencing"
    )
    arrival_observations: Optional[List[ArrivalObservation]] = Field(
        default=None,
        description="Optional chronologically ordered timestamped hourly arrival observations (>=168 entries)"
    )
    observation_timestamp: Optional[str] = Field(
        default=None,
        description="Optional ISO-8601 timestamp corresponding to the current HospitalState snapshot"
    )
    forecast_mode: Optional[str] = Field(
        default=None,
        description="Optional forecast mode selector: 'real' (default) or 'demo'"
    )
    facility_id: Optional[str] = Field(
        default=None,
        max_length=64,
        description="Target emergency department facility identifier for RBAC scoping"
    )

    @model_validator(mode="before")
    @classmethod
    def _reject_explicit_null_core_fields(cls, data: Any) -> Any:
        """Distinguish omitted optional defaults from explicit null values on operational fields."""
        if not isinstance(data, dict):
            return data
        for key in CORE_OPERATIONAL_NON_NULL_FIELDS:
            if key in data and data[key] is None:
                raise ValueError(f"Field '{key}' cannot be explicitly null; omit the field to use defaults or supply a valid value.")
        return data

    @field_validator(
        "hour_of_day",
        "day_of_week",
        "is_weekend",
        "month",
        "arrival_rate",
        "available_beds",
        "available_doctors",
        "available_nurses",
        "patients_waiting",
        "severity_level",
        "occupancy_percent",
        "total_beds",
        "waiting_time_minutes",
        mode="before",
    )
    @classmethod
    def _reject_bool_or_nonfinite(cls, v: Any, info) -> Any:
        if v is None:
            return None
        if isinstance(v, bool):
            raise ValueError(f"Field '{info.field_name}' must be a numeric value, not a boolean.")
        num = validate_finite_number(v, info.field_name)
        if info.field_name in {"hour_of_day", "day_of_week", "is_weekend", "month"} and isinstance(v, float):
            if not v.is_integer():
                raise ValueError(f"Field '{info.field_name}' must be an integer.")
        return v if not isinstance(num, float) or info.field_name not in {"hour_of_day", "day_of_week", "is_weekend", "month"} else int(num)

    @field_validator("season")
    @classmethod
    def _check_season(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        norm = v.strip().capitalize()
        if norm not in VALID_SEASONS:
            raise ValueError(f"season must be one of {sorted(VALID_SEASONS)}, got '{v}'.")
        return norm

    @field_validator("time_period")
    @classmethod
    def _check_time_period(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        norm = v.strip().capitalize()
        if norm not in VALID_TIME_PERIODS:
            raise ValueError(f"time_period must be one of {sorted(VALID_TIME_PERIODS)}, got '{v}'.")
        return norm

    @field_validator("forecast_mode")
    @classmethod
    def _check_forecast_mode(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        norm = v.strip().lower()
        if norm not in VALID_FORECAST_MODES:
            raise ValueError(f"forecast_mode must be 'real' or 'demo', got '{v}'.")
        return norm

    @field_validator("observation_timestamp")
    @classmethod
    def _check_obs_ts(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        return validate_iso_timestamp(v, "observation_timestamp")

    @model_validator(mode="after")
    def _validate_cross_field_consistency(self) -> "HospitalState":
        cfg = get_facility_config()

        if not (cfg.severity_min <= self.severity_level <= cfg.severity_max):
            raise ValueError(
                f"severity_level ({self.severity_level}) must lie within configured severity scale "
                f"[{cfg.severity_min}, {cfg.severity_max}]."
            )

        effective_total_beds = self.total_beds if self.total_beds is not None else cfg.total_beds
        if effective_total_beds is not None:
            if self.available_beds > effective_total_beds:
                raise ValueError(
                    f"available_beds ({self.available_beds}) cannot exceed configured total ER capacity ({effective_total_beds})."
                )
            implied_occupancy = ((effective_total_beds - self.available_beds) / effective_total_beds) * 100.0
            if abs(implied_occupancy - self.occupancy_percent) > cfg.occupancy_consistency_tolerance_pct:
                raise ValueError(
                    f"occupancy_percent ({self.occupancy_percent}%) is inconsistent with bed capacity "
                    f"(available_beds={self.available_beds}, total_beds={effective_total_beds} implies {implied_occupancy:.1f}% occupancy)."
                )
        elif self.occupancy_percent == 100.0 and self.available_beds > 0.0:
            raise ValueError(
                f"occupancy_percent of 100% is inconsistent with available_beds={self.available_beds} (> 0)."
            )

        return self
