from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

ALLOWED_INTERACTION_KEYS: frozenset[str] = frozenset(
    {
        "Tab",
        "Enter",
        "Space",
        "Escape",
        "Backspace",
        "ArrowUp",
        "ArrowDown",
        "ArrowLeft",
        "ArrowRight",
    }
)


class AutomationSessionState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    WAITING_FOR_CAPTCHA = "waiting_for_captcha"
    VERIFYING = "verifying"
    RESUMING = "resuming"
    COMPLETED = "completed"
    FAILED = "failed"
    EXPIRED = "expired"
    INTERRUPTED = "interrupted"


TERMINAL_SESSION_STATES: frozenset[AutomationSessionState] = frozenset(
    {
        AutomationSessionState.COMPLETED,
        AutomationSessionState.FAILED,
        AutomationSessionState.EXPIRED,
        AutomationSessionState.INTERRUPTED,
    }
)

ACTIVE_SESSION_STATES: frozenset[AutomationSessionState] = frozenset(
    set(AutomationSessionState) - TERMINAL_SESSION_STATES
)


class CaptchaProvider(StrEnum):
    NONE = "none"
    RECAPTCHA = "recaptcha"
    HCAPTCHA = "hcaptcha"
    TURNSTILE = "turnstile"
    UNKNOWN = "unknown"


class CaptchaInteractionAction(StrEnum):
    CLICK = "click"
    TYPE_TEXT = "type_text"
    PRESS_KEY = "press_key"
    SCROLL = "scroll"


class AutomationSessionRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    application_id: str
    user_id: str
    state: AutomationSessionState
    version: int
    provider: CaptchaProvider
    stage: str
    target_url: str
    dry_run: bool
    filled_fields: list[str]
    screenshot_available: bool
    verification_attempts: int
    failure_category: str | None
    detected_at: datetime
    expires_at: datetime
    verified_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    remaining_seconds: float
    waiting_duration_seconds: float | None


class CaptchaInteractionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: CaptchaInteractionAction
    x: float | None = Field(default=None, ge=0, le=20000)
    y: float | None = Field(default=None, ge=0, le=20000)
    text: str | None = Field(default=None, min_length=1, max_length=200)
    key: str | None = Field(default=None, min_length=1, max_length=32)
    delta_x: float | None = Field(default=None, ge=-600, le=600)
    delta_y: float | None = Field(default=None, ge=-1200, le=1200)

    @model_validator(mode="after")
    def validate_action_fields(self) -> "CaptchaInteractionRequest":
        if self.action == CaptchaInteractionAction.CLICK:
            if self.x is None or self.y is None:
                raise ValueError("click requires both x and y coordinates")
        elif self.action == CaptchaInteractionAction.TYPE_TEXT:
            if self.text is None or "\x00" in self.text:
                raise ValueError("type_text requires non-empty text without null bytes")
        elif (
            self.action == CaptchaInteractionAction.PRESS_KEY
            and self.key not in ALLOWED_INTERACTION_KEYS
        ):
            raise ValueError("key is not in the allowed key whitelist")
        return self


class CaptchaInteractionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session: AutomationSessionRead
    dispatched: bool = True


class CaptchaMessageResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session: AutomationSessionRead


class _WsCommandBase(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CaptchaWsPing(_WsCommandBase):
    type: Literal["ping"]


class CaptchaWsVerify(_WsCommandBase):
    type: Literal["verify"]


class CaptchaWsCancel(_WsCommandBase):
    type: Literal["cancel"]


class CaptchaWsClick(_WsCommandBase):
    type: Literal["click"]
    x: float = Field(ge=0, le=20000)
    y: float = Field(ge=0, le=20000)


class CaptchaWsTypeText(_WsCommandBase):
    type: Literal["type_text"]
    text: str = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def reject_null_bytes(self) -> "CaptchaWsTypeText":
        if "\x00" in self.text:
            raise ValueError("text must not contain null bytes")
        return self


class CaptchaWsPressKey(_WsCommandBase):
    type: Literal["press_key"]
    key: str

    @model_validator(mode="after")
    def validate_key(self) -> "CaptchaWsPressKey":
        if self.key not in ALLOWED_INTERACTION_KEYS:
            raise ValueError("key is not in the allowed key whitelist")
        return self


class CaptchaWsScroll(_WsCommandBase):
    type: Literal["scroll"]
    delta_x: float = Field(default=0.0, ge=-600, le=600)
    delta_y: float = Field(default=0.0, ge=-1200, le=1200)


CaptchaWsCommand = Annotated[
    CaptchaWsPing
    | CaptchaWsVerify
    | CaptchaWsCancel
    | CaptchaWsClick
    | CaptchaWsTypeText
    | CaptchaWsPressKey
    | CaptchaWsScroll,
    Field(discriminator="type"),
]

captcha_ws_command_adapter: TypeAdapter[
    CaptchaWsPing
    | CaptchaWsVerify
    | CaptchaWsCancel
    | CaptchaWsClick
    | CaptchaWsTypeText
    | CaptchaWsPressKey
    | CaptchaWsScroll
] = TypeAdapter(CaptchaWsCommand)


def ws_command_to_interaction(
    command: (
        CaptchaWsClick | CaptchaWsTypeText | CaptchaWsPressKey | CaptchaWsScroll
    ),
) -> CaptchaInteractionRequest:
    if isinstance(command, CaptchaWsClick):
        return CaptchaInteractionRequest(action=CaptchaInteractionAction.CLICK, x=command.x, y=command.y)
    if isinstance(command, CaptchaWsTypeText):
        return CaptchaInteractionRequest(action=CaptchaInteractionAction.TYPE_TEXT, text=command.text)
    if isinstance(command, CaptchaWsPressKey):
        return CaptchaInteractionRequest(action=CaptchaInteractionAction.PRESS_KEY, key=command.key)
    return CaptchaInteractionRequest(
        action=CaptchaInteractionAction.SCROLL,
        delta_x=command.delta_x,
        delta_y=command.delta_y,
    )
