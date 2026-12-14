"""Explicit facility-level operational configuration for validation.

Facility-specific limits (such as total ER bed capacity) are read strictly
from explicit environment configuration rather than hardcoding arbitrary
universal hospital constants.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional


def _parse_optional_positive_float(env_name: str) -> Optional[float]:
    raw = os.getenv(env_name)
    if raw is None or not str(raw).strip():
        return None
    val = float(raw)
    if val <= 0.0:
        raise ValueError(f"{env_name} must be > 0 when configured, got {val}.")
    return val


def _parse_float(env_name: str, default: float) -> float:
    raw = os.getenv(env_name)
    if raw is None or not str(raw).strip():
        return default
    return float(raw)


@dataclass(frozen=True)
class FacilityConfig:
    """Explicitly configured facility operational bounds."""

    total_beds: Optional[float] = None
    occupancy_consistency_tolerance_pct: float = 15.0
    severity_min: float = 1.0
    severity_max: float = 5.0


@dataclass(frozen=True)
class PredictionFreshnessConfig:
    """Configured freshness & staleness thresholds (seconds) for prediction responses."""

    recent_max_seconds: int = 300
    older_max_seconds: int = 900
    stale_after_seconds: int = 900

    def to_dict(self) -> dict[str, int]:
        return {
            "recent_max_seconds": self.recent_max_seconds,
            "older_max_seconds": self.older_max_seconds,
            "stale_after_seconds": self.stale_after_seconds,
        }


def get_prediction_freshness_config() -> PredictionFreshnessConfig:
    """Load prediction freshness and staleness thresholds from environment."""
    recent_sec = max(1, int(_parse_float("ERFLOW_PREDICTION_RECENT_SECONDS", 300.0)))
    older_sec = max(recent_sec, int(_parse_float("ERFLOW_PREDICTION_OLDER_SECONDS", 900.0)))
    stale_sec = max(older_sec, int(_parse_float("ERFLOW_PREDICTION_STALE_SECONDS", float(older_sec))))
    return PredictionFreshnessConfig(
        recent_max_seconds=recent_sec,
        older_max_seconds=older_sec,
        stale_after_seconds=stale_sec,
    )


def get_facility_config() -> FacilityConfig:
    """Load facility capacity and severity scale configuration from environment."""
    total_beds = _parse_optional_positive_float("ERFLOW_TOTAL_BEDS")
    tol = max(0.0, _parse_float("ERFLOW_OCCUPANCY_TOLERANCE_PCT", 15.0))
    sev_min = _parse_float("ERFLOW_SEVERITY_MIN", 1.0)
    sev_max = _parse_float("ERFLOW_SEVERITY_MAX", 5.0)
    if sev_min >= sev_max:
        raise ValueError(f"Configured severity range invalid: {sev_min} >= {sev_max}")
    return FacilityConfig(
        total_beds=total_beds,
        occupancy_consistency_tolerance_pct=tol,
        severity_min=sev_min,
        severity_max=sev_max,
    )
