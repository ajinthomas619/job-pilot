from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator


class WorkAuthorizationItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    country: str = Field(min_length=1, max_length=100)
    status: str = Field(min_length=1, max_length=100)


class SkillExperienceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    years: float = Field(ge=0.0, le=60.0)


class WorkExperienceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company: str = Field(min_length=1, max_length=150)
    role: str = Field(min_length=1, max_length=150)
    start_date: str = Field(default="", max_length=40)
    end_date: str = Field(default="", max_length=40)
    location: str = Field(default="", max_length=120)
    highlights: str = Field(default="", max_length=1500)


class EducationItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    institution: str = Field(min_length=1, max_length=200)
    degree: str = Field(min_length=1, max_length=150)
    field_of_study: str = Field(default="", max_length=150)
    start_year: int | None = Field(default=None, ge=1950, le=2100)
    end_year: int | None = Field(default=None, ge=1950, le=2100)
    grade: str = Field(default="", max_length=50)


class ProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(max_length=200)
    headline: str = Field(default="", max_length=200)
    years_of_experience: float | None = Field(default=None, ge=0.0, le=60.0)
    avatar_data_url: str | None = Field(default=None, max_length=400_000)
    email: str = Field(max_length=320)
    phone: str = Field(default="", max_length=50)
    location: str = Field(default="", max_length=200)
    target_regions: list[str] = Field(default_factory=list)
    remote_only: bool = False
    relocation_ok: bool = True
    github_url: str | None = Field(default=None, max_length=500)
    linkedin_url: str | None = Field(default=None, max_length=500)
    portfolio_url: str | None = Field(default=None, max_length=500)
    notice_period_days: int | None = Field(default=None, ge=0, le=365)
    current_salary: int | None = Field(default=None, ge=0)
    expected_salary_min: int | None = Field(default=None, ge=0)
    expected_salary_max: int | None = Field(default=None, ge=0)
    salary_currency: str = Field(default="USD", min_length=3, max_length=10)
    work_authorizations: list[WorkAuthorizationItem] = Field(default_factory=list)
    skills: list[SkillExperienceItem] = Field(default_factory=list)
    work_experiences: list[WorkExperienceItem] = Field(default_factory=list)
    educations: list[EducationItem] = Field(default_factory=list)
    summary: str = ""

    @model_validator(mode="after")
    def validate_salary_range(self) -> "ProfileUpdate":
        if (
            self.expected_salary_min is not None
            and self.expected_salary_max is not None
            and self.expected_salary_min > self.expected_salary_max
        ):
            raise ValueError("expected_salary_min cannot exceed expected_salary_max")
        if self.avatar_data_url is not None and not self.avatar_data_url.startswith(
            ("data:image/png;base64,", "data:image/jpeg;base64,", "data:image/webp;base64,")
        ):
            raise ValueError("avatar_data_url must be a base64 PNG, JPEG, or WebP data URL")
        return self


class ProfileRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    full_name: str
    headline: str
    years_of_experience: float | None
    avatar_data_url: str | None
    email: str
    phone: str
    location: str
    target_regions: list[str]
    remote_only: bool
    relocation_ok: bool
    github_url: str | None
    linkedin_url: str | None
    portfolio_url: str | None
    notice_period_days: int | None
    current_salary: int | None
    expected_salary_min: int | None
    expected_salary_max: int | None
    salary_currency: str
    work_authorizations: list[WorkAuthorizationItem]
    skills: list[SkillExperienceItem]
    work_experiences: list[WorkExperienceItem]
    educations: list[EducationItem]
    summary: str
    updated_at: datetime


class ResumeVersionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    profile_id: str
    label: str
    file_key: str
    file_name: str
    content_type: str
    extracted_text: str
    is_default: bool
    created_at: datetime


class ResumeVersionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str | None = Field(default=None, min_length=1, max_length=120)
    is_default: bool | None = None


class CertificateCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    issuer: str = Field(min_length=1, max_length=200)
    issued_year: int | None = Field(default=None, ge=1950, le=2100)
    credential_url: str | None = Field(default=None, max_length=500)


class CertificateUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    issuer: str | None = Field(default=None, min_length=1, max_length=200)
    issued_year: int | None = Field(default=None, ge=1950, le=2100)
    credential_url: str | None = Field(default=None, max_length=500)


class CertificateRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    profile_id: str
    name: str
    issuer: str
    issued_year: int | None
    credential_url: str | None
    file_key: str | None
    created_at: datetime


class ScreeningAnswerCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_key: str = Field(min_length=1, max_length=120)
    question_label: str = Field(min_length=1, max_length=500)
    answer_text: str = Field(min_length=1)


class ScreeningAnswerUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_key: str | None = Field(default=None, min_length=1, max_length=120)
    question_label: str | None = Field(default=None, min_length=1, max_length=500)
    answer_text: str | None = Field(default=None, min_length=1)


class ScreeningAnswerRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    profile_id: str
    question_key: str
    question_label: str
    answer_text: str
    created_at: datetime
