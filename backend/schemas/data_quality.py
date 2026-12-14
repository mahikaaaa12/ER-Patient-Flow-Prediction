from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field

DataQualityStatus = Literal[
    "complete",
    "partial",
    "missing_required",
    "insufficient_history",
    "unavailable",
]


class DataQualityReport(BaseModel):
    """Structured backend assessment of input completeness, history sufficiency, and estimation caveats."""

    status: DataQualityStatus = Field(
        default="complete",
        description="Authoritative data-quality state: complete | partial | missing_required | insufficient_history | unavailable",
    )
    missing_fields: List[str] = Field(default_factory=list)
    null_fields: List[str] = Field(default_factory=list)
    estimated_fields: List[str] = Field(default_factory=list)
    unavailable_signals: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    impact_explanation: Optional[str] = Field(
        default=None,
        description="Plain-language explanation of how missing or partial inputs affect this output",
    )
    history_status: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Exact observed vs required historical record counts when applicable",
    )
