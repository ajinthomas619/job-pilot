from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.common import ApplyMethod, JobSourceType, RemoteType, RoleCategory, RoleDomain


class JobPostingRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    source: JobSourceType
    external_id: str
    title: str
    company: str
    location: str
    remote_type: RemoteType
    role_domain: RoleDomain = RoleDomain.OTHER
    role_category: RoleCategory = RoleCategory.OTHER
    country: str | None
    url: str
    apply_url: str | None
    apply_email: str | None
    apply_method: ApplyMethod
    description: str
    salary_min: int | None
    salary_max: int | None
    salary_currency: str | None
    scam_flags: list[str]
    created_at: datetime


class SyncSourcesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    greenhouse_boards: list[str] = Field(default_factory=list)
    lever_sites: list[str] = Field(default_factory=list)
    ashby_boards: list[str] = Field(default_factory=list)
    adzuna_country: str | None = Field(default=None, min_length=2, max_length=5)
    adzuna_query: str | None = Field(default=None, max_length=120)
    remotive_search: str | None = Field(default=None, max_length=120)
    remotive_limit: int = Field(default=20, ge=1, le=100)


class SyncSourcesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    discovered_count: int
    new_jobs_count: int
    sources_synced: list[JobSourceType]


class PasteJobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, max_length=300)
    company: str | None = Field(default=None, max_length=200)
    url: str | None = Field(default=None, max_length=1000)
    raw_text: str = Field(default="")

    @model_validator(mode="after")
    def validate_has_url_or_text(self) -> "PasteJobRequest":
        if not self.raw_text.strip() and not (self.url and self.url.strip()):
            raise ValueError("Provide either raw_text or url")
        return self


class ImapConfigCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = Field(min_length=1, max_length=255)
    port: int = Field(default=993, ge=1, le=65535)
    username: str = Field(min_length=1, max_length=320)
    password: str = Field(min_length=1)
    folder: str = Field(default="INBOX", min_length=1, max_length=120)


class ImapConfigRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    host: str
    port: int
    username: str
    folder: str
    enabled: bool
    created_at: datetime
