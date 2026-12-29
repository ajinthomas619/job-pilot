from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import JobSourceType


class SourceSubscriptionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_type: JobSourceType
    identifier: str = Field(min_length=1, max_length=200)
    query: str | None = Field(default=None, max_length=200)
    enabled: bool = True


class SourceSubscriptionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    source_type: JobSourceType
    identifier: str
    query: str | None
    enabled: bool
    last_synced_at: datetime | None
    last_job_count: int
    last_error: str | None
    created_at: datetime


class PipelineRunResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    discovered_count: int
    new_jobs_count: int
    matched_count: int
    drafted_count: int
    auto_submitted_count: int
    queued_for_review_count: int
