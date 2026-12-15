"""
Historical Arrival Input Provider, Persistent Store, and Validation Layer for ERFlow Forecasting.

Separates:
1. Actual historical hospital arrival observations (explicit timestamped, explicit hourly sequence,
   or persistent SQLAlchemy/PostgreSQL hospital observation store — NEVER static training CSV rows).
2. Missing/invalid historical observations (explicitly rejected / flagged unavailable with coverage metadata).
3. Explicitly configured demo history (available ONLY in DEMO mode and tagged as DEMO).
"""

from __future__ import annotations

import logging
import math
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from ..auth.rbac import DEFAULT_FACILITY_ID
from ..db.config import DatabaseConfig, get_database_config
from ..db.models import HospitalArrivalObservationORM
from ..db.session import (
    DatabaseUnavailableError,
    build_engine,
    create_session_factory,
    init_database_schema,
    session_scope,
)
from ..schemas.hospital_state import ArrivalObservation, HospitalState

logger = logging.getLogger("erflow.history_provider")

REQUIRED_LSTM_TIMESTEPS = 168

# Explicitly configured demonstration hourly arrival baseline (used ONLY in DEMO mode)
EXPLICIT_DEMO_HOURLY_PATTERN_24H: List[float] = [
    10.0, 9.0, 8.0, 8.0, 9.0, 10.0, 12.0, 15.0,
    19.0, 22.0, 23.0, 24.0, 23.0, 22.0, 23.0, 24.0,
    26.0, 29.0, 32.0, 34.0, 31.0, 26.0, 18.0, 13.0,
]


class HistoryValidationError(ValueError):
    """Structured validation error raised when ingested arrival history violates data quality rules."""

    def __init__(self, error_code: str, message: str, *, field: str = "observations") -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.field = field


class DuplicateObservationError(Exception):
    """Raised when attempting to insert duplicate observation timestamps with allow_update=False."""

    def __init__(self, message: str, *, duplicates: Optional[List[str]] = None) -> None:
        super().__init__(message)
        self.message = message
        self.duplicates = duplicates or []


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc_datetime(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_utc_iso(dt: datetime) -> str:
    return _ensure_utc_datetime(dt).isoformat().replace("+00:00", "Z")


def parse_hourly_utc_timestamp(raw_ts: Any, *, require_exact_hour: bool = True) -> datetime:
    """Parse an ISO-8601 timestamp into UTC and verify top-of-hour alignment when required."""
    if not isinstance(raw_ts, str) or not raw_ts.strip():
        raise HistoryValidationError(
            "INVALID_FEATURE_VALUE",
            f"Unparseable or empty timestamp: {raw_ts!r}.",
            field="timestamp",
        )
    text = raw_ts.strip()
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise HistoryValidationError(
            "INVALID_FEATURE_VALUE",
            f"Unparseable timestamp: {raw_ts!r}. Expected ISO-8601 format.",
            field="timestamp",
        ) from exc

    utc_dt = _ensure_utc_datetime(parsed)
    if require_exact_hour and (utc_dt.minute != 0 or utc_dt.second != 0 or utc_dt.microsecond != 0):
        raise HistoryValidationError(
            "INVALID_TIME_INTERVAL",
            f"Timestamp {raw_ts!r} must align to an exact hour boundary (minute/second/microsecond must be 00:00).",
            field="timestamp",
        )
    return utc_dt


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
    missing_timestamps: List[str] = field(default_factory=list)
    facility_id: Optional[str] = None
    error_code: Optional[str] = None
    error_message: Optional[str] = None

    def to_window_metadata(self) -> Dict[str, Any]:
        meta: Dict[str, Any] = {
            "mode": self.mode,
            "source": self.source,
            "required_hours": self.required_count,
            "provided_hours": self.record_count,
            "start": self.window_start,
            "end": self.window_end,
            "fallback_used": self.fallback_used,
        }
        if self.facility_id:
            meta["facility_id"] = self.facility_id
        if self.missing_timestamps:
            meta["missing_timestamps"] = list(self.missing_timestamps[:24])
            meta["missing_hours_count"] = len(self.missing_timestamps)
        return meta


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


def _compute_missing_hours_between(parsed_times: pd.DatetimeIndex) -> List[str]:
    """Identify explicit missing hourly timestamps between consecutive observations."""
    missing: List[str] = []
    for i in range(1, len(parsed_times)):
        prev_t = parsed_times[i - 1]
        curr_t = parsed_times[i]
        delta = curr_t - prev_t
        if delta > pd.Timedelta(hours=1):
            cursor = prev_t + pd.Timedelta(hours=1)
            while cursor < curr_t:
                missing.append(cursor.isoformat())
                cursor += pd.Timedelta(hours=1)
                if len(missing) >= 168:
                    return missing
    return missing


def validate_timestamped_observations(
    observations: Sequence[ArrivalObservation | Dict[str, Any]],
    mode: str,
    source: str,
    required_length: int = REQUIRED_LSTM_TIMESTEPS,
    *,
    facility_id: Optional[str] = None,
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
            facility_id=facility_id,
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
                    facility_id=facility_id,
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
                facility_id=facility_id,
                error_code="INVALID_FEATURE_VALUE",
                error_message=f"Invalid observation entry at index {idx}.",
            )

    rate_err = _validate_numeric_rates(raw_rates, mode, source, required_length)
    if rate_err is not None:
        rate_err.facility_id = facility_id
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
            facility_id=facility_id,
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
            facility_id=facility_id,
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
            facility_id=facility_id,
            error_code="OUT_OF_ORDER_TIMESTAMPS",
            error_message="Hospital arrival observation timestamps must be strictly chronologically ordered.",
        )

    diffs = parsed.to_series().diff().dropna()
    if (diffs < pd.Timedelta(hours=1)).any():
        return HistoryResolutionResult(
            is_valid=False,
            mode=mode,
            source="UNAVAILABLE",
            fallback_used=False,
            required_count=required_length,
            record_count=len(observations),
            facility_id=facility_id,
            error_code="INVALID_TIME_INTERVAL",
            error_message="Invalid time interval detected: consecutive observations must be spaced exactly 1 hour apart.",
        )

    if (diffs > pd.Timedelta(hours=1)).any():
        missing_ts = _compute_missing_hours_between(parsed)
        return HistoryResolutionResult(
            is_valid=False,
            mode=mode,
            source="UNAVAILABLE",
            fallback_used=False,
            required_count=required_length,
            record_count=len(observations),
            window_start=str(raw_ts[0]),
            window_end=str(raw_ts[-1]),
            missing_timestamps=missing_ts,
            facility_id=facility_id,
            error_code="MISSING_TIMESTAMPS",
            error_message=(
                f"Missing hourly timestamps detected ({len(missing_ts)} gap hour(s)): "
                "consecutive observations must be spaced exactly 1 hour apart."
            ),
        )

    if len(observations) < required_length:
        return HistoryResolutionResult(
            is_valid=False,
            mode=mode,
            source="UNAVAILABLE",
            fallback_used=False,
            required_count=required_length,
            record_count=len(observations),
            window_start=str(raw_ts[0]),
            window_end=str(raw_ts[-1]),
            facility_id=facility_id,
            error_code="INSUFFICIENT_HISTORY",
            error_message=(
                f"Insufficient historical arrival observations: received {len(observations)} hourly points, "
                f"but forecasting requires at least {required_length} consecutive hours."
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
        facility_id=facility_id,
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
                f"but forecasting requires at least {required_length} consecutive hours."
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
    Production history provider for ERFlow forecasting.

    - In REAL mode: consumes explicit timestamped observations, explicit >=168h hourly
      sequences, explicit unit-test persisted observations, or SQLAlchemy/PostgreSQL persisted
      hospital arrival observations (`hospital_arrival_observations`). NEVER reads static
      training records from ER_dataset.csv.
    - In DEMO mode: consumes explicitly supplied demo history or an explicitly configured
      demonstration diurnal sequence, marked clearly as DEMO.
    """

    def __init__(
        self,
        demo_pattern_24h: Optional[List[float]] = None,
        *,
        database_url: Optional[str] = None,
        data_dir: Optional[Path] = None,
        auto_create_tables: bool = True,
        cache_ttl_seconds: float = 10.0,
    ) -> None:
        self._persisted_observations: List[ArrivalObservation] = []
        self._demo_pattern_24h = list(demo_pattern_24h or EXPLICIT_DEMO_HOURLY_PATTERN_24H)
        self._cache_ttl_seconds = float(max(0.0, cache_ttl_seconds))
        self._cache_lock = threading.RLock()
        self._db_cache: Dict[str, Tuple[float, List[ArrivalObservation]]] = {}
        self._explicit_database_url = database_url
        self._data_dir = data_dir
        self._auto_create_tables = auto_create_tables
        self._db_config: Optional[DatabaseConfig] = None
        self._engine = None
        self._session_factory = None
        self._db_lock = threading.RLock()

    def _ensure_db(self) -> None:
        with self._db_lock:
            if self._session_factory is not None:
                return
            self._db_config = get_database_config(
                explicit_url=self._explicit_database_url,
                data_dir=self._data_dir,
            )
            self._engine = build_engine(self._db_config)
            if self._auto_create_tables:
                init_database_schema(self._engine)
            self._session_factory = create_session_factory(self._engine)

    def reconfigure_database(self, database_url: str, *, auto_create_tables: bool = True) -> None:
        """Bind provider cleanly to an explicit SQLAlchemy database URL (useful across restarts & isolated tests)."""
        with self._db_lock:
            if self._engine is not None:
                try:
                    self._engine.dispose()
                except Exception:
                    pass
            self._explicit_database_url = database_url
            self._auto_create_tables = auto_create_tables
            self._engine = None
            self._session_factory = None
            self._invalidate_cache()
            self._ensure_db()

    def _invalidate_cache(self, facility_id: Optional[str] = None) -> None:
        with self._cache_lock:
            if facility_id is None:
                self._db_cache.clear()
            else:
                self._db_cache.pop(facility_id, None)

    def clear_persisted_history(self, facility_id: Optional[str] = None, *, clear_db: bool = False) -> None:
        """Clear persisted hospital observations in memory, and optionally delete rows in DB."""
        self._persisted_observations = []
        self._invalidate_cache(facility_id)
        if clear_db:
            target_fac = (facility_id or DEFAULT_FACILITY_ID).strip() or DEFAULT_FACILITY_ID
            self._ensure_db()
            assert self._session_factory is not None
            with session_scope(self._session_factory) as session:
                session.execute(
                    delete(HospitalArrivalObservationORM).where(
                        HospitalArrivalObservationORM.facility_id == target_fac
                    )
                )

    def set_persisted_history(
        self,
        observations: Sequence[ArrivalObservation | Dict[str, Any]],
        *,
        persist_to_db: bool = False,
        facility_id: str = DEFAULT_FACILITY_ID,
        allow_update: bool = True,
    ) -> None:
        """
        Validate and store hospital observations for subsequent REAL-mode inference calls.
        Preserves isolated in-memory behavior unless `persist_to_db=True` is requested.
        """
        validated = validate_timestamped_observations(
            observations,
            mode="real",
            source="PERSISTED_HOSPITAL_HISTORY",
            required_length=1,
            facility_id=facility_id,
        )
        if not validated.is_valid:
            raise ValueError(validated.error_message or "Invalid persisted hospital history.")
        if persist_to_db:
            self.ingest_observations(
                observations,
                facility_id=facility_id,
                allow_update=allow_update,
                source="PERSISTED_HOSPITAL_HISTORY",
            )
            return
        self._persisted_observations = [
            obs if isinstance(obs, ArrivalObservation) else ArrivalObservation(**obs)
            for obs in observations
        ]

    @staticmethod
    def _normalize_ingestion_items(
        observations: Sequence[ArrivalObservation | Dict[str, Any]],
    ) -> List[Tuple[datetime, float]]:
        if not observations:
            raise HistoryValidationError(
                "MISSING_HISTORY",
                "At least one hourly arrival observation is required for ingestion.",
            )

        seen_hours: set[datetime] = set()
        normalized: List[Tuple[datetime, float]] = []

        for idx, item in enumerate(observations):
            if isinstance(item, ArrivalObservation):
                raw_ts = item.timestamp
                raw_rate = item.arrival_rate
            elif isinstance(item, dict):
                if "timestamp" not in item or "arrival_rate" not in item:
                    raise HistoryValidationError(
                        "MISSING_FEATURES",
                        f"Observation at index {idx} must include 'timestamp' and 'arrival_rate'.",
                    )
                raw_ts = item["timestamp"]
                raw_rate = item["arrival_rate"]
            else:
                raise HistoryValidationError(
                    "INVALID_FEATURE_VALUE",
                    f"Invalid observation payload type at index {idx}.",
                )

            if raw_rate is None or isinstance(raw_rate, bool):
                raise HistoryValidationError(
                    "INVALID_FEATURE_VALUE",
                    f"Missing or boolean arrival_rate at index {idx}.",
                    field="arrival_rate",
                )
            try:
                rate_val = float(raw_rate)
            except (TypeError, ValueError) as exc:
                raise HistoryValidationError(
                    "INVALID_FEATURE_VALUE",
                    f"Non-numeric arrival_rate at index {idx}: {raw_rate!r}.",
                    field="arrival_rate",
                ) from exc
            if not math.isfinite(rate_val):
                raise HistoryValidationError(
                    "NON_FINITE_INPUT",
                    f"Non-finite arrival_rate ({rate_val}) at index {idx}.",
                    field="arrival_rate",
                )
            if rate_val < 0.0:
                raise HistoryValidationError(
                    "INVALID_FEATURE_VALUE",
                    f"Negative arrival_rate ({rate_val}) is invalid at index {idx}.",
                    field="arrival_rate",
                )

            obs_hour = parse_hourly_utc_timestamp(raw_ts, require_exact_hour=True)
            if obs_hour in seen_hours:
                raise HistoryValidationError(
                    "DUPLICATE_TIMESTAMPS",
                    f"Duplicate observation timestamp in request payload: {_format_utc_iso(obs_hour)}.",
                    field="timestamp",
                )
            seen_hours.add(obs_hour)
            normalized.append((obs_hour, rate_val))

        normalized.sort(key=lambda pair: pair[0])
        return normalized

    def ingest_observations(
        self,
        observations: Sequence[ArrivalObservation | Dict[str, Any]],
        *,
        facility_id: str = DEFAULT_FACILITY_ID,
        allow_update: bool = True,
        source: str = "API_INGESTION",
        recorded_by: Optional[str] = None,
        recorded_by_user_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Persist validated hourly arrival observations in the relational database."""
        fac_id = (facility_id or DEFAULT_FACILITY_ID).strip() or DEFAULT_FACILITY_ID
        normalized = self._normalize_ingestion_items(observations)
        hours = [pair[0] for pair in normalized]

        self._ensure_db()
        assert self._session_factory is not None

        inserted_count = 0
        updated_count = 0
        try:
            with session_scope(self._session_factory) as session:
                existing_rows = session.scalars(
                    select(HospitalArrivalObservationORM).where(
                        HospitalArrivalObservationORM.facility_id == fac_id,
                        HospitalArrivalObservationORM.observation_hour.in_(hours),
                    )
                ).all()
                existing_by_hour: Dict[datetime, HospitalArrivalObservationORM] = {
                    _ensure_utc_datetime(row.observation_hour): row for row in existing_rows
                }

                if existing_by_hour and not allow_update:
                    dup_strs = sorted(_format_utc_iso(h) for h in existing_by_hour.keys())
                    raise DuplicateObservationError(
                        f"Duplicate hourly observations already exist for facility '{fac_id}': {', '.join(dup_strs[:5])}",
                        duplicates=dup_strs,
                    )

                now_utc = _utc_now()
                for obs_hour, rate_val in normalized:
                    existing = existing_by_hour.get(obs_hour)
                    if existing is not None:
                        existing.arrival_rate = rate_val
                        existing.source = source
                        existing.recorded_by = recorded_by
                        existing.recorded_by_user_id = recorded_by_user_id
                        existing.updated_at = now_utc
                        updated_count += 1
                    else:
                        session.add(
                            HospitalArrivalObservationORM(
                                facility_id=fac_id,
                                observation_hour=obs_hour,
                                arrival_rate=rate_val,
                                source=source,
                                recorded_by=recorded_by,
                                recorded_by_user_id=recorded_by_user_id,
                                created_at=now_utc,
                                updated_at=now_utc,
                            )
                        )
                        inserted_count += 1
        except IntegrityError as exc:
            raise DuplicateObservationError(
                f"Concurrent duplicate observation write detected for facility '{fac_id}'."
            ) from exc
        except (DuplicateObservationError, HistoryValidationError, DatabaseUnavailableError):
            raise
        except SQLAlchemyError as exc:
            logger.error("Failed to ingest arrival observations for facility=%s: %s", fac_id, exc)
            raise DatabaseUnavailableError("Arrival history database write failed.") from exc

        self._invalidate_cache(fac_id)
        coverage = self.get_history_coverage(facility_id=fac_id)
        return {
            "facility_id": fac_id,
            "submitted_count": len(normalized),
            "inserted_count": inserted_count,
            "updated_count": updated_count,
            "earliest_submitted": _format_utc_iso(hours[0]),
            "latest_submitted": _format_utc_iso(hours[-1]),
            "coverage": coverage,
        }

    def get_persisted_observations(
        self,
        *,
        facility_id: str = DEFAULT_FACILITY_ID,
        limit: Optional[int] = None,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        bypass_cache: bool = False,
    ) -> List[Dict[str, Any]]:
        """Retrieve stored hourly observations in chronological ascending order."""
        fac_id = (facility_id or DEFAULT_FACILITY_ID).strip() or DEFAULT_FACILITY_ID
        self._ensure_db()
        assert self._session_factory is not None

        if not bypass_cache and start_time is None and end_time is None and limit is None:
            with self._cache_lock:
                cached = self._db_cache.get(fac_id)
                if cached and (time.monotonic() - cached[0]) <= self._cache_ttl_seconds:
                    return [
                        {
                            "facility_id": fac_id,
                            "timestamp": o.timestamp,
                            "arrival_rate": o.arrival_rate,
                            "source": "PERSISTED_HOSPITAL_HISTORY",
                        }
                        for o in cached[1]
                    ]

        try:
            with session_scope(self._session_factory) as session:
                stmt = select(HospitalArrivalObservationORM).where(
                    HospitalArrivalObservationORM.facility_id == fac_id
                )
                if start_time is not None:
                    stmt = stmt.where(HospitalArrivalObservationORM.observation_hour >= _ensure_utc_datetime(start_time))
                if end_time is not None:
                    stmt = stmt.where(HospitalArrivalObservationORM.observation_hour <= _ensure_utc_datetime(end_time))

                if limit is not None:
                    stmt = stmt.order_by(HospitalArrivalObservationORM.observation_hour.desc()).limit(max(1, int(limit)))
                    rows = list(reversed(session.scalars(stmt).all()))
                else:
                    stmt = stmt.order_by(HospitalArrivalObservationORM.observation_hour.asc())
                    rows = session.scalars(stmt).all()

                results = [
                    {
                        "id": row.id,
                        "facility_id": row.facility_id,
                        "timestamp": _format_utc_iso(row.observation_hour),
                        "arrival_rate": float(row.arrival_rate),
                        "source": row.source,
                        "recorded_by": row.recorded_by,
                        "updated_at": _format_utc_iso(row.updated_at),
                    }
                    for row in rows
                ]
        except SQLAlchemyError as exc:
            logger.error("Failed retrieving arrival observations for facility=%s: %s", fac_id, exc)
            raise DatabaseUnavailableError("Arrival history database read failed.") from exc

        if start_time is None and end_time is None and limit is None and results:
            obs_objs = [ArrivalObservation(timestamp=r["timestamp"], arrival_rate=r["arrival_rate"]) for r in results]
            with self._cache_lock:
                self._db_cache[fac_id] = (time.monotonic(), obs_objs)

        return results

    def _load_db_observations_cached(
        self,
        facility_id: str,
        max_rows: int = REQUIRED_LSTM_TIMESTEPS * 2,
    ) -> List[ArrivalObservation]:
        fac_id = (facility_id or DEFAULT_FACILITY_ID).strip() or DEFAULT_FACILITY_ID
        now_mono = time.monotonic()
        with self._cache_lock:
            cached = self._db_cache.get(fac_id)
            if cached and cached[1] and (now_mono - cached[0]) <= self._cache_ttl_seconds:
                return list(cached[1][-max_rows:])

        rows = self.get_persisted_observations(
            facility_id=fac_id,
            limit=max_rows,
            bypass_cache=True,
        )
        obs_list = [
            ArrivalObservation(timestamp=r["timestamp"], arrival_rate=r["arrival_rate"])
            for r in rows
        ]
        if obs_list:
            with self._cache_lock:
                self._db_cache[fac_id] = (now_mono, list(obs_list))
        return obs_list

    def get_history_coverage(
        self,
        *,
        facility_id: str = DEFAULT_FACILITY_ID,
        required_hours: int = REQUIRED_LSTM_TIMESTEPS,
    ) -> Dict[str, Any]:
        """Inspect persisted history sufficiency, contiguous tail hours, and missing timestamps."""
        fac_id = (facility_id or DEFAULT_FACILITY_ID).strip() or DEFAULT_FACILITY_ID
        obs_rows = self.get_persisted_observations(facility_id=fac_id, bypass_cache=True)
        total_records = len(obs_rows)
        if total_records == 0:
            return {
                "facility_id": fac_id,
                "required_hours": required_hours,
                "total_records": 0,
                "contiguous_latest_hours": 0,
                "sufficient_for_forecast": False,
                "status": "MISSING_HISTORY",
                "window_start": None,
                "window_end": None,
                "missing_hours_count": required_hours,
                "missing_timestamps": [],
                "message": (
                    f"No hourly arrival observations persisted for facility '{fac_id}' "
                    f"(0 of {required_hours} required hours)."
                ),
            }

        parsed = pd.to_datetime([r["timestamp"] for r in obs_rows], utc=True)
        missing_ts = _compute_missing_hours_between(parsed)

        # Compute trailing contiguous hourly streak ending at latest observation
        contiguous_tail = 1
        for idx in range(len(parsed) - 1, 0, -1):
            if (parsed[idx] - parsed[idx - 1]) == pd.Timedelta(hours=1):
                contiguous_tail += 1
            else:
                break

        latest_window_obs = obs_rows[-required_hours:] if total_records >= required_hours else obs_rows
        latest_parsed = parsed[-len(latest_window_obs):]
        latest_missing = _compute_missing_hours_between(latest_parsed)
        is_sufficient = (contiguous_tail >= required_hours) and (len(latest_missing) == 0)

        if is_sufficient:
            status_code = "SUFFICIENT"
            msg = (
                f"Persisted arrival history satisfies forecast requirements: "
                f"{contiguous_tail} contiguous hourly observations ending {_format_utc_iso(parsed[-1].to_pydatetime())}."
            )
        elif latest_missing:
            status_code = "MISSING_TIMESTAMPS"
            msg = (
                f"Persisted arrival history contains {len(latest_missing)} missing hour(s) in the latest window; "
                f"contiguous tail has {contiguous_tail} of {required_hours} required hours."
            )
        else:
            status_code = "INSUFFICIENT_HISTORY"
            msg = (
                f"Insufficient historical arrival observations for facility '{fac_id}': "
                f"{contiguous_tail} of {required_hours} required consecutive hours recorded."
            )

        return {
            "facility_id": fac_id,
            "required_hours": required_hours,
            "total_records": total_records,
            "contiguous_latest_hours": contiguous_tail,
            "sufficient_for_forecast": is_sufficient,
            "status": status_code,
            "window_start": obs_rows[0]["timestamp"],
            "window_end": obs_rows[-1]["timestamp"],
            "missing_hours_count": len(latest_missing) if latest_missing else max(0, required_hours - contiguous_tail),
            "missing_timestamps": (latest_missing or missing_ts)[:48],
            "message": msg,
        }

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
        fac_id = (getattr(state, "facility_id", None) or DEFAULT_FACILITY_ID).strip() or DEFAULT_FACILITY_ID

        # 1. Explicit timestamped observations on request
        if state.arrival_observations is not None:
            return validate_timestamped_observations(
                state.arrival_observations,
                mode="real",
                source="EXPLICIT_TIMESTAMPED_OBSERVATIONS",
                required_length=required_length,
                facility_id=fac_id,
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

        # 3. Explicit in-memory persisted history (unit-test compatibility)
        if self._persisted_observations:
            return validate_timestamped_observations(
                self._persisted_observations,
                mode="real",
                source="PERSISTED_HOSPITAL_HISTORY",
                required_length=required_length,
                facility_id=fac_id,
            )

        # 4. Persistent PostgreSQL / SQLAlchemy hospital observation store
        try:
            db_obs = self._load_db_observations_cached(fac_id, max_rows=required_length * 2)
        except (DatabaseUnavailableError, SQLAlchemyError) as exc:
            logger.error("Database failure resolving persisted arrival history for facility=%s: %s", fac_id, exc)
            return HistoryResolutionResult(
                is_valid=False,
                mode="real",
                source="UNAVAILABLE",
                fallback_used=False,
                required_count=required_length,
                record_count=0,
                facility_id=fac_id,
                error_code="HISTORY_DATABASE_UNAVAILABLE",
                error_message="Historical arrival observation database is temporarily unavailable.",
            )

        if db_obs:
            validated_db = validate_timestamped_observations(
                db_obs,
                mode="real",
                source="PERSISTED_HOSPITAL_HISTORY",
                required_length=required_length,
                facility_id=fac_id,
            )
            if validated_db.is_valid:
                return validated_db

            # If there was an older historical gap before a valid contiguous >= required_length tail,
            # preserve strict contiguity on the latest streak instead of failing on old history.
            if validated_db.error_code == "MISSING_TIMESTAMPS":
                parsed_tail = pd.to_datetime([o.timestamp for o in db_obs], utc=True)
                tail_start_idx = len(db_obs) - 1
                while tail_start_idx > 0 and (parsed_tail[tail_start_idx] - parsed_tail[tail_start_idx - 1]) == pd.Timedelta(hours=1):
                    tail_start_idx -= 1
                contiguous_obs = db_obs[tail_start_idx:]
                if len(contiguous_obs) >= required_length:
                    return validate_timestamped_observations(
                        contiguous_obs,
                        mode="real",
                        source="PERSISTED_HOSPITAL_HISTORY",
                        required_length=required_length,
                        facility_id=fac_id,
                    )
            return validated_db

        # 5. Missing history in REAL mode -> explicit unavailability (NO silent ER_dataset.csv fallback)
        return HistoryResolutionResult(
            is_valid=False,
            mode="real",
            source="UNAVAILABLE",
            fallback_used=False,
            required_count=required_length,
            record_count=0,
            facility_id=fac_id,
            error_code="MISSING_HISTORY",
            error_message=(
                f"Insufficient historical arrival observations: 0 of {required_length} required hourly "
                f"hospital observations recorded for facility '{fac_id}'. Bundled training data (ER_dataset.csv) "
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
