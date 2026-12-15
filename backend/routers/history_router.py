"""Authorized API routes for ingesting, retrieving, auditing, and validating hourly patient arrival history."""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from ..auth.dependencies import (
    AuthenticatedPrincipal,
    enforce_facility_access,
    require_permission,
    verify_body_facility_access,
)
from ..auth.rbac import DEFAULT_FACILITY_ID, Permission
from ..db.session import DatabaseUnavailableError
from ..schemas.history import (
    ArrivalHistoryCoverageSummary,
    ArrivalHistoryIngestRequest,
    ArrivalHistoryIngestResponse,
    ArrivalHistoryListResponse,
    ArrivalHistoryValidationResponse,
    ArrivalObservationRecord,
)
from ..schemas.hospital_state import HospitalState
from ..services.history_provider import (
    REQUIRED_LSTM_TIMESTEPS,
    DuplicateObservationError,
    HistoryValidationError,
    history_provider,
    parse_hourly_utc_timestamp,
    validate_timestamped_observations,
)
from ..utils.validation import build_structured_error_payload, sanitize_error_message

logger = logging.getLogger("erflow.history_router")

router = APIRouter(
    prefix="/api",
    tags=["Arrival History Pipeline"],
)


def _resolve_target_facility(principal: AuthenticatedPrincipal, requested_facility: Optional[str]) -> str:
    if requested_facility and requested_facility.strip():
        return requested_facility.strip()
    if principal.authorized_facility_ids:
        return principal.authorized_facility_ids[0]
    return DEFAULT_FACILITY_ID


@router.post(
    "/history/arrivals",
    response_model=ArrivalHistoryIngestResponse,
    summary="Ingest or correct hourly patient arrival observations",
)
async def ingest_arrival_history(
    payload: ArrivalHistoryIngestRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.HISTORY_INGEST, allow_internal_service=True)),
):
    """
    Validate and persist hourly arrival observations in PostgreSQL/SQLAlchemy.
    Protected by RBAC (`history:ingest`) and facility scope checks.
    """
    fac_id = _resolve_target_facility(principal, payload.facility_id)
    verify_body_facility_access(request, principal, fac_id, resource_type="arrival_history")

    try:
        result = history_provider.ingest_observations(
            payload.observations,
            facility_id=fac_id,
            allow_update=payload.allow_update,
            source=payload.source or "API_INGESTION",
            recorded_by=principal.actor_label,
            recorded_by_user_id=principal.user.id if principal.user else None,
        )
        return ArrivalHistoryIngestResponse(
            facility_id=result["facility_id"],
            submitted_count=result["submitted_count"],
            inserted_count=result["inserted_count"],
            updated_count=result["updated_count"],
            earliest_submitted=result["earliest_submitted"],
            latest_submitted=result["latest_submitted"],
            coverage=ArrivalHistoryCoverageSummary(**result["coverage"]),
        )
    except HistoryValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=build_structured_error_payload(
                error_code=exc.error_code,
                field=exc.field,
                message=sanitize_error_message(exc.message),
                http_status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            ),
        )
    except DuplicateObservationError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=build_structured_error_payload(
                error_code="DUPLICATE_TIMESTAMPS",
                field="observations",
                message=sanitize_error_message(exc.message),
                http_status=status.HTTP_409_CONFLICT,
            ),
        )
    except DatabaseUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=build_structured_error_payload(
                error_code="DATABASE_UNAVAILABLE",
                field="database",
                message=sanitize_error_message(str(exc)),
                http_status=status.HTTP_503_SERVICE_UNAVAILABLE,
            ),
        )


@router.get(
    "/history/arrivals",
    response_model=ArrivalHistoryListResponse,
    summary="Retrieve persisted hourly arrival observations in chronological order",
)
async def get_arrival_history(
    request: Request,
    facility_id: Optional[str] = Query(None, max_length=64),
    limit: int = Query(336, ge=1, le=2160),
    start_time: Optional[str] = Query(None, description="Optional ISO-8601 start timestamp filter"),
    end_time: Optional[str] = Query(None, description="Optional ISO-8601 end timestamp filter"),
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.FORECAST_VIEW, allow_internal_service=True)),
):
    fac_id = _resolve_target_facility(principal, facility_id)
    enforce_facility_access(request, principal, fac_id, resource_type="arrival_history", resource_id=fac_id)

    try:
        parsed_start = parse_hourly_utc_timestamp(start_time, require_exact_hour=False) if start_time else None
        parsed_end = parse_hourly_utc_timestamp(end_time, require_exact_hour=False) if end_time else None
        rows = history_provider.get_persisted_observations(
            facility_id=fac_id,
            limit=limit,
            start_time=parsed_start,
            end_time=parsed_end,
        )
        cov = history_provider.get_history_coverage(facility_id=fac_id)
        return ArrivalHistoryListResponse(
            facility_id=fac_id,
            count=len(rows),
            observations=[
                ArrivalObservationRecord(
                    facility_id=r["facility_id"],
                    timestamp=r["timestamp"],
                    arrival_rate=r["arrival_rate"],
                    source=r["source"],
                    recorded_by=r.get("recorded_by"),
                    updated_at=r.get("updated_at"),
                )
                for r in rows
            ],
            coverage=ArrivalHistoryCoverageSummary(**cov),
        )
    except HistoryValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=build_structured_error_payload(
                error_code=exc.error_code,
                field=exc.field,
                message=sanitize_error_message(exc.message),
                http_status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            ),
        )
    except DatabaseUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=build_structured_error_payload(
                error_code="DATABASE_UNAVAILABLE",
                field="database",
                message=sanitize_error_message(str(exc)),
                http_status=status.HTTP_503_SERVICE_UNAVAILABLE,
            ),
        )


@router.get(
    "/history/arrivals/coverage",
    response_model=ArrivalHistoryCoverageSummary,
    summary="Retrieve arrival history coverage and gap diagnostics",
)
async def get_arrival_history_coverage(
    request: Request,
    facility_id: Optional[str] = Query(None, max_length=64),
    required_hours: int = Query(REQUIRED_LSTM_TIMESTEPS, ge=1, le=720),
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.FORECAST_VIEW, allow_internal_service=True)),
):
    fac_id = _resolve_target_facility(principal, facility_id)
    enforce_facility_access(request, principal, fac_id, resource_type="arrival_history", resource_id=fac_id)
    try:
        cov = history_provider.get_history_coverage(facility_id=fac_id, required_hours=required_hours)
        return ArrivalHistoryCoverageSummary(**cov)
    except DatabaseUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=build_structured_error_payload(
                error_code="DATABASE_UNAVAILABLE",
                field="database",
                message=sanitize_error_message(str(exc)),
                http_status=status.HTTP_503_SERVICE_UNAVAILABLE,
            ),
        )


@router.get(
    "/history/arrivals/validate",
    response_model=ArrivalHistoryValidationResponse,
    summary="Validate persisted arrival history readiness for forecasting",
)
async def validate_persisted_arrival_history(
    request: Request,
    facility_id: Optional[str] = Query(None, max_length=64),
    required_hours: int = Query(REQUIRED_LSTM_TIMESTEPS, ge=1, le=720),
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.FORECAST_VIEW, allow_internal_service=True)),
):
    fac_id = _resolve_target_facility(principal, facility_id)
    enforce_facility_access(request, principal, fac_id, resource_type="arrival_history", resource_id=fac_id)
    try:
        cov = history_provider.get_history_coverage(facility_id=fac_id, required_hours=required_hours)
        resolved = history_provider.resolve_history(
            HospitalState(facility_id=fac_id),
            mode="real",
            required_length=required_hours,
        )
        return ArrivalHistoryValidationResponse(
            facility_id=fac_id,
            is_valid=resolved.is_valid,
            ready_for_forecast=resolved.is_valid,
            status="SUFFICIENT" if resolved.is_valid else (resolved.error_code or cov["status"]),
            required_hours=required_hours,
            provided_hours=cov["total_records"],
            contiguous_latest_hours=cov["contiguous_latest_hours"],
            window_start=resolved.window_start or cov["window_start"],
            window_end=resolved.window_end or cov["window_end"],
            missing_hours_count=cov["missing_hours_count"],
            missing_timestamps=cov["missing_timestamps"],
            error_code=resolved.error_code,
            message=resolved.error_message or cov["message"],
        )
    except DatabaseUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=build_structured_error_payload(
                error_code="DATABASE_UNAVAILABLE",
                field="database",
                message=sanitize_error_message(str(exc)),
                http_status=status.HTTP_503_SERVICE_UNAVAILABLE,
            ),
        )


@router.post(
    "/history/arrivals/validate",
    response_model=ArrivalHistoryValidationResponse,
    summary="Validate candidate hourly observations against forecasting pipeline rules",
)
async def validate_candidate_arrival_history(
    payload: ArrivalHistoryIngestRequest,
    request: Request,
    required_hours: int = Query(REQUIRED_LSTM_TIMESTEPS, ge=1, le=720),
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.FORECAST_VIEW, allow_internal_service=True)),
):
    fac_id = _resolve_target_facility(principal, payload.facility_id)
    enforce_facility_access(request, principal, fac_id, resource_type="arrival_history", resource_id=fac_id)

    res = validate_timestamped_observations(
        payload.observations,
        mode="real",
        source=payload.source or "CANDIDATE_VALIDATION",
        required_length=required_hours,
        facility_id=fac_id,
    )
    return ArrivalHistoryValidationResponse(
        facility_id=fac_id,
        is_valid=res.is_valid,
        ready_for_forecast=res.is_valid,
        status="SUFFICIENT" if res.is_valid else (res.error_code or "INVALID_HISTORY"),
        required_hours=required_hours,
        provided_hours=res.record_count,
        contiguous_latest_hours=res.record_count if res.is_valid else 0,
        window_start=res.window_start,
        window_end=res.window_end,
        missing_hours_count=len(res.missing_timestamps) if res.missing_timestamps else (0 if res.is_valid else max(0, required_hours - res.record_count)),
        missing_timestamps=res.missing_timestamps,
        error_code=res.error_code,
        message=res.error_message or f"Candidate payload contains {res.record_count} valid contiguous hourly observations.",
    )
