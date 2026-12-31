import asyncio
import base64
import contextlib
import json
import logging
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from playwright.async_api import Error as PlaywrightError
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.apply.captcha import (
    BrowserDisconnectedError,
    CaptchaCapacityError,
    CaptchaDetectionError,
    CaptchaError,
    CaptchaInteractionError,
    CaptchaInteractionValidationError,
    CaptchaRateLimitError,
    CaptchaRelayError,
    InvalidStateTransitionError,
    redact_urls,
)
from app.core.auth import (
    Permission,
    decode_access_token,
    has_permission,
    require_permission,
)
from app.core.config import get_settings
from app.core.db import get_db
from app.core.storage import S3Storage, get_storage
from app.models.profile import Profile
from app.models.user import User
from app.schemas.automation import (
    TERMINAL_SESSION_STATES,
    AutomationSessionRead,
    AutomationSessionState,
    CaptchaInteractionRequest,
    CaptchaInteractionResponse,
    CaptchaMessageResponse,
    CaptchaWsCancel,
    CaptchaWsPing,
    CaptchaWsVerify,
    captcha_ws_command_adapter,
    ws_command_to_interaction,
)
from app.services.captcha import (
    AutomationSessionNotFoundError,
    get_captcha_orchestrator,
    to_session_read,
)
from app.services.captcha_runtime import get_captcha_runtime

logger = logging.getLogger(__name__)

router = APIRouter(tags=["automation"])

MAX_WS_MESSAGE_BYTES = 8192


def _get_bind(db: AsyncSession) -> AsyncEngine:
    bind = db.bind
    if isinstance(bind, AsyncEngine):
        return bind
    raise HTTPException(status_code=503, detail="Database engine unavailable")


def _http_error_from_domain(exc: CaptchaError) -> HTTPException:
    if isinstance(exc, AutomationSessionNotFoundError):
        return HTTPException(status_code=404, detail="Automation session not found")
    if isinstance(exc, CaptchaRateLimitError):
        return HTTPException(
            status_code=429,
            detail="Rate limit exceeded; retry shortly",
            headers={"Retry-After": f"{max(0.1, exc.retry_after_seconds):.2f}"},
        )
    if isinstance(exc, CaptchaInteractionValidationError):
        return HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, InvalidStateTransitionError):
        return HTTPException(status_code=409, detail=redact_urls(str(exc), 240))
    if isinstance(exc, BrowserDisconnectedError):
        return HTTPException(
            status_code=409, detail="Browser session disconnected; start a new form run"
        )
    if isinstance(exc, CaptchaRelayError):
        return HTTPException(
            status_code=503,
            detail="Browser session owner is unreachable; retry shortly",
            headers={"Retry-After": "2"},
        )
    if isinstance(exc, CaptchaCapacityError):
        return HTTPException(
            status_code=503,
            detail="CAPTCHA session capacity reached",
            headers={"Retry-After": "10"},
        )
    if isinstance(exc, CaptchaInteractionError):
        return HTTPException(status_code=400, detail=redact_urls(str(exc), 200))
    if isinstance(exc, CaptchaDetectionError):
        return HTTPException(status_code=502, detail="Browser inspection temporarily unavailable")
    return HTTPException(status_code=400, detail="CAPTCHA operation failed")


def _ws_error_payload(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, CaptchaRateLimitError):
        return {
            "type": "error",
            "code": "rate_limited",
            "message": "Rate limit exceeded",
            "retry_after": round(max(0.1, exc.retry_after_seconds), 2),
        }
    if isinstance(exc, InvalidStateTransitionError):
        return {"type": "error", "code": "invalid_state", "message": redact_urls(str(exc), 200)}
    if isinstance(exc, AutomationSessionNotFoundError):
        return {"type": "error", "code": "not_found", "message": "Session not found"}
    if isinstance(exc, CaptchaInteractionValidationError):
        return {"type": "error", "code": "validation_error", "message": redact_urls(str(exc), 200)}
    if isinstance(exc, BrowserDisconnectedError):
        return {"type": "error", "code": "browser_disconnected", "message": "Browser disconnected"}
    if isinstance(exc, CaptchaRelayError):
        return {
            "type": "error",
            "code": "owner_unreachable",
            "message": "Browser session owner is unreachable; retry shortly",
        }
    if isinstance(exc, CaptchaError):
        return {"type": "error", "code": "command_failed", "message": "Command could not be completed"}
    return {"type": "error", "code": "internal_error", "message": "Command failed"}


@router.get(
    "/applications/{application_id}/automation-sessions",
    response_model=list[AutomationSessionRead],
    operation_id="listApplicationAutomationSessions",
)
async def list_application_automation_sessions(
    application_id: str,
    current: Annotated[tuple[User, Profile], Depends(require_permission(Permission.APPLICATIONS_READ))],
    db: Annotated[AsyncSession, Depends(get_db)],
    state: AutomationSessionState | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[AutomationSessionRead]:
    user, _ = current
    orch = get_captcha_orchestrator()
    try:
        rows = await orch.list_for_application(
            bind=_get_bind(db),
            application_id=application_id,
            user_id=user.id,
            state=state,
            limit=limit,
        )
    except AutomationSessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Application not found") from exc
    return [to_session_read(r) for r in rows]


@router.get(
    "/automation-sessions",
    response_model=list[AutomationSessionRead],
    operation_id="listAutomationSessions",
)
async def list_automation_sessions(
    current: Annotated[tuple[User, Profile], Depends(require_permission(Permission.APPLICATIONS_READ))],
    db: Annotated[AsyncSession, Depends(get_db)],
    active_only: bool = Query(default=False),
    state: AutomationSessionState | None = None,
    application_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
) -> list[AutomationSessionRead]:
    user, _ = current
    orch = get_captcha_orchestrator()
    rows = await orch.list_for_user(
        bind=_get_bind(db),
        user_id=user.id,
        active_only=active_only,
        state=state,
        application_id=application_id,
        limit=limit,
    )
    return [to_session_read(r) for r in rows]


@router.get(
    "/automation-sessions/{session_id}",
    response_model=AutomationSessionRead,
    operation_id="getAutomationSession",
)
async def get_automation_session(
    session_id: str,
    current: Annotated[tuple[User, Profile], Depends(require_permission(Permission.APPLICATIONS_READ))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AutomationSessionRead:
    user, _ = current
    orch = get_captcha_orchestrator()
    try:
        row = await orch.get_session(
            bind=_get_bind(db), session_id=session_id, user_id=user.id
        )
    except AutomationSessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Automation session not found") from exc
    return to_session_read(row)


@router.get(
    "/automation-sessions/{session_id}/screenshot",
    response_class=Response,
    operation_id="getAutomationSessionScreenshot",
)
async def get_automation_session_screenshot(
    session_id: str,
    current: Annotated[tuple[User, Profile], Depends(require_permission(Permission.APPLICATIONS_READ))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    user, _ = current
    orch = get_captcha_orchestrator()
    try:
        frame = await orch.get_screenshot_frame(
            bind=_get_bind(db), session_id=session_id, user_id=user.id
        )
    except CaptchaError as exc:
        raise _http_error_from_domain(exc) from exc
    return Response(
        content=frame.png_bytes,
        media_type="image/png",
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


@router.get(
    "/automation-sessions/{session_id}/snapshot",
    response_class=Response,
    operation_id="getAutomationSessionSnapshot",
)
async def get_automation_session_snapshot(
    session_id: str,
    current: Annotated[tuple[User, Profile], Depends(require_permission(Permission.APPLICATIONS_READ))],
    db: Annotated[AsyncSession, Depends(get_db)],
    storage: Annotated[S3Storage, Depends(get_storage)],
) -> Response:
    user, _ = current
    orch = get_captcha_orchestrator()
    try:
        data = await orch.get_initial_snapshot(
            bind=_get_bind(db), session_id=session_id, user_id=user.id, storage=storage
        )
    except CaptchaError as exc:
        raise _http_error_from_domain(exc) from exc
    if data is None:
        raise HTTPException(status_code=404, detail="Snapshot not available")
    return Response(
        content=data,
        media_type="image/png",
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


@router.post(
    "/automation-sessions/{session_id}/interactions",
    response_model=CaptchaInteractionResponse,
    operation_id="createAutomationSessionInteraction",
)
async def create_automation_session_interaction(
    session_id: str,
    payload: CaptchaInteractionRequest,
    current: Annotated[tuple[User, Profile], Depends(require_permission(Permission.APPLICATIONS_WRITE))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CaptchaInteractionResponse:
    user, _ = current
    orch = get_captcha_orchestrator()
    try:
        row = await orch.interact(
            bind=_get_bind(db),
            session_id=session_id,
            user_id=user.id,
            request=payload,
        )
    except CaptchaError as exc:
        raise _http_error_from_domain(exc) from exc
    return CaptchaInteractionResponse(session=to_session_read(row), dispatched=True)


@router.post(
    "/automation-sessions/{session_id}/verify",
    response_model=AutomationSessionRead,
    operation_id="verifyAutomationSession",
)
async def verify_automation_session(
    session_id: str,
    current: Annotated[tuple[User, Profile], Depends(require_permission(Permission.APPLICATIONS_WRITE))],
    db: Annotated[AsyncSession, Depends(get_db)],
    wait_seconds: float = Query(default=0.0, ge=0.0, le=30.0),
) -> AutomationSessionRead:
    user, _ = current
    orch = get_captcha_orchestrator()
    bind = _get_bind(db)
    try:
        row = await orch.request_verification(
            bind=bind, session_id=session_id, user_id=user.id
        )
    except CaptchaError as exc:
        raise _http_error_from_domain(exc) from exc

    if wait_seconds > 0:
        deadline = datetime.now(UTC).timestamp() + wait_seconds
        while datetime.now(UTC).timestamp() < deadline:
            state = AutomationSessionState(row.state)
            if state not in {AutomationSessionState.VERIFYING, AutomationSessionState.RESUMING}:
                break
            await asyncio.sleep(0.2)
            try:
                row = await orch.get_session(
                    bind=bind, session_id=session_id, user_id=user.id
                )
            except AutomationSessionNotFoundError as exc:
                raise HTTPException(status_code=404, detail="Automation session not found") from exc
    return to_session_read(row)


@router.post(
    "/automation-sessions/{session_id}/cancel",
    response_model=CaptchaMessageResponse,
    operation_id="cancelAutomationSession",
)
async def cancel_automation_session(
    session_id: str,
    current: Annotated[tuple[User, Profile], Depends(require_permission(Permission.APPLICATIONS_WRITE))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CaptchaMessageResponse:
    user, _ = current
    orch = get_captcha_orchestrator()
    try:
        row = await orch.cancel_session(
            bind=_get_bind(db), session_id=session_id, user_id=user.id
        )
    except CaptchaError as exc:
        raise _http_error_from_domain(exc) from exc
    return CaptchaMessageResponse(session=to_session_read(row))


async def _ws_close(ws: WebSocket, code: int, reason: str = "") -> None:
    with contextlib.suppress(Exception):
        await ws.close(code=code, reason=reason[:120])


async def _ws_authenticate_and_load(
    ws: WebSocket,
    session_id: str,
    query_token: str | None,
    bind: AsyncEngine,
) -> tuple[User, AutomationSessionState, str] | None:
    """Authenticate via subprotocol bearer token or ?token= fallback. Never logs tokens."""
    subprotocols_header = ws.headers.get("sec-websocket-protocol", "")
    parts = [p.strip() for p in subprotocols_header.split(",") if p.strip()]
    accept_subprotocol: str | None = None
    raw_token: str | None = None

    if len(parts) >= 2 and parts[0] == "bearer":
        raw_token = parts[1]
        accept_subprotocol = "bearer"
    elif query_token:
        raw_token = query_token

    await ws.accept(subprotocol=accept_subprotocol)

    if not raw_token:
        await _ws_close(ws, 4401, "Authentication required")
        return None

    try:
        claims = decode_access_token(raw_token)
    except (ValueError, json.JSONDecodeError):
        await _ws_close(ws, 4401, "Invalid or expired token")
        return None

    user_id = claims.get("sub")
    if not isinstance(user_id, str):
        await _ws_close(ws, 4401, "Invalid token subject")
        return None

    factory = async_sessionmaker(bind=bind, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s_db:
        user = await s_db.get(User, user_id)
    if user is None:
        await _ws_close(ws, 4401, "User not found")
        return None

    if not has_permission(user, Permission.APPLICATIONS_WRITE):
        await _ws_close(ws, 4403, "Insufficient permission")
        return None

    orch = get_captcha_orchestrator()
    try:
        row = await orch.get_session(bind=bind, session_id=session_id, user_id=user.id)
    except AutomationSessionNotFoundError:
        await _ws_close(ws, 4404, "Automation session not found")
        return None

    state = AutomationSessionState(row.state)
    if state in TERMINAL_SESSION_STATES:
        with contextlib.suppress(Exception):
            await ws.send_json(
                {"type": "state", "session": to_session_read(row).model_dump(mode="json")}
            )
        await _ws_close(ws, 4409, f"Session is terminal ({state.value})")
        return None

    return user, state, session_id


async def _ws_sender_loop(ws: WebSocket, session_id: str, user_id: str, bind: AsyncEngine) -> None:
    settings = get_settings()
    orch = get_captcha_orchestrator()
    runtime = get_captcha_runtime()
    last_version = -1
    last_state: AutomationSessionState | None = None
    last_frame_mono = 0.0

    while True:
        try:
            row = await orch.get_session(bind=bind, session_id=session_id, user_id=user_id)
        except AutomationSessionNotFoundError:
            await _ws_close(ws, 4404, "Automation session not found")
            return
        except CaptchaError:
            await asyncio.sleep(1.0)
            continue

        state = AutomationSessionState(row.state)
        if row.version != last_version or state != last_state:
            await ws.send_json(
                {"type": "state", "session": to_session_read(row).model_dump(mode="json")}
            )
            last_version = row.version
            last_state = state

        if state in TERMINAL_SESSION_STATES:
            await _ws_close(ws, 1000, "Session reached terminal state")
            return

        now_mono = asyncio.get_running_loop().time()
        live = runtime.get_local(session_id)
        dirty_frame = live.frame_event.is_set() if live is not None else False
        due_frame = (
            now_mono - last_frame_mono
        ) >= settings.captcha_ws_frame_interval_seconds

        should_stream_frame = dirty_frame or due_frame or last_frame_mono == 0.0
        if state in {AutomationSessionState.WAITING_FOR_CAPTCHA, AutomationSessionState.VERIFYING} and should_stream_frame:
            try:
                frame = await orch.get_screenshot_frame(
                    bind=bind, session_id=session_id, user_id=user_id, enforce_throttle=True
                )
                last_frame_mono = asyncio.get_running_loop().time()
                await ws.send_json(
                    {
                        "type": "frame",
                        "data": base64.b64encode(frame.png_bytes).decode("ascii"),
                        "width": frame.width,
                        "height": frame.height,
                        "session_id": session_id,
                        "state": state.value,
                    }
                )
            except CaptchaRateLimitError:
                pass
            except InvalidStateTransitionError:
                pass
            except (CaptchaError, PlaywrightError) as exc:
                logger.debug(
                    "captcha_ws_frame_skipped session_id=%s error=%s",
                    session_id,
                    type(exc).__name__,
                )

        await asyncio.sleep(0.25)


async def _handle_ws_command(
    raw_obj: Any,
    session_id: str,
    user_id: str,
    bind: AsyncEngine,
) -> dict[str, Any]:
    try:
        command = captcha_ws_command_adapter.validate_python(raw_obj)
    except ValidationError as exc:
        error_types = sorted({str(e.get("type", "invalid")) for e in exc.errors()})[:5]
        return {
            "type": "error",
            "code": "validation_error",
            "message": f"Invalid command payload ({', '.join(error_types)})",
        }

    orch = get_captcha_orchestrator()
    try:
        if isinstance(command, CaptchaWsPing):
            return {"type": "pong", "session_id": session_id}
        if isinstance(command, CaptchaWsVerify):
            row = await orch.request_verification(
                bind=bind, session_id=session_id, user_id=user_id
            )
            return {"type": "state", "session": to_session_read(row).model_dump(mode="json")}
        if isinstance(command, CaptchaWsCancel):
            row = await orch.cancel_session(
                bind=bind, session_id=session_id, user_id=user_id
            )
            return {"type": "state", "session": to_session_read(row).model_dump(mode="json")}

        interaction = ws_command_to_interaction(command)
        await orch.interact(
            bind=bind, session_id=session_id, user_id=user_id, request=interaction
        )
        return {"type": "ack", "command": command.type}
    except Exception as exc:  # noqa: BLE001 - convert domain errors to safe WS messages
        return _ws_error_payload(exc)


async def _ws_receiver_loop(ws: WebSocket, session_id: str, user_id: str, bind: AsyncEngine) -> None:
    while True:
        message = await ws.receive()
        msg_type = message.get("type")
        if msg_type == "websocket.disconnect":
            raise WebSocketDisconnect(code=int(message.get("code", 1000)))

        raw_text = message.get("text")
        if raw_text is None and message.get("bytes") is not None:
            raw_bytes = message["bytes"]
            if not isinstance(raw_bytes, bytes) or len(raw_bytes) > MAX_WS_MESSAGE_BYTES:
                await ws.send_json(
                    {"type": "error", "code": "message_too_large", "message": "Frame too large"}
                )
                continue
            raw_text = raw_bytes.decode("utf-8", errors="replace")
        if not isinstance(raw_text, str) or len(raw_text) > MAX_WS_MESSAGE_BYTES:
            await ws.send_json(
                {"type": "error", "code": "message_too_large", "message": "Message too large"}
            )
            continue

        try:
            raw_obj: Any = json.loads(raw_text)
        except json.JSONDecodeError:
            await ws.send_json(
                {"type": "error", "code": "invalid_json", "message": "Invalid JSON message"}
            )
            continue
        if not isinstance(raw_obj, dict):
            await ws.send_json(
                {"type": "error", "code": "validation_error", "message": "Expected JSON object"}
            )
            continue

        reply = await _handle_ws_command(raw_obj, session_id, user_id, bind)
        await ws.send_json(reply)


@router.websocket("/automation-sessions/{session_id}/ws")
async def automation_session_ws(
    websocket: WebSocket,
    session_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    token: str | None = Query(default=None),
) -> None:
    """Live frame stream + bounded input commands over authenticated WebSocket."""
    bind = _get_bind(db)
    auth_result = await _ws_authenticate_and_load(websocket, session_id, token, bind)
    if auth_result is None:
        return

    user, _, _ = auth_result
    tasks: set[asyncio.Task[None]] = set()
    try:
        tasks = {
            asyncio.create_task(
                _ws_sender_loop(websocket, session_id, user.id, bind),
                name=f"captcha-ws-send-{session_id[:8]}",
            ),
            asyncio.create_task(
                _ws_receiver_loop(websocket, session_id, user.id, bind),
                name=f"captcha-ws-recv-{session_id[:8]}",
            ),
        }
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in done:
            if task.cancelled():
                continue
            exc = task.exception()
            if exc is not None and not isinstance(exc, WebSocketDisconnect):
                logger.debug(
                    "captcha_ws_task_ended session_id=%s error=%s",
                    session_id,
                    type(exc).__name__,
                )
    except WebSocketDisconnect:
        pass
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            with contextlib.suppress(Exception):
                await asyncio.gather(*tasks, return_exceptions=True)
        with contextlib.suppress(Exception):
            if websocket.client_state.name != "DISCONNECTED":
                await websocket.close()
