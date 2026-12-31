import asyncio
import base64
import json
import logging
import math
import re
import struct
import time
import uuid
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import redis.asyncio as aioredis
from playwright.async_api import Browser, BrowserContext, Page, Playwright
from playwright.async_api import Error as PlaywrightError
from pydantic import ValidationError
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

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
    PostSubmitInspector,
    ensure_page_alive,
    execute_captcha_interaction,
    redact_urls,
)
from app.core.config import get_settings
from app.core.storage import FileStorage
from app.models.application import Application
from app.models.automation import AutomationSession
from app.schemas.automation import (
    AutomationSessionState,
    CaptchaInteractionRequest,
)

if TYPE_CHECKING:
    from app.apply.form_runner import FormExecutionResult

logger = logging.getLogger(__name__)

_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_MAX_RELAY_MESSAGE_BYTES = 65_536

ResumeCallback = Callable[
    [Page, str, AsyncSession, Application], Awaitable["FormExecutionResult"]
]


@dataclass(frozen=True)
class CapturedFrame:
    png_bytes: bytes
    width: int
    height: int


@dataclass
class LiveCaptchaSession:
    session_id: str
    user_id: str
    application_id: str
    browser: Browser
    context: BrowserContext
    page: Page
    playwright: Playwright
    storage: FileStorage | None
    target_url: str
    submit_selector: str
    stage: str
    resume_callback: ResumeCallback
    post_submit_inspector: PostSubmitInspector
    session_factory: async_sessionmaker[AsyncSession]
    started_monotonic: float = field(default_factory=time.monotonic)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    close_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    resources_closed: bool = False
    close_task: asyncio.Task[None] | None = None
    wake_event: asyncio.Event = field(default_factory=asyncio.Event)
    frame_event: asyncio.Event = field(default_factory=asyncio.Event)
    disconnected: asyncio.Event = field(default_factory=asyncio.Event)
    page_closed: asyncio.Event = field(default_factory=asyncio.Event)
    stop_requested: bool = False
    stop_reason: str = "workflow_interrupted"
    task: asyncio.Task[None] | None = None
    last_screenshot_at: float = 0.0
    last_frame_at: float = 0.0
    last_interaction_at: float = 0.0


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _to_str(value: object) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value if isinstance(value, str) else str(value or "")


def _png_dimensions(png: bytes, fallback_width: int, fallback_height: int) -> tuple[int, int]:
    if len(png) >= 24 and png[:8] == b"\x89PNG\r\n\x1a\n":
        width, height = struct.unpack(">II", png[16:24])
        if width > 0 and height > 0:
            return int(width), int(height)
    return fallback_width, fallback_height


async def _acquire_page_lock(live: LiveCaptchaSession) -> None:
    settings = get_settings()
    timeout_s = max(1.0, settings.captcha_command_timeout_seconds)
    try:
        await asyncio.wait_for(live.lock.acquire(), timeout=timeout_s)
    except TimeoutError as exc:
        raise CaptchaRateLimitError(timeout_s, "Browser session is busy; retry shortly") from exc


async def _close_one_resource(coro: Any) -> None:
    task: asyncio.Task[Any] = asyncio.create_task(coro)
    deadline = time.monotonic() + 4.0
    try:
        while not task.done() and time.monotonic() < deadline:
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except Exception:  # noqa: BLE001 - best-effort close continues to next resource
                break
    finally:
        if not task.done():
            task.cancel()


async def close_live_session_resources(live: LiveCaptchaSession) -> None:
    """Idempotently close context, browser, and Playwright even under outer cancellation."""
    async with live.close_lock:
        if live.resources_closed:
            return
        await _close_one_resource(live.context.close())
        await _close_one_resource(live.browser.close())
        await _close_one_resource(live.playwright.stop())
        live.resources_closed = True


def ensure_live_close_task(live: LiveCaptchaSession) -> asyncio.Task[None]:
    """Return the single shared close task for a live session, creating it if needed."""
    if live.close_task is not None and not live.close_task.done():
        return live.close_task
    if live.resources_closed:
        loop = asyncio.get_running_loop()
        done_task: asyncio.Task[None] = loop.create_task(asyncio.sleep(0))
        return done_task
    live.close_task = asyncio.create_task(
        close_live_session_resources(live),
        name=f"captcha-close-{live.session_id[:8]}",
    )
    return live.close_task


async def wait_close_task_uninterruptible(
    close_task: asyncio.Task[None], *, timeout: float = 14.0
) -> None:
    """Wait for close_task to finish despite repeated outer task cancellations."""
    deadline = time.monotonic() + timeout
    while not close_task.done() and time.monotonic() < deadline:
        try:
            await asyncio.shield(close_task)
        except asyncio.CancelledError:
            continue
        except Exception:  # noqa: BLE001 - close errors already handled internally
            break


async def capture_live_screenshot(
    live: LiveCaptchaSession,
    *,
    enforce_throttle: bool = True,
) -> CapturedFrame:
    """Capture the current viewport under the per-session page lock."""
    settings = get_settings()
    ensure_page_alive(live.page)
    await _acquire_page_lock(live)
    try:
        ensure_page_alive(live.page)
        now_mono = time.monotonic()
        if enforce_throttle:
            elapsed = now_mono - live.last_screenshot_at
            if live.last_screenshot_at > 0 and elapsed < settings.captcha_screenshot_min_interval_seconds:
                raise CaptchaRateLimitError(
                    settings.captcha_screenshot_min_interval_seconds - elapsed,
                    "Screenshot request rate exceeded",
                )
            live.last_screenshot_at = now_mono
        try:
            png_bytes = await asyncio.wait_for(
                live.page.screenshot(type="png", full_page=False),
                timeout=max(3.0, settings.captcha_command_timeout_seconds),
            )
        except TimeoutError as exc:
            raise CaptchaDetectionError("Live screenshot timed out") from exc
        except PlaywrightError as exc:
            if live.page.is_closed() or live.disconnected.is_set():
                raise BrowserDisconnectedError("Page closed during screenshot") from exc
            raise CaptchaDetectionError(
                f"Screenshot failed: {redact_urls(str(exc), max_length=160)}"
            ) from exc
        viewport = live.page.viewport_size or {"width": 1280, "height": 720}
        width, height = _png_dimensions(png_bytes, viewport["width"], viewport["height"])
        live.last_frame_at = time.monotonic()
        live.frame_event.clear()
        return CapturedFrame(png_bytes=png_bytes, width=width, height=height)
    finally:
        live.lock.release()


async def run_live_interaction(live: LiveCaptchaSession, request: CaptchaInteractionRequest) -> None:
    """Execute authorized user input on the live page (state-checked and rate-limited)."""
    settings = get_settings()
    ensure_page_alive(live.page)
    await _acquire_page_lock(live)
    try:
        ensure_page_alive(live.page)
        async with live.session_factory() as db:
            row = await db.get(AutomationSession, live.session_id)
        if row is None:
            raise InvalidStateTransitionError("Automation session no longer exists")
        if AutomationSessionState(row.state) != AutomationSessionState.WAITING_FOR_CAPTCHA:
            raise InvalidStateTransitionError(
                "User input is only accepted while session is waiting for CAPTCHA"
            )
        if datetime.now(UTC) >= _as_utc(row.expires_at):
            raise InvalidStateTransitionError("Session verification window has expired")

        now_mono = time.monotonic()
        elapsed = now_mono - live.last_interaction_at
        min_gap = settings.captcha_interaction_min_interval_seconds
        if live.last_interaction_at > 0 and elapsed < min_gap:
            raise CaptchaRateLimitError(min_gap - elapsed, "Interaction rate limit exceeded")
        live.last_interaction_at = now_mono

        try:
            await asyncio.wait_for(
                execute_captcha_interaction(live.page, request),
                timeout=max(3.0, settings.captcha_command_timeout_seconds),
            )
        except (CaptchaInteractionError, BrowserDisconnectedError):
            raise
        except TimeoutError as exc:
            raise CaptchaInteractionError("Interaction timed out") from exc
        live.frame_event.set()
    finally:
        live.lock.release()


class CaptchaRuntime:
    """In-process owner of live Playwright sessions plus Redis cross-process command relay.

    Live Playwright objects never leave their owning event loop. Other API/worker processes
    reach them only via short-lived Redis list commands and replies on existing Redis.
    """

    def __init__(self) -> None:
        self.instance_id = str(uuid.uuid4())
        self._local: dict[str, LiveCaptchaSession] = {}
        self._relay_task: asyncio.Task[None] | None = None
        self._relay_task_loop: asyncio.AbstractEventLoop | None = None
        self._cmd_redis: aioredis.Redis | None = None
        self._cmd_redis_loop: asyncio.AbstractEventLoop | None = None

    @property
    def local_count(self) -> int:
        return len(self._local)

    def get_local(self, session_id: str) -> LiveCaptchaSession | None:
        return self._local.get(session_id)

    def register_local(self, live: LiveCaptchaSession) -> None:
        settings = get_settings()
        existing = self._local.get(live.session_id)
        if existing is not None and existing is not live:
            raise CaptchaError("Session ID is already registered locally")
        if existing is None and len(self._local) >= settings.captcha_max_active_sessions:
            raise CaptchaCapacityError("Maximum local CAPTCHA browser sessions reached")
        self._local[live.session_id] = live
        self.ensure_relay_listener()

    def unregister_local(self, session_id: str, live: LiveCaptchaSession) -> None:
        if self._local.get(session_id) is live:
            self._local.pop(session_id, None)

    def _get_command_redis(self) -> aioredis.Redis:
        loop = asyncio.get_running_loop()
        if self._cmd_redis is None or self._cmd_redis_loop is not loop:
            settings = get_settings()
            self._cmd_redis = aioredis.Redis.from_url(settings.redis_url, decode_responses=True)
            self._cmd_redis_loop = loop
        return self._cmd_redis

    def ensure_relay_listener(self) -> None:
        loop = asyncio.get_running_loop()
        if (
            self._relay_task is not None
            and not self._relay_task.done()
            and self._relay_task_loop is loop
        ):
            return
        self._relay_task_loop = loop
        self._relay_task = asyncio.create_task(
            self._relay_listener_loop(), name=f"captcha-relay-{self.instance_id[:8]}"
        )

    async def send_relay_command(
        self,
        owner_instance_id: str,
        session_id: str,
        action: str,
        payload: dict[str, Any],
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        settings = get_settings()
        effective_timeout = timeout or settings.captcha_command_timeout_seconds
        if not _UUID_RE.match(owner_instance_id) or not _UUID_RE.match(session_id):
            raise CaptchaRelayError("Invalid relay instance or session identifier")

        prefix = settings.captcha_relay_key_prefix
        request_id = str(uuid.uuid4())
        cmd_key = f"{prefix}:cmd:{owner_instance_id}"
        reply_key = f"{prefix}:res:{request_id}"
        envelope = json.dumps(
            {
                "request_id": request_id,
                "session_id": session_id,
                "action": action,
                "payload": payload,
            }
        )
        r = self._get_command_redis()
        try:
            await asyncio.wait_for(r.lpush(cmd_key, envelope), timeout=effective_timeout)
            item = await asyncio.wait_for(
                r.blpop(reply_key, timeout=max(1, math.ceil(effective_timeout))),
                timeout=effective_timeout,
            )
        except TimeoutError as exc:
            raise CaptchaRelayError("Timed out waiting for browser session owner response") from exc
        except RedisError as exc:
            raise CaptchaRelayError("Redis relay unavailable") from exc
        finally:
            with suppress(RedisError):
                await r.delete(reply_key)

        if item is None:
            raise CaptchaRelayError("No response from browser session owner")
        raw_reply = _to_str(item[1] if isinstance(item, (tuple, list)) and len(item) > 1 else "")
        if len(raw_reply) > 4 * 1024 * 1024:
            raise CaptchaRelayError("Relay response exceeded size limit")
        try:
            reply_obj: Any = json.loads(raw_reply)
        except json.JSONDecodeError as exc:
            raise CaptchaRelayError("Malformed relay response") from exc
        if not isinstance(reply_obj, dict):
            raise CaptchaRelayError("Malformed relay response object")

        if reply_obj.get("ok") is True:
            data = reply_obj.get("data")
            return data if isinstance(data, dict) else {}

        code = str(reply_obj.get("error_code") or "relay_error")
        message = str(reply_obj.get("message") or "Owner command failed")
        if code == "rate_limited":
            raw_retry = reply_obj.get("retry_after", 1.0)
            retry_after = (
                float(raw_retry) if isinstance(raw_retry, int | float) else 1.0
            )
            raise CaptchaRateLimitError(retry_after, message)
        if code == "validation_error":
            raise CaptchaInteractionValidationError(message)
        if code == "invalid_state":
            raise InvalidStateTransitionError(message)
        if code == "browser_disconnected":
            raise BrowserDisconnectedError(message)
        raise CaptchaRelayError(f"Owner command failed ({code}): {redact_urls(message, 160)}")

    async def send_relay_signal_best_effort(
        self, owner_instance_id: str, session_id: str, action: str
    ) -> None:
        try:
            await self.send_relay_command(
                owner_instance_id, session_id, action, {}, timeout=2.0
            )
        except CaptchaError as exc:
            logger.debug(
                "captcha_relay_signal_skipped action=%s session_id=%s error=%s",
                action,
                session_id,
                redact_urls(str(exc), 120),
            )

    async def _handle_relay_envelope(
        self, action: str, session_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        live = self._local.get(session_id)
        if action == "wake":
            if live is not None:
                live.wake_event.set()
            return {"delivered": live is not None}
        if action == "cancel":
            if live is not None:
                live.stop_requested = True
                live.stop_reason = "user_cancelled"
                live.wake_event.set()
            return {"delivered": live is not None}

        if live is None:
            raise CaptchaRelayError("Live browser is not hosted on this instance")

        if action == "screenshot":
            frame = await capture_live_screenshot(live, enforce_throttle=True)
            return {
                "image_b64": base64.b64encode(frame.png_bytes).decode("ascii"),
                "width": frame.width,
                "height": frame.height,
            }
        if action == "interact":
            try:
                req = CaptchaInteractionRequest.model_validate(payload)
            except ValidationError as exc:
                raise CaptchaInteractionValidationError(
                    f"Invalid interaction fields: {[err['type'] for err in exc.errors()]}"
                ) from exc
            await run_live_interaction(live, req)
            return {"dispatched": True}
        raise CaptchaInteractionValidationError("Unsupported relay action")

    async def _relay_listener_loop(self) -> None:
        settings = get_settings()
        prefix = settings.captcha_relay_key_prefix
        queue_key = f"{prefix}:cmd:{self.instance_id}"
        r = aioredis.Redis.from_url(settings.redis_url, decode_responses=True)
        last_redis_warn = 0.0
        try:
            while True:
                try:
                    item = await r.blpop(queue_key, timeout=1)
                except asyncio.CancelledError:
                    raise
                except RedisError as exc:
                    now_mono = time.monotonic()
                    if now_mono - last_redis_warn >= 10.0:
                        last_redis_warn = now_mono
                        logger.warning(
                            "captcha_relay_listener_redis_error instance=%s error=%s",
                            self.instance_id,
                            redact_urls(str(exc), 120),
                        )
                    await asyncio.sleep(1.0)
                    continue

                if item is None:
                    continue
                raw = _to_str(item[1] if isinstance(item, (tuple, list)) and len(item) > 1 else "")
                if not raw or len(raw) > _MAX_RELAY_MESSAGE_BYTES:
                    continue
                try:
                    envelope: Any = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(envelope, dict):
                    continue

                request_id = envelope.get("request_id")
                session_id = envelope.get("session_id")
                action = envelope.get("action")
                payload = envelope.get("payload")
                if (
                    not isinstance(request_id, str)
                    or not _UUID_RE.match(request_id)
                    or not isinstance(session_id, str)
                    or not _UUID_RE.match(session_id)
                    or not isinstance(action, str)
                ):
                    continue
                safe_payload: dict[str, Any] = payload if isinstance(payload, dict) else {}

                reply: dict[str, Any]
                try:
                    data = await self._handle_relay_envelope(action, session_id, safe_payload)
                    reply = {"ok": True, "data": data}
                except CaptchaRateLimitError as exc:
                    reply = {
                        "ok": False,
                        "error_code": "rate_limited",
                        "message": "Rate limit exceeded",
                        "retry_after": exc.retry_after_seconds,
                    }
                except CaptchaInteractionValidationError as exc:
                    reply = {"ok": False, "error_code": "validation_error", "message": str(exc)}
                except InvalidStateTransitionError as exc:
                    reply = {"ok": False, "error_code": "invalid_state", "message": str(exc)}
                except BrowserDisconnectedError as exc:
                    reply = {"ok": False, "error_code": "browser_disconnected", "message": str(exc)}
                except CaptchaError as exc:
                    reply = {
                        "ok": False,
                        "error_code": "command_failed",
                        "message": redact_urls(str(exc), 160),
                    }
                except Exception:
                    logger.exception(
                        "captcha_relay_command_unexpected_error session_id=%s action=%s",
                        session_id,
                        action,
                    )
                    reply = {
                        "ok": False,
                        "error_code": "internal_error",
                        "message": "Command execution failed",
                    }

                reply_key = f"{prefix}:res:{request_id}"
                try:
                    await r.lpush(reply_key, json.dumps(reply))
                    await r.expire(reply_key, 60)
                except RedisError as exc:
                    logger.debug("captcha_relay_reply_failed error=%s", redact_urls(str(exc), 120))
        finally:
            with suppress(Exception):
                await r.aclose()

    async def wait_for_local_sessions(self, timeout_seconds: float) -> None:
        """Bounded drain so Celery's asyncio.run loop stays alive for active handoffs."""
        deadline = time.monotonic() + max(0.0, timeout_seconds)
        while self._local and time.monotonic() < deadline:
            await asyncio.sleep(0.5)

    async def close_all_local(self) -> None:
        """Graceful shutdown: cancel supervised tasks, close browsers and relay listener."""
        live_entries = list(self._local.values())
        for live in live_entries:
            live.stop_requested = True
            if live.task is not None and not live.task.done():
                live.task.cancel()
        tasks = [live.task for live in live_entries if live.task is not None]
        if tasks:
            with suppress(Exception):
                await asyncio.wait_for(
                    asyncio.gather(*tasks, return_exceptions=True), timeout=10.0
                )

        for live in live_entries:
            await wait_close_task_uninterruptible(ensure_live_close_task(live))
        self._local.clear()

        if self._relay_task is not None and not self._relay_task.done():
            self._relay_task.cancel()
            with suppress(BaseException):
                await self._relay_task
        self._relay_task = None
        self._relay_task_loop = None

        if self._cmd_redis is not None:
            with suppress(Exception):
                await self._cmd_redis.aclose()
        self._cmd_redis = None
        self._cmd_redis_loop = None


_runtime = CaptchaRuntime()


def get_captcha_runtime() -> CaptchaRuntime:
    return _runtime
