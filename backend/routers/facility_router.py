"""Facility configuration, listing, and scoped administrative access endpoints."""

from __future__ import annotations

import logging
from typing import List

from fastapi import APIRouter, Depends, HTTPException, Request, status

from ..auth.dependencies import (
    AuthenticatedPrincipal,
    enforce_facility_access,
    require_permission,
)
from ..auth.rbac import Permission
from ..auth.schemas import CreateFacilityRequest, FacilitySummary, UpdateFacilityConfigRequest
from ..auth.service import auth_service
from ..utils.validation import build_structured_error_payload, sanitize_error_message

logger = logging.getLogger("erflow.facility_router")

router = APIRouter(prefix="/api", tags=["Facilities & Operational Configuration"])


@router.get(
    "/facilities",
    response_model=List[FacilitySummary],
    summary="List facilities authorized for the current user",
)
async def list_authorized_facilities(
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.FACILITIES_READ)),
):
    return auth_service.list_facilities(user=principal.user)


@router.post(
    "/facilities",
    response_model=FacilitySummary,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new facility (Administrator only)",
)
async def create_facility(
    payload: CreateFacilityRequest,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.SYSTEM_SETTINGS_MANAGE)),
):
    try:
        return auth_service.create_facility(
            facility_id=payload.id,
            code=payload.code,
            name=payload.name,
            total_beds=payload.total_beds,
            occupancy_tolerance_pct=payload.occupancy_tolerance_pct,
            severity_min=payload.severity_min,
            severity_max=payload.severity_max,
            actor=principal.user,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=build_structured_error_payload(
                error_code="FACILITY_CONFLICT",
                field="id",
                message=sanitize_error_message(str(exc)),
                http_status=status.HTTP_409_CONFLICT,
            ),
        )


@router.get(
    "/facilities/{facility_id}",
    response_model=FacilitySummary,
    summary="Retrieve facility details (facility-scoped)",
)
async def get_facility_detail(
    facility_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.FACILITIES_READ)),
):
    enforce_facility_access(request, principal, facility_id, resource_type="facility", resource_id=facility_id)
    try:
        return auth_service.get_facility(facility_id)
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=build_structured_error_payload(
                error_code="FACILITY_NOT_FOUND",
                field="facility_id",
                message=sanitize_error_message(str(exc)),
                http_status=status.HTTP_404_NOT_FOUND,
            ),
        )


@router.patch(
    "/facilities/{facility_id}/config",
    response_model=FacilitySummary,
    summary="Update operational configuration for an authorized facility",
)
async def update_facility_configuration(
    facility_id: str,
    payload: UpdateFacilityConfigRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.FACILITIES_CONFIGURE)),
):
    enforce_facility_access(request, principal, facility_id, resource_type="facility_config", resource_id=facility_id)
    try:
        return auth_service.update_facility_config(
            facility_id,
            updates=payload.model_dump(exclude_unset=True),
            actor=principal.user,
        )
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=build_structured_error_payload(
                error_code="FACILITY_NOT_FOUND",
                field="facility_id",
                message=sanitize_error_message(str(exc)),
                http_status=status.HTTP_404_NOT_FOUND,
            ),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=build_structured_error_payload(
                error_code="INVALID_FACILITY_CONFIG",
                field="config",
                message=sanitize_error_message(str(exc)),
                http_status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            ),
        )
