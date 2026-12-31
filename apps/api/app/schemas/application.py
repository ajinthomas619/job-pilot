from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import (
    ApplyMethod,
    LogLevel,
    PipelineStatus,
    SubmitAttemptResolution,
)
from app.schemas.job import JobPostingRead


class PreparedAnswerItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    value: str


class ApplicationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    job_id: str
    resume_version_id: str | None
    status: PipelineStatus
    apply_method: ApplyMethod
    match_score: float | None
    filter_passed: bool
    filter_reasons: list[str]
    llm_rank_score: float | None
    llm_rank_reason: str | None
    prepared_answers: list[PreparedAnswerItem]
    missing_fields: list[str]
    idempotency_key: str
    submit_attempted: bool = False
    submit_attempted_at: datetime | None = None
    submitted_at: datetime | None
    follow_up_at: datetime | None
    notes: str
    created_at: datetime
    updated_at: datetime
    job: JobPostingRead | None = None


class ApplicationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: PipelineStatus | None = None
    notes: str | None = None
    follow_up_at: datetime | None = None


class ApplicationLogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    application_id: str
    level: LogLevel
    event: str
    detail: str
    created_at: datetime


class RunMatchingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_score: float = Field(default=0.45, ge=0.0, le=1.0)


class RunMatchingResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evaluated_count: int
    matched_count: int
    filtered_out_count: int


class DashboardSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_jobs: int
    review_queue_count: int
    needs_input_count: int
    needs_verification_count: int = 0
    submitted_count: int
    failed_count: int
    follow_ups_due_count: int


class SubmitAttemptResolutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resolution: SubmitAttemptResolution


class FormFillResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    application_id: str
    status: PipelineStatus
    dry_run: bool
    filled_fields: list[str]
    missing_fields: list[str]
    message: str
    captcha_session_id: str | None = None
