import asyncio
import logging
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from ..auth.dependencies import (
    AuthenticatedPrincipal,
    enforce_facility_access,
    require_facility_permission,
    require_permission,
    resolve_facility_id,
    verify_body_facility_access,
)
from ..auth.rbac import Permission, role_has_permission
from ..auth.service import auth_service
from ..db.session import (
    DatabaseUnavailableError,
    DuplicateActionError,
    IdempotencyConflictError,
    OptimisticLockError,
)
from ..schemas.hospital_state import HospitalState
from ..schemas.orchestrator import (
    OrchestratorRequest,
    OrchestratorResponse,
    OrchestratorAnalysisRequest,
)
from ..schemas.overview import DashboardOverviewResponse
from ..services.inference_executor import (
    InferenceCancelledError,
    InferenceOverloadError,
    InferenceTimeoutError,
    inference_executor,
)
from ..services.orchestrator_service import orchestrator_service
from ..utils.validation import (
    ModelOutputValidationError,
    StructuredValidationError,
    build_structured_error_payload,
    sanitize_error_message,
)

logger = logging.getLogger("erflow.orchestrator_router")

router = APIRouter(
    prefix="/api",
    tags=["ED Command & Workload Orchestrator"],
)


def _extract_state_and_overview(req: OrchestratorAnalysisRequest):
    """Safely extracts HospitalState and optional DashboardOverviewResponse from flexible request."""
    if req.hospital_state:
        state = HospitalState(**req.hospital_state)
    else:
        state_dict = {
            k: v for k, v in req.model_dump().items()
            if v is not None and k not in ["hospital_state", "predictions"]
        }
        state = HospitalState(**state_dict) if state_dict else HospitalState()

    overview = None
    if req.predictions:
        try:
            overview = DashboardOverviewResponse(**req.predictions)
        except Exception as e:
            logger.warning(f"Could not parse passed predictions into DashboardOverviewResponse: {e}")
            overview = None

    return state, overview


@router.post(
    "/orchestrator/analyze",
    response_model=OrchestratorResponse,
    summary="Evaluate ED workload strain, prioritized issues, and resource recommendations"
)
async def analyze_ed_operations(
    req: OrchestratorAnalysisRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.RECOMMENDATIONS_REVIEW, allow_internal_service=True)),
):
    """
    Evaluates real ER operational telemetry and consumes outputs from all 5 ML models
    (LSTM forecast, XGBoost Regressor, XGBoost Classifier, K-Means flow patterns, Hybrid K-Means & Statistical Surge Detector).
    Supports either direct HospitalState flat fields or nested hospital_state and predictions.
    """
    try:
        state, overview = _extract_state_and_overview(req)
        verify_body_facility_access(request, principal, state.facility_id, resource_type="orchestrator")
        return await inference_executor.run_async(
            orchestrator_service.analyze_operations,
            state,
            overview,
            operation_name="orchestrator_analyze",
            is_overview=(overview is None),
            request=request,
        )
    except (
        InferenceOverloadError,
        InferenceTimeoutError,
        InferenceCancelledError,
        StructuredValidationError,
        ModelOutputValidationError,
        HTTPException,
    ):
        raise
    except Exception as e:
        logger.error(f"Error in ED Command Orchestrator analysis: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=sanitize_error_message(f"ED Command Orchestrator evaluation failed: {e}"),
        )


@router.get(
    "/orchestrator/analyze",
    response_model=OrchestratorResponse,
    summary="Get orchestrator evaluation using default hospital state"
)
async def get_default_ed_orchestrator_analysis(
    request: Request,
    _ctx=Depends(require_facility_permission(Permission.RECOMMENDATIONS_REVIEW, allow_internal_service=True)),
):
    """Default GET endpoint for initial loading of Orchestrator state."""
    try:
        default_state = HospitalState()
        return await inference_executor.run_async(
            orchestrator_service.analyze_operations,
            default_state,
            operation_name="default_orchestrator_analyze",
            is_overview=True,
            request=request,
        )
    except (
        InferenceOverloadError,
        InferenceTimeoutError,
        InferenceCancelledError,
        StructuredValidationError,
        ModelOutputValidationError,
        HTTPException,
    ):
        raise
    except Exception as e:
        logger.error(f"Error in default ED Orchestrator evaluation: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=build_structured_error_payload(
                error_code="INTERNAL_SERVER_ERROR",
                field="orchestrator",
                message="ED Command Orchestrator evaluation failed due to an internal service error.",
                http_status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            ),
        )


@router.post(
    "/operations/orchestrator",
    response_model=OrchestratorResponse,
    summary="Alias endpoint for ED Command Orchestrator"
)
async def analyze_ed_operations_alias(
    req: OrchestratorAnalysisRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.RECOMMENDATIONS_REVIEW, allow_internal_service=True)),
):
    """Alias route supporting /api/operations/orchestrator."""
    return await analyze_ed_operations(req, request, principal)


# ==============================================================================
# ACTION QUEUE ENDPOINTS
# ==============================================================================

from ..schemas.action_queue import (
    ActionQueueResponse,
    ActionItem,
    CreateActionRequest,
    UpdateActionStatusRequest,
    ActionStatus,
)
from ..services.action_queue_service import action_queue_service


def _raise_action_queue_http_error(exc: Exception, context_label: str) -> None:
    """Translates database, concurrency, idempotency, and validation exceptions into structured HTTP errors."""
    if isinstance(exc, (StructuredValidationError, ModelOutputValidationError, HTTPException)):
        raise exc
    if isinstance(exc, KeyError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=build_structured_error_payload(
                error_code="ACTION_NOT_FOUND",
                field="action_id",
                message=sanitize_error_message(str(exc)),
                http_status=status.HTTP_404_NOT_FOUND,
            ),
        )
    if isinstance(exc, OptimisticLockError):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=build_structured_error_payload(
                error_code="OPTIMISTIC_LOCK_CONFLICT",
                field="expected_version",
                message=sanitize_error_message(str(exc)),
                http_status=status.HTTP_409_CONFLICT,
            ),
        )
    if isinstance(exc, IdempotencyConflictError):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=build_structured_error_payload(
                error_code="IDEMPOTENCY_CONFLICT",
                field="idempotency_key",
                message=sanitize_error_message(str(exc)),
                http_status=status.HTTP_409_CONFLICT,
            ),
        )
    if isinstance(exc, DuplicateActionError):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=build_structured_error_payload(
                error_code="DUPLICATE_ACTION",
                field="id",
                message=sanitize_error_message(str(exc)),
                http_status=status.HTTP_409_CONFLICT,
            ),
        )
    if isinstance(exc, DatabaseUnavailableError):
        logger.error("Action queue database unavailable during %s: %s", context_label, sanitize_error_message(str(exc)))
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=build_structured_error_payload(
                error_code="DATABASE_UNAVAILABLE",
                field="database",
                message="Action queue database is temporarily unavailable. Please retry shortly.",
                http_status=status.HTTP_503_SERVICE_UNAVAILABLE,
            ),
        )
    if isinstance(exc, ValueError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=build_structured_error_payload(
                error_code="INVALID_ACTION_REQUEST",
                field="request",
                message=sanitize_error_message(str(exc)),
                http_status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            ),
        )
    logger.error("Unexpected action queue error during %s: %s", context_label, exc, exc_info=True)
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail=build_structured_error_payload(
            error_code="INTERNAL_SERVER_ERROR",
            field="action_queue",
            message=f"{context_label} failed due to an internal service error.",
            http_status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        ),
    )


@router.get(
    "/orchestrator/action-queue",
    response_model=ActionQueueResponse,
    summary="Get operational action queue items and summary metrics"
)
async def get_action_queue(
    request: Request,
    filter_status: str = "ALL",
    priority: Optional[str] = Query(default=None, description="Optional priority filter (HIGH, MEDIUM, LOW)"),
    assigned_to: Optional[str] = Query(default=None, description="Optional assignee filter"),
    facility_id: Optional[str] = Query(default=None, description="Optional facility filter"),
    page: int = Query(default=1, ge=1, description="1-based page number"),
    page_size: int = Query(default=50, ge=1, le=200, description="Items per page"),
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.ACTION_QUEUE_VIEW, allow_internal_service=True)),
):
    """
    Retrieves facility-scoped Action Queue tasks filtered by status (ALL, HIGH PRIORITY, NEW, ACKNOWLEDGED, MONITORING, COMPLETED),
    priority, or assignee, with pagination and database-computed summary metrics.
    """
    try:
        explicit_fac = (facility_id or request.headers.get("X-Facility-ID") or "").strip() or None
        scoped_fac_ids = None
        if explicit_fac:
            enforce_facility_access(request, principal, explicit_fac, resource_type="action_queue")
            scoped_fac_ids = [explicit_fac]
        elif principal.user is not None and not principal.is_admin:
            scoped_fac_ids = list(principal.authorized_facility_ids)

        return await asyncio.to_thread(
            action_queue_service.get_action_queue,
            None,
            filter_status,
            priority=priority,
            assigned_to=assigned_to,
            facility_ids=scoped_fac_ids,
            page=page,
            page_size=page_size,
        )
    except Exception as e:
        _raise_action_queue_http_error(e, "retrieve action queue")


@router.post(
    "/orchestrator/action-queue",
    response_model=ActionQueueResponse,
    summary="Sync action queue with current hospital state and retrieve items"
)
async def sync_action_queue(
    req: OrchestratorAnalysisRequest,
    request: Request,
    filter_status: str = "ALL",
    priority: Optional[str] = Query(default=None, description="Optional priority filter (HIGH, MEDIUM, LOW)"),
    assigned_to: Optional[str] = Query(default=None, description="Optional assignee filter"),
    page: int = Query(default=1, ge=1, description="1-based page number"),
    page_size: int = Query(default=50, ge=1, le=200, description="Items per page"),
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.ACTION_QUEUE_CREATE, allow_internal_service=True)),
):
    """
    Evaluates current ER state, syncs new recommendations into the persistent Action Queue database
    within authorized facility scope, and returns filtered, paginated task items.
    """
    try:
        state, overview = _extract_state_and_overview(req)
        fac_id = verify_body_facility_access(request, principal, state.facility_id, resource_type="action_queue")
        scoped_fac_ids = None if principal.is_admin else [fac_id]
        return await asyncio.to_thread(
            action_queue_service.get_action_queue,
            state,
            filter_status,
            overview,
            priority=priority,
            assigned_to=assigned_to,
            facility_ids=scoped_fac_ids,
            facility_id=fac_id,
            actor_user=principal.user,
            page=page,
            page_size=page_size,
        )
    except Exception as e:
        _raise_action_queue_http_error(e, "sync action queue")


@router.post(
    "/orchestrator/action-queue/items",
    response_model=ActionItem,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new operational action item with optional idempotency key"
)
async def create_action_item(
    payload: CreateActionRequest,
    request: Request,
    response: Response,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.ACTION_QUEUE_CREATE, allow_internal_service=False)),
):
    """Creates a new operational action item scoped to an authorized facility using trusted creator identity."""
    try:
        fac_id = verify_body_facility_access(request, principal, payload.facility_id, resource_type="action_item")
        item, created = await asyncio.to_thread(
            action_queue_service.create_action,
            payload,
            actor_user=principal.user,
            facility_id=fac_id,
        )
        if not created:
            response.status_code = status.HTTP_200_OK
        elif principal.user is not None:
            auth_service.record_audit_event(
                event_type="ACTION_CREATED",
                resource_type="action_item",
                resource_id=item.id,
                facility_id=item.facility_id,
                actor_user_id=principal.user.id,
                actor_email=principal.user.email,
                actor_role=principal.user.role,
                details=f"Created action '{item.id}' with priority '{item.priority}'.",
            )
        return item
    except Exception as e:
        _raise_action_queue_http_error(e, "create action item")


@router.get(
    "/orchestrator/action-queue/{action_id}",
    response_model=ActionItem,
    summary="Retrieve a single operational action item with status history"
)
async def get_action_item(
    action_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.ACTION_QUEUE_VIEW, allow_internal_service=True)),
):
    """Retrieves an individual action item after enforcing facility access control."""
    try:
        item = await asyncio.to_thread(action_queue_service.get_action_by_id, action_id)
        if item is None:
            raise KeyError(f"Action item '{action_id}' not found.")
        enforce_facility_access(request, principal, item.facility_id, resource_type="action_item", resource_id=action_id)
        return item
    except Exception as e:
        _raise_action_queue_http_error(e, f"fetch action '{action_id}'")


@router.patch(
    "/orchestrator/action-queue/{action_id}/status",
    response_model=ActionItem,
    summary="Update action status (NEW -> ACKNOWLEDGED -> MONITORING -> COMPLETED)"
)
async def update_action_status(
    action_id: str,
    payload: UpdateActionStatusRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.ACTION_QUEUE_ACKNOWLEDGE, allow_internal_service=False)),
):
    """
    Updates the state of an action item with RBAC permission verification, facility isolation,
    assignee ownership checks, and server-derived actor identity.
    """
    try:
        assert principal.user is not None
        requires_manage = (
            payload.status != ActionStatus.ACKNOWLEDGED
            or payload.assigned_to is not None
            or payload.assigned_user_id is not None
        )
        if requires_manage and not role_has_permission(principal.user.role, Permission.ACTION_QUEUE_MANAGE):
            auth_service.record_audit_event(
                event_type="ACCESS_DENIED",
                resource_type="action_item",
                resource_id=action_id,
                outcome="DENIED",
                actor_user_id=principal.user.id,
                actor_email=principal.user.email,
                actor_role=principal.user.role,
                details=f"Role '{principal.user.role}' lacks permission '{Permission.ACTION_QUEUE_MANAGE.value}'.",
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=build_structured_error_payload(
                    error_code="INSUFFICIENT_PERMISSIONS",
                    field="status",
                    message=f"Role '{principal.user.role}' lacks permission '{Permission.ACTION_QUEUE_MANAGE.value}'.",
                    http_status=status.HTTP_403_FORBIDDEN,
                ),
            )

        existing_item = await asyncio.to_thread(action_queue_service.get_action_by_id, action_id)
        if existing_item is not None:
            enforce_facility_access(
                request,
                principal,
                existing_item.facility_id,
                resource_type="action_item",
                resource_id=action_id,
            )
            # Enforce assignment ownership for non-administrator operators
            if not principal.is_admin:
                if existing_item.assigned_user_id and existing_item.assigned_user_id != principal.user.id:
                    auth_service.record_audit_event(
                        event_type="ACCESS_DENIED",
                        resource_type="action_item",
                        resource_id=action_id,
                        facility_id=existing_item.facility_id,
                        outcome="DENIED",
                        actor_user_id=principal.user.id,
                        actor_email=principal.user.email,
                        actor_role=principal.user.role,
                        details="Denied modification of action assigned to another operator.",
                    )
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=build_structured_error_payload(
                            error_code="ACTION_ASSIGNMENT_FORBIDDEN",
                            field="assigned_user_id",
                            message="You are not authorized to modify an action assigned to another user.",
                            http_status=status.HTTP_403_FORBIDDEN,
                        ),
                    )
                if (
                    existing_item.assigned_user_id is None
                    and existing_item.assigned_to
                    and "@" in existing_item.assigned_to
                    and existing_item.assigned_to.strip().lower() != principal.user.email.lower()
                ):
                    auth_service.record_audit_event(
                        event_type="ACCESS_DENIED",
                        resource_type="action_item",
                        resource_id=action_id,
                        facility_id=existing_item.facility_id,
                        outcome="DENIED",
                        actor_user_id=principal.user.id,
                        actor_email=principal.user.email,
                        actor_role=principal.user.role,
                        details="Denied modification of action assigned to another user email.",
                    )
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=build_structured_error_payload(
                            error_code="ACTION_ASSIGNMENT_FORBIDDEN",
                            field="assigned_to",
                            message="You are not authorized to modify an action assigned to another user.",
                            http_status=status.HTTP_403_FORBIDDEN,
                        ),
                    )
        else:
            resolve_facility_id(request, principal)
            enforce_facility_access(
                request,
                principal,
                resolve_facility_id(request, principal),
                resource_type="action_item",
                resource_id=action_id,
            )

        updated_item = await asyncio.to_thread(
            action_queue_service.update_action_status,
            action_id,
            payload.status,
            response_option=payload.response_option,
            notes=payload.notes,
            acknowledged_at=payload.acknowledged_at,
            resolved_at=payload.resolved_at,
            resolution_notes=payload.resolution_notes,
            assigned_to=payload.assigned_to,
            assigned_user_id=payload.assigned_user_id,
            expected_version=payload.expected_version,
            idempotency_key=payload.idempotency_key,
            extra_data=payload.model_dump(exclude={"acknowledged_by", "resolved_by"}),
            actor_user=principal.user,
        )
        auth_service.record_audit_event(
            event_type="ACTION_MODIFIED",
            resource_type="action_item",
            resource_id=action_id,
            facility_id=updated_item.facility_id,
            actor_user_id=principal.user.id,
            actor_email=principal.user.email,
            actor_role=principal.user.role,
            details=f"Updated action '{action_id}' status to '{updated_item.status.value}'.",
            metadata={"status": updated_item.status.value, "version": updated_item.version},
        )
        return updated_item
    except Exception as e:
        _raise_action_queue_http_error(e, f"update action status for '{action_id}'")
