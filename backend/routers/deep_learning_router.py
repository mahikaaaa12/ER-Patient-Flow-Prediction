import logging
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from ..auth.dependencies import (
    AuthenticatedPrincipal,
    require_facility_permission,
    require_permission,
    verify_body_facility_access,
)
from ..auth.rbac import Permission
from ..schemas.hospital_state import HospitalState
from ..schemas.deep_learning import ArrivalForecastResponse
from ..services.deep_learning_service import deep_learning_service
from ..services.inference_executor import (
    InferenceCancelledError,
    InferenceOverloadError,
    InferenceTimeoutError,
    inference_executor,
)
from ..services.monitoring_service import monitoring_service
from ..utils.validation import (
    ModelOutputValidationError,
    StructuredValidationError,
    sanitize_error_message,
    validate_coverage_level_param,
    validate_forecast_mode_param,
    validate_horizon_param,
)

logger = logging.getLogger("erflow.deep_learning_router")

router = APIRouter(
    prefix="/api",
    tags=["Deep Learning (LSTM)"],
    dependencies=[Depends(require_facility_permission(Permission.FORECAST_VIEW, allow_internal_service=True))],
)


@router.post(
    "/predict/deep-learning",
    response_model=ArrivalForecastResponse,
    summary="Multi-horizon patient arrival forecast (LSTM)"
)
async def predict_deep_learning(
    state: HospitalState,
    request: Request,
    horizon: str = Query("24h", description="Forecast horizon: 24h, 7d, 30d"),
    mode: str = Query("real", description="Execution mode: 'real' or 'demo'"),
    coverage_level: float = Query(0.90, description="Prediction interval coverage level: 0.80, 0.90, 0.95"),
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.FORECAST_VIEW, allow_internal_service=True)),
):
    """Run arrival forecast with calibrated split-conformal prediction intervals."""
    verify_body_facility_access(request, principal, state.facility_id, resource_type="forecast")
    try:
        valid_h = validate_horizon_param(horizon)
        valid_m = validate_forecast_mode_param(mode)
        valid_cov = validate_coverage_level_param(coverage_level)
        return await inference_executor.run_async(
            deep_learning_service.forecast_arrivals,
            state,
            horizon=valid_h,
            mode=valid_m,
            coverage_level=valid_cov,
            operation_name="predict_deep_learning",
            request=request,
        )
    except InferenceTimeoutError:
        monitoring_service.record_inference_timeout("patient_volume_model")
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
        logger.error(f"Error in deep learning forecast: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=sanitize_error_message(f"Deep learning forecast failed: {e}"),
        )


@router.get(
    "/predict/deep-learning",
    response_model=ArrivalForecastResponse,
    summary="Get multi-horizon patient arrival forecast (LSTM)"
)
async def get_predict_deep_learning(
    request: Request,
    horizon: str = Query("24h", description="Forecast horizon: 24h, 7d, 30d"),
    mode: str = Query("real", description="Execution mode: 'real' or 'demo'"),
    coverage_level: float = Query(0.90, description="Prediction interval coverage level: 0.80, 0.90, 0.95"),
    facility_id: Optional[str] = Query(None, max_length=64, description="Optional target facility identifier"),
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.FORECAST_VIEW, allow_internal_service=True)),
):
    """GET endpoint for multi-horizon arrival forecast."""
    verify_body_facility_access(request, principal, facility_id, resource_type="forecast")
    try:
        valid_h = validate_horizon_param(horizon)
        valid_m = validate_forecast_mode_param(mode)
        valid_cov = validate_coverage_level_param(coverage_level)
        state = HospitalState(facility_id=facility_id)
        return await inference_executor.run_async(
            deep_learning_service.forecast_arrivals,
            state,
            horizon=valid_h,
            mode=valid_m,
            coverage_level=valid_cov,
            operation_name="get_predict_deep_learning",
            request=request,
        )
    except InferenceTimeoutError:
        monitoring_service.record_inference_timeout("patient_volume_model")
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
        logger.error(f"Error in GET deep learning forecast: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=sanitize_error_message(f"Deep learning forecast failed: {e}"),
        )


@router.post(
    "/forecast/arrivals",
    response_model=ArrivalForecastResponse,
    summary="Alias for arrival forecast"
)
async def forecast_arrivals(
    state: HospitalState,
    request: Request,
    horizon: str = Query("24h", description="Forecast horizon: 24h, 7d, 30d"),
    mode: str = Query("real", description="Execution mode: 'real' or 'demo'"),
    coverage_level: float = Query(0.90, description="Prediction interval coverage level: 0.80, 0.90, 0.95"),
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.FORECAST_VIEW, allow_internal_service=True)),
):
    """Alias route for patient arrival forecasting."""
    verify_body_facility_access(request, principal, state.facility_id, resource_type="forecast")
    try:
        valid_h = validate_horizon_param(horizon)
        valid_m = validate_forecast_mode_param(mode)
        valid_cov = validate_coverage_level_param(coverage_level)
        return await inference_executor.run_async(
            deep_learning_service.forecast_arrivals,
            state,
            horizon=valid_h,
            mode=valid_m,
            coverage_level=valid_cov,
            operation_name="forecast_arrivals",
            request=request,
        )
    except InferenceTimeoutError:
        monitoring_service.record_inference_timeout("patient_volume_model")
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
        logger.error(f"Error in forecast arrivals: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=sanitize_error_message(f"Arrival forecast failed: {e}"),
        )


@router.get(
    "/forecast/arrivals",
    response_model=ArrivalForecastResponse,
    summary="Alias GET endpoint for arrival forecast"
)
async def get_forecast_arrivals(
    request: Request,
    horizon: str = Query("24h", description="Forecast horizon: 24h, 7d, 30d"),
    mode: str = Query("real", description="Execution mode: 'real' or 'demo'"),
    coverage_level: float = Query(0.90, description="Prediction interval coverage level: 0.80, 0.90, 0.95"),
    facility_id: Optional[str] = Query(None, max_length=64, description="Optional target facility identifier"),
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.FORECAST_VIEW, allow_internal_service=True)),
):
    """GET alias route for patient arrival forecasting."""
    verify_body_facility_access(request, principal, facility_id, resource_type="forecast")
    try:
        valid_h = validate_horizon_param(horizon)
        valid_m = validate_forecast_mode_param(mode)
        valid_cov = validate_coverage_level_param(coverage_level)
        state = HospitalState(facility_id=facility_id)
        return await inference_executor.run_async(
            deep_learning_service.forecast_arrivals,
            state,
            horizon=valid_h,
            mode=valid_m,
            coverage_level=valid_cov,
            operation_name="get_forecast_arrivals",
            request=request,
        )
    except InferenceTimeoutError:
        monitoring_service.record_inference_timeout("patient_volume_model")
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
        logger.error(f"Error in GET forecast arrivals: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=sanitize_error_message(f"Arrival forecast failed: {e}"),
        )
