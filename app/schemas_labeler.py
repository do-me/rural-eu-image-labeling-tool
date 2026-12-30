"""Pydantic request schemas for public labeler session and annotation routes."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, SecretStr


class SessionLookupRequest(BaseModel):
    password: SecretStr = Field(..., max_length=256)
    campaign_id: str = Field(..., min_length=1, max_length=64)
    labeler_name: str = Field(..., min_length=1, max_length=64)


class SessionStartRequest(SessionLookupRequest):
    mode: str = Field("continue", pattern="^(continue|fresh)$")
    session_id: str | None = Field(default=None, max_length=64)
    requested_count: int | None = Field(default=None, ge=1, le=100_000)
    all_remaining: bool = False
    invite_code: str = Field(default="", max_length=128)


class SessionAllocateRequest(BaseModel):
    count: int | None = Field(default=None, ge=1, le=100_000)
    all_remaining: bool = False


class AnnotationSaveRequest(BaseModel):
    session_id: str = Field(..., min_length=8, max_length=64)
    image_id: str = Field(..., min_length=1, max_length=128)
    client_request_id: str | None = Field(default=None, max_length=128)
    status: str = Field(default="submitted", pattern="^(draft|submitted)$")
    stage0_usability: str = Field(default="", max_length=64)
    stage0_viewpoint: str | None = Field(default=None, max_length=64)
    labels: dict[str, Any] = Field(default_factory=dict)
    dominant_code: str | None = Field(default=None, max_length=32)
    flagged_uncertain: bool = False
    unmapped_feature: bool = False
    historic_or_archival_photo: bool = False
    notes: str = Field(default="", max_length=600)
    dominant_tie: bool = False
    base_revision: int = Field(default=0, ge=0)
    elapsed_ms: int = Field(default=0, ge=0)
