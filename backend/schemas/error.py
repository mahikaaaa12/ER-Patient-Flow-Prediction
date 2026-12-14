"""Standardized Pydantic error response schemas shared across ERFlow API endpoints."""

from __future__ import annotations

from typing import List, Optional
from pydantic import BaseModel, Field


class ErrorDetailItem(BaseModel):
    """Field-level or cause-level detail inside an API error payload."""

    code: str = Field(..., description="Machine-readable error code for this detail item.")
    error_code: str = Field(..., description="Legacy-compatible error code alias.")
    field: str = Field(..., description="Target field or component identifier.")
    message: str = Field(..., description="Sanitized, human-readable explanation.")


class StandardErrorObject(BaseModel):
    """Canonical error body embedded under `{success: false, error: ...}`."""

    code: str = Field(..., description="Machine-readable top-level error code.")
    message: str = Field(..., description="Sanitized summary message safe for end users.")
    details: List[ErrorDetailItem] = Field(default_factory=list)
    request_id: str = Field(..., description="End-to-end request correlation identifier.")
    status: int = Field(..., description="HTTP status code.")
    field: Optional[str] = Field(default=None, description="Primary field associated with error.")


class StandardErrorResponse(BaseModel):
    """Canonical API error envelope returned by both ERFlow ML Backend and Chatbot APIs."""

    success: bool = Field(default=False, description="Always false for error responses.")
    error: StandardErrorObject
    error_code: str = Field(..., description="Backward-compatible top-level error code.")
    field: str = Field(..., description="Backward-compatible primary error field.")
    message: str = Field(..., description="Backward-compatible summary message.")
    detail: str = Field(..., description="Backward-compatible FastAPI detail string.")
    http_status: int = Field(..., description="HTTP status code.")
    request_id: str = Field(..., description="End-to-end request correlation identifier.")
    errors: List[ErrorDetailItem] = Field(default_factory=list)
