import logging
from fastapi import APIRouter, Depends, HTTPException, Request, status
from ..auth.dependencies import (
    AuthenticatedPrincipal,
    require_facility_permission,
    require_permission,
    verify_body_facility_access,
)
from ..auth.rbac import Permission
from ..schemas.hospital_state import CORE_OPERATIONAL_NON_NULL_FIELDS, HospitalState
from ..schemas.overview import (
    DashboardOverviewResponse,
    AssistantQueryRequest,
    AssistantQueryResponse,
)
from ..services.inference_executor import (
    InferenceCancelledError,
    InferenceOverloadError,
    InferenceTimeoutError,
    inference_executor,
)
from ..services.overview_service import overview_service
from ..utils.validation import (
    ModelOutputValidationError,
    StructuredValidationError,
    require_explicit_operational_inputs,
    sanitize_error_message,
)

logger = logging.getLogger("erflow.overview_router")

router = APIRouter(
    prefix="/api",
    tags=["Overview & AI Assistant"],
)


@router.post(
    "/dashboard/overview",
    response_model=DashboardOverviewResponse,
    summary="Get aggregated outputs across all 5 ML models"
)
async def get_dashboard_overview(
    state: HospitalState,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.DASHBOARD_VIEW, allow_internal_service=True)),
):
    """Aggregate multi-model predictions for the entire dashboard in a single non-blocking call."""
    verify_body_facility_access(request, principal, state.facility_id, resource_type="dashboard")
    try:
        require_explicit_operational_inputs(state, CORE_OPERATIONAL_NON_NULL_FIELDS)
        return await inference_executor.run_async(
            overview_service.get_overview,
            state,
            operation_name="dashboard_overview",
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
        logger.error(f"Error in dashboard overview: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=sanitize_error_message(f"Dashboard overview aggregation failed: {e}"),
        )


@router.get(
    "/dashboard/overview",
    response_model=DashboardOverviewResponse,
    summary="Get aggregated outputs only when current operational inputs are supplied"
)
async def get_default_dashboard_overview(
    request: Request,
    _ctx=Depends(require_facility_permission(Permission.DASHBOARD_VIEW, allow_internal_service=True)),
):
    """GET cannot infer a current hospital state; require explicit current values via POST."""
    try:
        default_state = HospitalState()
        require_explicit_operational_inputs(default_state, CORE_OPERATIONAL_NON_NULL_FIELDS)
        return await inference_executor.run_async(
            overview_service.get_overview,
            default_state,
            operation_name="default_dashboard_overview",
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
        logger.error(f"Error in default dashboard overview: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=sanitize_error_message(f"Dashboard overview aggregation failed: {e}"),
        )


@router.post(
    "/ai-assistant/query",
    response_model=AssistantQueryResponse,
    summary="Conversational query handler powered by real-time ML state"
)
async def query_ai_assistant(
    query_req: AssistantQueryRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.CHATBOT_ACCESS, allow_internal_service=True)),
):
    """Answer operational questions dynamically using underlying ML models."""
    body_fac = (query_req.hospital_state or {}).get("facility_id") if isinstance(query_req.hospital_state, dict) else None
    verify_body_facility_access(request, principal, body_fac, resource_type="ai_assistant")
    try:
        return await inference_executor.run_async(
            overview_service.answer_assistant_query,
            query_req,
            operation_name="ai_assistant_query",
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
        logger.error(f"Error in AI assistant query: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=sanitize_error_message(f"AI assistant query failed: {e}"),
        )
