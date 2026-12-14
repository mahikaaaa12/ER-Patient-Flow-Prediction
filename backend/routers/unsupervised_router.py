import logging
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Request, status
from ..auth.dependencies import (
    AuthenticatedPrincipal,
    require_facility_permission,
    require_permission,
    verify_body_facility_access,
)
from ..auth.rbac import Permission
from ..auth.schemas import SurgeAcknowledgeRequest
from ..auth.service import auth_service
from ..schemas.hospital_state import HospitalState
from ..schemas.unsupervised import (
    FlowPatternResponse,
    SurgeDetectionResponse,
    UnsupervisedPredictionResponse,
)
from ..services.inference_executor import (
    InferenceCancelledError,
    InferenceOverloadError,
    InferenceTimeoutError,
    inference_executor,
)
from ..services.monitoring_service import monitoring_service
from ..services.unsupervised_service import get_surge_policy_config, unsupervised_service
from ..utils.validation import ModelOutputValidationError, StructuredValidationError, sanitize_error_message

logger = logging.getLogger("erflow.unsupervised_router")

router = APIRouter(
    prefix="/api",
    tags=["Unsupervised Learning"],
)


@router.post(
    "/predict/unsupervised",
    response_model=UnsupervisedPredictionResponse,
    summary="Run flow pattern clustering and surge detection"
)
async def predict_unsupervised(
    state: HospitalState,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.PREDICTIONS_READ, allow_internal_service=True)),
):
    """Run both K-Means pattern discovery and Hybrid K-Means + Statistical Surge Detector."""
    verify_body_facility_access(request, principal, state.facility_id, resource_type="predictions")
    try:
        return await inference_executor.run_async(
            unsupervised_service.predict_all,
            state,
            operation_name="predict_unsupervised",
            request=request,
        )
    except InferenceTimeoutError:
        monitoring_service.record_inference_timeout("flow_pattern_model")
        monitoring_service.record_inference_timeout("high_demand_model")
        raise
    except (
        InferenceOverloadError,
        InferenceCancelledError,
        StructuredValidationError,
        ModelOutputValidationError,
        HTTPException,
    ):
        raise
    except Exception as e:
        logger.error(f"Error in unsupervised prediction: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=sanitize_error_message(f"Unsupervised model inference failed: {e}"),
        )


@router.post(
    "/patterns/flow",
    response_model=FlowPatternResponse,
    summary="Identify patient flow cluster and coordinates"
)
async def get_flow_pattern(
    state: HospitalState,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.FLOW_PATTERNS_VIEW, allow_internal_service=True)),
):
    """Run K-Means clustering and PCA projection."""
    verify_body_facility_access(request, principal, state.facility_id, resource_type="flow_patterns")
    try:
        return await inference_executor.run_async(
            unsupervised_service.predict_flow_pattern,
            state,
            operation_name="predict_flow_pattern",
            request=request,
        )
    except InferenceTimeoutError:
        monitoring_service.record_inference_timeout("flow_pattern_model")
        raise
    except (
        InferenceOverloadError,
        InferenceCancelledError,
        StructuredValidationError,
        ModelOutputValidationError,
        HTTPException,
    ):
        raise
    except Exception as e:
        logger.error(f"Error in flow pattern discovery: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=sanitize_error_message(f"Flow pattern discovery failed: {e}"),
        )


@router.get(
    "/surge/policy",
    summary="Return canonical backend surge detection thresholds and lifecycle policy"
)
async def get_surge_policy(
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.SURGE_VIEW, allow_internal_service=True)),
):
    """Single authoritative source of truth for surge thresholds across backend, chatbot, and frontend."""
    return {
        "model_name": "Hybrid K-Means and Statistical Surge Detector",
        "alert_states": ["NORMAL", "ELEVATED_RISK", "SURGE_DETECTED", "RECOVERY"],
        "thresholds": get_surge_policy_config(),
    }


@router.post(
    "/surge/detect",
    response_model=SurgeDetectionResponse,
    summary="Detect patient arrival surge / operational anomaly"
)
async def detect_surge(
    state: HospitalState,
    request: Request,
    track_state: bool = False,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.SURGE_VIEW, allow_internal_service=True)),
):
    """Run Hybrid K-Means and Statistical Surge Detection against operational baselines."""
    verify_body_facility_access(request, principal, state.facility_id, resource_type="surge_detection")
    try:
        return await inference_executor.run_async(
            lambda s: unsupervised_service.detect_surge(s, stateful=track_state),
            state,
            operation_name="detect_surge",
            request=request,
        )
    except InferenceTimeoutError:
        monitoring_service.record_inference_timeout("high_demand_model")
        raise
    except (
        InferenceOverloadError,
        InferenceCancelledError,
        StructuredValidationError,
        ModelOutputValidationError,
        HTTPException,
    ):
        raise
    except Exception as e:
        logger.error(f"Error in surge detection: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=sanitize_error_message(f"Surge detection failed: {e}"),
        )


@router.post(
    "/surge/acknowledge",
    summary="Acknowledge an active surge alert for an authorized facility"
)
async def acknowledge_surge_alert(
    payload: SurgeAcknowledgeRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.SURGE_ACKNOWLEDGE, allow_internal_service=False)),
):
    """Record a facility-scoped surge alert acknowledgement using trusted authenticated identity."""
    fac_id = verify_body_facility_access(request, principal, payload.facility_id, resource_type="surge_alert")
    assert principal.user is not None
    ack_time = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    auth_service.record_audit_event(
        event_type="SURGE_ALERT_ACKNOWLEDGED",
        resource_type="surge_alert",
        facility_id=fac_id,
        actor_user_id=principal.user.id,
        actor_email=principal.user.email,
        actor_role=principal.user.role,
        details=payload.notes or "Surge alert acknowledged by authorized clinical staff.",
        metadata={"severity": payload.severity},
    )
    outcome_metrics = None
    if payload.confirmed_surge is not None:
        outcome_metrics = monitoring_service.record_surge_outcome(
            actual_is_surge=bool(payload.confirmed_surge),
            predicted_is_surge=bool(payload.predicted_is_surge if payload.predicted_is_surge is not None else True),
            detection_delay_hours=payload.detection_delay_hours,
            facility_id=fac_id,
        )
    return {
        "acknowledged": True,
        "facility_id": fac_id,
        "acknowledged_by": principal.user.full_name,
        "acknowledged_by_user_id": principal.user.id,
        "acknowledged_at": ack_time,
        "notes": payload.notes,
        "surge_operational_metrics": outcome_metrics,
    }

