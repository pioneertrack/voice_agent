"""API request and response models."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.schemas.enums import (
    AvailabilityStatus,
    CallStatus,
    CampaignStatus,
    JobAcceptance,
    Outcome,
)


class HealthResponse(BaseModel):
    status: str
    demo_mode: bool
    real_calls_armed: bool
    sheets: str
    vapi_configured: bool
    problems: list[str]


class TechnicianOut(BaseModel):
    technician_id: str
    name: str
    phone_masked: str
    email: str | None = None
    preferred_language: str | None = None
    availability_status: str
    available_date: str | None = None
    available_time_window: str | None = None
    job_acceptance: str
    call_status: str
    call_attempt_count: int
    last_call_at: datetime | None = None
    next_follow_up_at: datetime | None = None
    call_summary: str | None = None
    manual_review_required: bool
    last_error: str | None = None
    sheets_sync_status: str
    is_synthetic: bool
    updated_at: datetime
    latest_result_id: str | None = None


class CampaignCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    technician_ids: list[str] | None = None
    company_name: str | None = None
    job_description: str | None = None
    proposed_date: str | None = None
    proposed_time_window: str | None = None
    simulate: bool | None = None
    max_attempts: int | None = Field(default=None, ge=1, le=5)
    cooldown_seconds: int | None = Field(default=None, ge=0, le=86400)
    concurrency_limit: int | None = Field(default=None, ge=1, le=10)


class CampaignOut(BaseModel):
    id: str
    name: str
    status: CampaignStatus
    simulated: bool
    company_name: str
    job_description: str
    proposed_date: str
    proposed_time_window: str
    max_attempts: int
    cooldown_seconds: int
    concurrency_limit: int
    technician_ids: list[str]
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    last_error: str | None = None
    counts: dict[str, int] = Field(default_factory=dict)


class CampaignStart(BaseModel):
    confirm_real_calls: bool = False


class CampaignStartResult(BaseModel):
    campaign_id: str
    status: str
    simulated: bool
    dispatched: int
    failed: int
    pending: int


class ResultOut(BaseModel):
    id: str
    call_id: str
    technician_id: str
    outcome: Outcome
    availability_status: AvailabilityStatus
    available_date: str | None = None
    available_time_window: str | None = None
    job_acceptance: JobAcceptance
    callback_requested: bool
    callback_time: datetime | None = None
    summary: str
    evidence_excerpt: str | None = None
    manual_review_required: bool
    review_reason: str | None = None
    review_status: str
    sheets_sync_status: str
    sheets_sync_error: str | None = None
    is_simulated: bool
    updated_at: datetime


class CallOut(BaseModel):
    id: str
    campaign_id: str
    technician_id: str
    technician_name: str | None = None
    provider: str
    provider_call_id: str | None = None
    status: CallStatus
    attempt_number: int
    is_simulated: bool
    ended_reason: str | None = None
    duration_seconds: int | None = None
    error: str | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    created_at: datetime
    result: ResultOut | None = None


class ReviewRequest(BaseModel):
    decision: str = Field(pattern="^(approve|correct)$")
    availability_status: AvailabilityStatus | None = None
    available_date: str | None = None
    available_time_window: str | None = None
    job_acceptance: JobAcceptance | None = None
    callback_requested: bool | None = None
    callback_time: datetime | None = None
    note: str | None = Field(default=None, max_length=500)


class RetryResult(BaseModel):
    call_id: str
    previous_call_id: str
    attempt_number: int
    status: str
    simulated: bool


class DashboardResponse(BaseModel):
    mode: dict
    totals: dict[str, int]
    technicians: list[TechnicianOut]
    activity: list[CallOut]
    campaigns: list[CampaignOut]
    sync_failures: list[dict]


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict = Field(default_factory=dict)


class ErrorResponse(BaseModel):
    error: ErrorBody
