from typing import List, Dict, Any, Optional
from pydantic import BaseModel, Field, model_validator
from .data_quality import DataQualityReport
from .hospital_state import HospitalState
from .supervised import WaitingTimeResponse, CrowdingRiskResponse
from .unsupervised import FlowPatternResponse, SurgeDetectionResponse
from .deep_learning import ArrivalForecastResponse


class AssistantQueryRequest(BaseModel):
    question: str = Field(..., min_length=1, description="Natural-language operational question")
    hospital_state: Optional[Dict[str, Any]] = None

    @model_validator(mode="after")
    def _validate_question_and_state(self) -> "AssistantQueryRequest":
        if not self.question.strip():
            raise ValueError("question cannot be blank.")
        if self.hospital_state is not None:
            HospitalState(**self.hospital_state)
        return self


class AssistantInsightItem(BaseModel):
    label: str
    value: str
    icon: str
    tone: str


class AssistantQueryResponse(BaseModel):
    text: str
    insights: List[AssistantInsightItem]


class DashboardOverviewResponse(BaseModel):
    forecast: Optional[ArrivalForecastResponse] = None
    waiting_time: Optional[WaitingTimeResponse] = None
    crowding_risk: Optional[CrowdingRiskResponse] = None
    flow_pattern: Optional[FlowPatternResponse] = None
    surge_detection: Optional[SurgeDetectionResponse] = None
    ai_summary_text: str = ""
    request_id: Optional[str] = Field(None, description="Unique trace ID for inference request observability")
    execution_time_ms: Optional[float] = Field(None, description="Total backend inference time in milliseconds")
    engine_status: Optional[Dict[str, str]] = Field(None, description="Status for each of the 5 prediction engines")
    mode: str = Field(default="REAL", description="Operating mode ('REAL' or 'DEMO')")
    generated_at: Optional[str] = Field(None, description="UTC ISO-8601 timestamp when overview was generated")
    observation_timestamp: Optional[str] = Field(None, description="ISO-8601 observation snapshot timestamp when available")
    forecast_target_timestamp: Optional[str] = Field(None, description="ISO-8601 forecast horizon target timestamp when available")
    freshness_thresholds: Optional[Dict[str, int]] = Field(None, description="Backend-configured staleness thresholds in seconds")
    model_versions: Optional[Dict[str, str]] = Field(None, description="Manifest model versions used per engine")
    validation_statuses: Optional[Dict[str, Optional[str]]] = Field(None, description="Validation status per engine")
    data_quality: Optional[DataQualityReport] = Field(None, description="Consolidated overview data-quality summary across engines")

