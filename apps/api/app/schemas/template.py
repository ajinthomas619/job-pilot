from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class EmailTemplateCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    subject_template: str = Field(min_length=1, max_length=300)
    body_template: str = Field(min_length=1)
    is_default: bool = False


class EmailTemplateUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    subject_template: str | None = Field(default=None, min_length=1, max_length=300)
    body_template: str | None = Field(default=None, min_length=1)
    is_default: bool | None = None


class EmailTemplateRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    name: str
    subject_template: str
    body_template: str
    is_default: bool
    created_at: datetime
    updated_at: datetime


class PresetEmailTemplateRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    name: str
    category: str
    description: str
    subject_template: str
    body_template: str


class DraftEmailRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_id: str | None = None
    auto_pick_template: bool = False


class DraftEmailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    application_id: str
    subject: str
    body: str
    status: str
    missing_fields: list[str]
    selected_template_id: str | None = None
    selected_template_name: str | None = None
    selection_reason: str | None = None


class SendEmailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    application_id: str
    status: str
    recipient: str
    dry_run: bool
    message: str
