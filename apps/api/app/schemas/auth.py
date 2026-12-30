from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from app.core.constants import TokenType
from app.schemas.common import RoleCategory, RoleDomain


class UserRole(StrEnum):
    USER = "user"
    ADMIN = "admin"


class AuthRegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=128)


class AuthLoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=128)


class AuthRefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    refresh_token: str = Field(min_length=16)


class AuthTokenResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    access_token: str
    refresh_token: str
    token_type: str = TokenType.BEARER.value
    expires_in_seconds: int
    user_id: str
    email: str
    role: UserRole = UserRole.USER


class UserSettingsRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    role: UserRole
    auto_apply_enabled: bool
    daily_apply_limit: int
    auto_apply_role_domains: list[RoleDomain]
    auto_apply_role_categories: list[RoleCategory]


class UserSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    auto_apply_enabled: bool | None = None
    daily_apply_limit: int | None = Field(default=None, ge=1, le=100)
    auto_apply_role_domains: list[RoleDomain] | None = None
    auto_apply_role_categories: list[RoleCategory] | None = None


class UserRoleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: UserRole


class AutoApplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_score: float = Field(default=0.7, ge=0.0, le=1.0)


class AutoApplyResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    checked_count: int
    submitted_count: int
    queued_for_review_count: int
    skipped_reasons: list[str]


class GoogleOAuthStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    configured: bool
    connected: bool
    gmail_email: str | None = None


class GoogleOAuthAuthorizeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    authorize_url: str
