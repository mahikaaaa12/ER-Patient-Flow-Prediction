"""
Historical Arrival Input Provider and Validation Layer for ERFlow LSTM Forecasting.

Separates:
1. Actual historical hospital arrival observations (explicit timestamped, explicit hourly sequence,
   or explicitly persisted hospital observation store — NEVER static training CSV rows).
2. Missing/invalid historical observations (explicitly rejected / flagged unavailable).
3. Explicitly configured demo history (available ONLY in DEMO mode and tagged as DEMO).
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence

import pandas as pd

from ..schemas.hospital_state import ArrivalObservation, HospitalState

REQUIRED_LSTM_TIMESTEPS = 168

# Explicitly configured demonstration hourly arrival baseline (used ONLY in DEMO mode)
EXPLICIT_DEMO_HOURLY_PATTERN_24H: List[float] = [
    10.0, 9.0, 8.0, 8.0, 9.0, 10.0, 12.0, 15.0,
    19.0, 22.0, 23.0, 24.0, 23.0, 22.0, 23.0, 24.0,
    26.0, 29.0, 32.0, 34.0, 31.0, 26.0, 18.0, 13.0,
]


@dataclass
class HistoryResolutionResult:
    """Validated historical arrival sequence or explicit unavailability descriptor."""

    is_valid: bool
    mode: str
    source: str
    fallback_used: bool
    required_count: int = REQUIRED_LSTM_TIMESTEPS
    record_count: int = 0
    rates: List[float] = field(default_factory=list)
    hours: List[int] = field(default_factory=list)
    days: List[int] = field(default_factory=list)
    months: List[int] = field(default_factory=list)
    timestamps: List[str] = field(default_factory=list)
    window_start: Optional[str] = None
    window_end: Optional[str] = None
    error_code: Optional[str] = None
    error_message: Optional[str] = None

    def to_window_metadata(self) -> Dict[str, Any]:
        return {
            "mode": self.mode,
            "source": self.source,
            "required_hours": self.required_count,
            "provided_hours": self.record_count,
            "start": self.window_start,
            "end": self.window_end,
            "fallback_used": self.fallback_used,
        }


class HistoryProvider(ABC):
    """Abstract interface for retrieving validated hospital arrival history."""

    @abstractmethod
    def resolve_history(
        self,
        state: HospitalState,
        mode: str = "real",
        required_length: int = REQUIRED_LSTM_TIMESTEPS,
    ) -> HistoryResolutionResult:
        """Resolve historical arrival observations for the requested execution mode."""


def _validate_numeric_rates(values: Sequence[Any], mode: str, source: str, required_length: int) -> Optional[HistoryResolutionResult]:
    """Return an invalid HistoryResolutionResult if any rate is missing, non-finite, or negative."""
    for idx, val in enumerate(values):
        if val is None or isinstance(val, bool):
            return HistoryResolutionResult(
                is_valid=False,
                mode=mode,
                source="UNAVAILABLE",
                fallback_used=False,
                required_count=required_length,
                record_count=len(values),
                error_code="INVALID_FEATURE_VALUE",
                error_message=f"Missing or boolean arrival_rate at history index {idx}.",
            )
        try:
            fval = float(val)
        except (TypeError, ValueError):
            return HistoryResolutionResult(
                is_valid=False,
                mode=mode,
                source="UNAVAILABLE",
                fallback_used=False,
                required_count=required_length,
                record_count=len(values),
                error_code="INVALID_FEATURE_VALUE",
                error_message=f"Non-numeric arrival_rate at history index {idx}: {val!r}.",
            )
        if not math.isfinite(fval):
            return HistoryResolutionResult(
                is_valid=False,
                mode=mode,
                source="UNAVAILABLE",
                fallback_used=False,
                required_count=required_length,
                record_count=len(values),
                error_code="NON_FINITE_INPUT",
                error_message=f"Non-finite arrival_rate ({fval}) at history index {idx}.",
            )
        if fval < 0.0:
            return HistoryResolutionResult(
                is_valid=False,
                mode=mode,
                source="UNAVAILABLE",
                fallback_used=False,
                required_count=required_length,
                record_count=len(values),
                error_code="INVALID_FEATURE_VALUE",
                error_message=f"Negative arrival_rate ({fval}) at history index {idx}.",
            )
    return None


def validate_timestamped_observations(
    observations: Sequence[ArrivalObservation | Dict[str, Any]],
    mode: str,
    source: str,
    required_length: int = REQUIRED_LSTM_TIMESTEPS,
) -> HistoryResolutionResult:
    """Validate chronologically ordered, gap-free hourly timestamped observations."""
    if not observations:
        return HistoryResolutionResult(
            is_valid=False,
            mode=mode,
            source="UNAVAILABLE",
            fallback_used=False,
            required_count=required_length,
            record_count=0,
            error_code="MISSING_HISTORY",
            error_message="No timestamped hospital arrival observations were supplied.",
        )

    raw_ts: List[str] = []
    raw_rates: List[Any] = []
    for idx, obs in enumerate(observations):
        if isinstance(obs, ArrivalObservation):
            raw_ts.append(obs.timestamp)
            raw_rates.append(obs.arrival_rate)
        elif isinstance(obs, dict):
            if "timestamp" not in obs or "arrival_rate" not in obs:
                return HistoryResolutionResult(
                    is_valid=False,
                    mode=mode,
                    source="UNAVAILABLE",
                    fallback_used=False,
                    required_count=required_length,
                    record_count=len(observations),
                    error_code="MISSING_FEATURES",
                    error_message=f"Observation at index {idx} must include 'timestamp' and 'arrival_rate'.",
                )
            raw_ts.append(obs["timestamp"])
            raw_rates.append(obs["arrival_rate"])
        else:
            return HistoryResolutionResult(
                is_valid=False,
                mode=mode,
                source="UNAVAILABLE",
                fallback_used=False,
                required_count=required_length,
                record_count=len(observations),
                error_code="INVALID_FEATURE_VALUE",
                error_message=f"Invalid observation entry at index {idx}.",
            )

    rate_err = _validate_numeric_rates(raw_rates, mode, source, required_length)
    if rate_err is not None:
        return rate_err

    parsed = pd.to_datetime(raw_ts, errors="coerce")
    if parsed.isnull().any():
        bad_idx = int(parsed.isnull().tolist().index(True))
        return HistoryResolutionResult(
            is_valid=False,
            mode=mode,
            source="UNAVAILABLE",
            fallback_used=False,
            required_count=required_length,
            record_count=len(observations),
            error_code="INVALID_FEATURE_VALUE",
            error_message=f"Unparseable timestamp at observation index {bad_idx}: {raw_ts[bad_idx]!r}.",
        )

    if parsed.duplicated().any():
        return HistoryResolutionResult(
            is_valid=False,
            mode=mode,
            source="UNAVAILABLE",
            fallback_used=False,
            required_count=required_length,
            record_count=len(observations),
            error_code="DUPLICATE_TIMESTAMPS",
            error_message="Duplicate timestamps detected in hospital arrival observations.",
        )

    if not parsed.is_monotonic_increasing:
        return HistoryResolutionResult(
            is_valid=False,
            mode=mode,
            source="UNAVAILABLE",
            fallback_used=False,
            required_count=required_length,
            record_count=len(observations),
            error_code="OUT_OF_ORDER_TIMESTAMPS",
            error_message="Hospital arrival observation timestamps must be strictly chronologically ordered.",
        )

    diffs = parsed.to_series().diff().dropna()
    if (diffs != pd.Timedelta(hours=1)).any():
        return HistoryResolutionResult(
            is_valid=False,
            mode=mode,
            source="UNAVAILABLE",
            fallback_used=False,
            required_count=required_length,
            record_count=len(observations),
            error_code="MISSING_TIMESTAMPS",
            error_message="Missing hourly timestamps detected: consecutive observations must be spaced exactly 1 hour apart.",
        )

    if len(observations) < required_length:
        return HistoryResolutionResult(
            is_valid=False,
            mode=mode,
            source="UNAVAILABLE",
            fallback_used=False,
            required_count=required_length,
            record_count=len(observations),
            window_start=parsed[0].isoformat(),
            window_end=parsed[-1].isoformat(),
            error_code="INSUFFICIENT_HISTORY",
            error_message=(
                f"Insufficient historical arrival observations: received {len(observations)} hourly points, "
                f"but LSTM requires at least {required_length} consecutive hours."
            ),
        )

    # Retain up to 2 * required_length points so causal lags (e.g. lag_168) have real predecessors
    keep_n = min(len(observations), required_length * 2)
    rates = [float(x) for x in raw_rates[-keep_n:]]
    ts_slice = parsed[-keep_n:]
    hours = [int(t.hour) for t in ts_slice]
    days = [int(t.dayofweek) for t in ts_slice]
    months = [int(t.month) for t in ts_slice]
    ts_strs = [t.isoformat() for t in ts_slice]

    # Window metadata reflects the exact final `required_length` timesteps fed to LSTM
    return HistoryResolutionResult(
        is_valid=True,
        mode=mode,
        source=source,
        fallback_used=False,
        required_count=required_length,
        record_count=len(observations),
        rates=rates,
        hours=hours,
        days=days,
        months=months,
        timestamps=ts_strs,
        window_start=ts_strs[-required_length],
        window_end=ts_strs[-1],
    )


def validate_hourly_sequence(
    sequence: Sequence[Any],
    state: HospitalState,
    mode: str,
    source: str,
    required_length: int = REQUIRED_LSTM_TIMESTEPS,
    fallback_used: bool = False,
) -> HistoryResolutionResult:
    """Validate an ordered sequence of hourly arrival counts aligned to state time context."""
    rate_err = _validate_numeric_rates(sequence, mode, source, required_length)
    if rate_err is not None:
        return rate_err

    if len(sequence) < required_length:
        return HistoryResolutionResult(
            is_valid=False,
            mode=mode,
            source="UNAVAILABLE",
            fallback_used=False,
            required_count=required_length,
            record_count=len(sequence),
            error_code="INSUFFICIENT_HISTORY",
            error_message=(
                f"Insufficient historical arrival sequence: received {len(sequence)} hourly values, "
                f"but LSTM requires at least {required_length} consecutive hours."
            ),
        )

    keep_n = min(len(sequence), required_length * 2)
    rates = [float(x) for x in sequence[-keep_n:]]

    anchor_dt: Optional[datetime] = None
    if state.observation_timestamp:
        parsed_anchor = pd.to_datetime(state.observation_timestamp, errors="coerce")
        if pd.isna(parsed_anchor):
            return HistoryResolutionResult(
                is_valid=False,
                mode=mode,
                source="UNAVAILABLE",
                fallback_used=False,
                required_count=required_length,
                record_count=len(sequence),
                error_code="INVALID_FEATURE_VALUE",
                error_message=f"Invalid observation_timestamp: {state.observation_timestamp!r}.",
            )
        anchor_dt = parsed_anchor.to_pydatetime()

    hours: List[int] = []
    days: List[int] = []
    months: List[int] = []
    timestamps: List[str] = []

    if anchor_dt is not None:
        for step in range(keep_n):
            offset = keep_n - 1 - step
            dt_step = anchor_dt - timedelta(hours=offset)
            hours.append(int(dt_step.hour))
            days.append(int(dt_step.weekday()))
            months.append(int(dt_step.month))
            timestamps.append(dt_step.isoformat())
        window_start = timestamps[-required_length]
        window_end = timestamps[-1]
    else:
        curr_h = int(state.hour_of_day)
        curr_d = int(state.day_of_week)
        curr_m = int(state.month)
        for step in range(keep_n):
            offset = keep_n - 1 - step
            h = (curr_h - offset) % 24
            day_shift = (curr_h - offset) // 24
            d = (curr_d + day_shift) % 7
            hours.append(h)
            days.append(d)
            months.append(curr_m)
            timestamps.append(f"T-{offset}h")
        window_start = timestamps[-required_length]
        window_end = timestamps[-1]

    return HistoryResolutionResult(
        is_valid=True,
        mode=mode,
        source=source,
        fallback_used=fallback_used,
        required_count=required_length,
        record_count=len(sequence),
        rates=rates,
        hours=hours,
        days=days,
        months=months,
        timestamps=timestamps,
        window_start=window_start,
        window_end=window_end,
    )


class HospitalHistoryProvider(HistoryProvider):
    """
    Production history provider for ERFlow LSTM forecasting.

    - In REAL mode: consumes ONLY explicit timestamped observations, explicit >=168h hourly
      sequences, or explicitly persisted hospital observations. NEVER reads static training
      records from ER_dataset.csv.
    - In DEMO mode: consumes explicitly supplied demo history or an explicitly configured
      demonstration diurnal sequence, marked clearly as DEMO.
    """

    def __init__(self, demo_pattern_24h: Optional[List[float]] = None) -> None:
        self._persisted_observations: List[ArrivalObservation] = []
        self._demo_pattern_24h = list(demo_pattern_24h or EXPLICIT_DEMO_HOURLY_PATTERN_24H)

    def clear_persisted_history(self) -> None:
        """Clear persisted hospital observations (useful in tests and resets)."""
        self._persisted_observations = []

    def set_persisted_history(self, observations: Sequence[ArrivalObservation | Dict[str, Any]]) -> None:
        """Persist validated hospital observations for subsequent REAL-mode inference calls."""
        validated = validate_timestamped_observations(
            observations,
            mode="real",
            source="PERSISTED_HOSPITAL_HISTORY",
            required_length=1,
        )
        if not validated.is_valid:
            raise ValueError(validated.error_message or "Invalid persisted hospital history.")
        self._persisted_observations = [
            obs if isinstance(obs, ArrivalObservation) else ArrivalObservation(**obs)
            for obs in observations
        ]

    def resolve_history(
        self,
        state: HospitalState,
        mode: str = "real",
        required_length: int = REQUIRED_LSTM_TIMESTEPS,
    ) -> HistoryResolutionResult:
        normalized_mode = (mode or "real").strip().lower()
        if normalized_mode not in ("real", "demo"):
            return HistoryResolutionResult(
                is_valid=False,
                mode=normalized_mode,
                source="UNAVAILABLE",
                fallback_used=False,
                required_count=required_length,
                error_code="INVALID_FEATURE_VALUE",
                error_message=f"Unsupported forecast mode {mode!r}; expected 'real' or 'demo'.",
            )

        if normalized_mode == "demo":
            return self._resolve_demo_history(state, required_length)

        return self._resolve_real_history(state, required_length)

    def _resolve_real_history(
        self,
        state: HospitalState,
        required_length: int,
    ) -> HistoryResolutionResult:
        # 1. Explicit timestamped observations on request
        if state.arrival_observations is not None:
            return validate_timestamped_observations(
                state.arrival_observations,
                mode="real",
                source="EXPLICIT_TIMESTAMPED_OBSERVATIONS",
                required_length=required_length,
            )

        # 2. Explicit ordered hourly sequence on request
        if state.recent_arrival_history is not None:
            return validate_hourly_sequence(
                state.recent_arrival_history,
                state=state,
                mode="real",
                source="EXPLICIT_HOURLY_SEQUENCE",
                required_length=required_length,
                fallback_used=False,
            )

        # 3. Persisted hospital observation store (never populated from ER_dataset.csv)
        if self._persisted_observations:
            return validate_timestamped_observations(
                self._persisted_observations,
                mode="real",
                source="PERSISTED_HOSPITAL_HISTORY",
                required_length=required_length,
            )

        # 4. Missing history in REAL mode -> explicit unavailability (NO silent ER_dataset.csv fallback)
        return HistoryResolutionResult(
            is_valid=False,
            mode="real",
            source="UNAVAILABLE",
            fallback_used=False,
            required_count=required_length,
            record_count=0,
            error_code="MISSING_HISTORY",
            error_message=(
                f"Insufficient historical arrival observations: 0 of {required_length} required hourly "
                "hospital observations provided or persisted. Bundled training data (ER_dataset.csv) "
                "is not substituted in REAL mode."
            ),
        )

    def _resolve_demo_history(
        self,
        state: HospitalState,
        required_length: int,
    ) -> HistoryResolutionResult:
        if state.arrival_observations is not None:
            res = validate_timestamped_observations(
                state.arrival_observations,
                mode="demo",
                source="DEMO_CONFIGURED_HISTORY",
                required_length=required_length,
            )
            res.fallback_used = True
            return res

        if state.recent_arrival_history is not None:
            return validate_hourly_sequence(
                state.recent_arrival_history,
                state=state,
                mode="demo",
                source="DEMO_CONFIGURED_HISTORY",
                required_length=required_length,
                fallback_used=True,
            )

        if not self._demo_pattern_24h or len(self._demo_pattern_24h) < 24:
            return HistoryResolutionResult(
                is_valid=False,
                mode="demo",
                source="UNAVAILABLE",
                fallback_used=False,
                required_count=required_length,
                error_code="UNCONFIGURED_DEMO_HISTORY",
                error_message="Demo mode requested but no demonstration arrival history is configured.",
            )

        # Build explicit 168-hour demo sequence anchored to state.arrival_rate and current hour
        pattern_mean = sum(self._demo_pattern_24h) / len(self._demo_pattern_24h)
        scale = float(state.arrival_rate) / max(1.0, pattern_mean)
        curr_h = int(state.hour_of_day)
        demo_seq: List[float] = []
        for step in range(required_length):
            offset = required_length - 1 - step
            h = (curr_h - offset) % 24
            demo_seq.append(round(max(1.0, self._demo_pattern_24h[h] * scale), 1))

        return validate_hourly_sequence(
            demo_seq,
            state=state,
            mode="demo",
            source="DEMO_CONFIGURED_HISTORY",
            required_length=required_length,
            fallback_used=True,
        )


history_provider = HospitalHistoryProvider()
