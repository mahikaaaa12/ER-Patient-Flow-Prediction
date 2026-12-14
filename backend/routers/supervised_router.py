import logging
from fastapi import APIRouter, Depends, HTTPException, Request, status
from ..auth.dependencies import (
    AuthenticatedPrincipal,
    require_facility_permission,
    require_permission,
    verify_body_facility_access,
)
from ..auth.rbac import Permission
from ..schemas.hospital_state import HospitalState
from ..schemas.supervised import (
    WaitingTimeResponse,
    CrowdingRiskResponse,
    SupervisedPredictionResponse,
)
from ..services.inference_executor import (
    InferenceCancelledError,
    InferenceOverloadError,
    InferenceTimeoutError,
    inference_executor,
)
from ..services.monitoring_service import monitoring_service
from ..services.supervised_service import supervised_service
from ..utils.validation import ModelOutputValidationError, StructuredValidationError, sanitize_error_message

logger = logging.getLogger("erflow.supervised_router")

router = APIRouter(
    prefix="/api",
    tags=["Supervised Learning"],
    dependencies=[Depends(require_facility_permission(Permission.PREDICTIONS_READ, allow_internal_service=True))],
)


@router.post(
    "/predict/supervised",
    response_model=SupervisedPredictionResponse,
    summary="Predict both waiting time and crowding risk"
)
async def predict_supervised(
    state: HospitalState,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.PREDICTIONS_READ, allow_internal_service=True)),
):
    """Run both XGBoost Regressor and Classifier on the provided hospital state."""
    verify_body_facility_access(request, principal, state.facility_id, resource_type="predictions")
    try:
        return await inference_executor.run_async(
            supervised_service.predict_all,
            state,
            operation_name="predict_supervised",
            request=request,
        )
    except InferenceTimeoutError:
        monitoring_service.record_inference_timeout("waiting_time_model")
        monitoring_service.record_inference_timeout("crowding_model")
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
        logger.error(f"Error in supervised prediction: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=sanitize_error_message(f"Supervised model inference failed: {e}"),
        )


@router.post(
    "/predict/waiting-time",
    response_model=WaitingTimeResponse,
    summary="Predict waiting time in minutes"
)
async def predict_waiting_time(
    state: HospitalState,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.PREDICTIONS_READ, allow_internal_service=True)),
):
    """Run XGBoost Regressor to predict waiting time."""
    verify_body_facility_access(request, principal, state.facility_id, resource_type="predictions")
    try:
        return await inference_executor.run_async(
            supervised_service.predict_waiting_time,
            state,
            operation_name="predict_waiting_time",
            request=request,
        )
    except InferenceTimeoutError:
        monitoring_service.record_inference_timeout("waiting_time_model")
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
        logger.error(f"Error in waiting time prediction: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=sanitize_error_message(f"Waiting time prediction failed: {e}"),
        )


@router.post(
    "/predict/crowding-risk",
    response_model=CrowdingRiskResponse,
    summary="Predict emergency department crowding risk"
)
async def predict_crowding_risk(
    state: HospitalState,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.PREDICTIONS_READ, allow_internal_service=True)),
):
    """Run XGBoost Classifier to predict multi-class crowding level."""
    verify_body_facility_access(request, principal, state.facility_id, resource_type="predictions")
    try:
        return await inference_executor.run_async(
            supervised_service.predict_crowding_risk,
            state,
            operation_name="predict_crowding_risk",
            request=request,
        )
    except InferenceTimeoutError:
        monitoring_service.record_inference_timeout("crowding_model")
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
        logger.error(f"Error in crowding risk prediction: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=sanitize_error_message(f"Crowding risk prediction failed: {e}"),
        )

