"""Pydantic schemas for hospital arrival observation ingestion, retrieval, coverage, and validation."""

from __future__ import annotations

from typing import List, Optional
from pydantic import BaseModel, Field

from .hospital_state import ArrivalObservation


class ArrivalHistoryIngestRequest(BaseModel):
    """Authorized request payload for recording or correcting hourly patient arrival counts."""

    observations: List[ArrivalObservation] = Field(
        ...,
        min_length=1,
        max_length=2160,
        description="Hourly timestamped patient arrival observations (up to 90 days per batch).",
    )
    facility_id: Optional[str] = Field(
        default=None,
        max_length=64,
        description="Target facility identifier (defaults to user's primary or default facility).",
    )
    allow_update: bool = Field(
        default=True,
        description="When true, updates existing records for matching (facility_id, observation_hour); when false, rejects duplicates with 409.",
    )
    source: str = Field(
        default="API_INGESTION",
        max_length=64,
        description="Provenance label for ingested observations.",
    )


class ArrivalHistoryCoverageSummary(BaseModel):
    """Coverage and sufficiency report for persisted hourly arrival observations."""

    facility_id: str
    required_hours: int
    total_records: int
    contiguous_latest_hours: int
    sufficient_for_forecast: bool
    status: str = Field(description="SUFFICIENT | INSUFFICIENT_HISTORY | MISSING_TIMESTAMPS | MISSING_HISTORY")
    window_start: Optional[str] = None
    window_end: Optional[str] = None
    missing_hours_count: int
    missing_timestamps: List[str] = Field(default_factory=list)
    message: str


class ArrivalHistoryIngestResponse(BaseModel):
    """Result summary after persistently recording hourly arrival observations."""

    facility_id: str
    submitted_count: int
    inserted_count: int
    updated_count: int
    earliest_submitted: str
    latest_submitted: str
    coverage: ArrivalHistoryCoverageSummary


class ArrivalObservationRecord(BaseModel):
    """Single persisted hourly arrival observation stored in PostgreSQL/SQLAlchemy."""

    facility_id: str
    timestamp: str
    arrival_rate: float
    source: str
    recorded_by: Optional[str] = None
    updated_at: Optional[str] = None


class ArrivalHistoryListResponse(BaseModel):
    """Chronological list of stored hourly arrival observations with coverage status."""

    facility_id: str
    count: int
    observations: List[ArrivalObservationRecord]
    coverage: ArrivalHistoryCoverageSummary


class ArrivalHistoryValidationResponse(BaseModel):
    """Forecast-readiness validation verdict for persisted or candidate arrival history."""

    facility_id: str
    is_valid: bool
    ready_for_forecast: bool
    status: str
    required_hours: int
    provided_hours: int
    contiguous_latest_hours: int
    window_start: Optional[str] = None
    window_end: Optional[str] = None
    missing_hours_count: int
    missing_timestamps: List[str] = Field(default_factory=list)
    error_code: Optional[str] = None
    message: str
