import asyncio
import base64
import binascii
import logging
import time
import uuid
import weakref
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any

from playwright.async_api import Browser, BrowserContext, Page, Playwright
from sqlalchemy import func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
)
from sqlalchemy.pool import StaticPool

from app.apply.auto_email import get_mail_sender
from app.apply.base import MailSender, OutgoingEmail
from app.apply.captcha import (
    BrowserDisconnectedError,
    CaptchaDetectionError,
    CaptchaDetectionResult,
    CaptchaError,
    CaptchaRelayError,
    CaptchaStillActiveError,
    InvalidStateTransitionError,
    PostSubmitInspector,
    redact_urls,
    sanitize_url,
    validate_application_condition,
)
from app.core.config import get_settings
from app.core.constants import ApplicationEvent
from app.core.storage import FileStorage
from app.models.application import Application, ApplicationLog
from app.models.automation import AutomationSession
from app.models.user import User
from app.schemas.automation import (
    ACTIVE_SESSION_STATES,
    TERMINAL_SESSION_STATES,
    AutomationSessionRead,
    AutomationSessionState,
    CaptchaInteractionRequest,
    CaptchaProvider,
)
from app.schemas.common import LogLevel, PipelineStatus
from app.services.captcha_runtime import (
    CapturedFrame,
    LiveCaptchaSession,
    ResumeCallback,
    capture_live_screenshot,
    ensure_live_close_task,
    get_captcha_runtime,
    run_live_interaction,
    wait_close_task_uninterruptible,
)
from app.services.submit_guard import persist_needs_verification

logger = logging.getLogger(__name__)

ACTIVE_STATES = ACTIVE_SESSION_STATES
TERMINAL_STATES = TERMINAL_SESSION_STATES

ALLOWED_TRANSITIONS: dict[AutomationSessionState, frozenset[AutomationSessionState]] = {
    AutomationSessionState.PENDING: frozenset(
        {
            AutomationSessionState.RUNNING,
            AutomationSessionState.FAILED,
            AutomationSessionState.INTERRUPTED,
        }
    ),
    AutomationSessionState.RUNNING: frozenset(
        {
            AutomationSessionState.WAITING_FOR_CAPTCHA,
            AutomationSessionState.COMPLETED,
            AutomationSessionState.FAILED,
            AutomationSessionState.INTERRUPTED,
        }
    ),
    AutomationSessionState.WAITING_FOR_CAPTCHA: frozenset(
        {
            AutomationSessionState.VERIFYING,
            AutomationSessionState.EXPIRED,
            AutomationSessionState.INTERRUPTED,
            AutomationSessionState.FAILED,
        }
    ),
    AutomationSessionState.VERIFYING: frozenset(
        {
            AutomationSessionState.RESUMING,
            AutomationSessionState.WAITING_FOR_CAPTCHA,
            AutomationSessionState.EXPIRED,
            AutomationSessionState.INTERRUPTED,
            AutomationSessionState.FAILED,
        }
    ),
    AutomationSessionState.RESUMING: frozenset(
        {
            AutomationSessionState.COMPLETED,
            AutomationSessionState.FAILED,
            AutomationSessionState.INTERRUPTED,
        }
    ),
    AutomationSessionState.COMPLETED: frozenset(),
    AutomationSessionState.FAILED: frozenset(),
    AutomationSessionState.EXPIRED: frozenset(),
    AutomationSessionState.INTERRUPTED: frozenset(),
}


def _consume_background_task_result(task: "asyncio.Task[Any]") -> None:
    if task.cancelled():
        return
    with suppress(Exception):
        task.exception()


class _WriteScope:
    """Async lock context manager without async-generator finalization overhead."""

    __slots__ = ("_lock",)

    def __init__(self, lock: asyncio.Lock | None) -> None:
        self._lock = lock

    async def __aenter__(self) -> None:
        if self._lock is not None:
            await self._lock.acquire()

    async def __aexit__(self, *_exc: object) -> None:
        if self._lock is not None and self._lock.locked():
            self._lock.release()


class AutomationSessionNotFoundError(CaptchaError):
    """Raised when a session does not exist or is not owned by the requesting user."""


def validate_transition(current: AutomationSessionState, target: AutomationSessionState) -> None:
    if target not in ALLOWED_TRANSITIONS[current]:
        raise InvalidStateTransitionError(
            f"Invalid automation session transition: {current.value} -> {target.value}"
        )


def is_terminal(state: AutomationSessionState) -> bool:
    return state in TERMINAL_STATES


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _make_log(
    *,
    user_id: str,
    application_id: str,
    level: LogLevel,
    event: ApplicationEvent,
    detail: str,
) -> ApplicationLog:
    return ApplicationLog(
        user_id=user_id,
        application_id=application_id,
        level=level.value,
        event=event.value,
        detail=detail[:950],
    )


def to_session_read(row: AutomationSession) -> AutomationSessionRead:
    checkpoint = row.checkpoint or {}
    raw_filled = checkpoint.get("filled_fields", [])
    filled = [str(item) for item in raw_filled] if isinstance(raw_filled, list) else []
    now = datetime.now(UTC)
    detected = _as_utc(row.detected_at)
    expires = _as_utc(row.expires_at)
    state = AutomationSessionState(row.state)

    remaining = max(0.0, (expires - now).total_seconds()) if state in ACTIVE_STATES else 0.0
    if row.verified_at is not None:
        waiting_duration = max(0.0, (_as_utc(row.verified_at) - detected).total_seconds())
    elif state in TERMINAL_STATES:
        waiting_duration = max(0.0, (_as_utc(row.updated_at) - detected).total_seconds())
    else:
        waiting_duration = max(0.0, (now - detected).total_seconds())

    try:
        provider = CaptchaProvider(row.provider)
    except ValueError:
        provider = CaptchaProvider.UNKNOWN

    return AutomationSessionRead(
        id=row.id,
        application_id=row.application_id,
        user_id=row.user_id,
        state=state,
        version=row.version,
        provider=provider,
        stage=str(checkpoint.get("stage", "pre_fill")),
        target_url=sanitize_url(str(checkpoint.get("target_url", ""))),
        dry_run=bool(checkpoint.get("dry_run", False)),
        filled_fields=filled,
        screenshot_available=row.screenshot_key is not None,
        verification_attempts=row.verification_attempts,
        failure_category=row.failure_category,
        detected_at=detected,
        expires_at=expires,
        verified_at=_as_utc(row.verified_at) if row.verified_at is not None else None,
        completed_at=_as_utc(row.completed_at) if row.completed_at is not None else None,
        created_at=_as_utc(row.created_at),
        updated_at=_as_utc(row.updated_at),
        remaining_seconds=round(remaining, 3),
        waiting_duration_seconds=round(waiting_duration, 3),
    )


class CaptchaOrchestrator:
    """Coordinates CAPTCHA handoff, verification, validation, resume, timeout and cleanup.

    Only the supervised owner loop ever runs page validation or resume callbacks.
    External API calls perform atomic compare-and-swap transitions and signal the owner
    (in-process event or Redis relay), with DB polling as reliable fallback.
    """

    def __init__(
        self,
        runtime: Any = None,
        mail_sender: MailSender | None = None,
    ) -> None:
        self._runtime = runtime or get_captcha_runtime()
        self._mail_sender = mail_sender
        self._background_tasks: set[asyncio.Task[Any]] = set()
        self._static_pool_locks: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, asyncio.Lock
        ] = weakref.WeakKeyDictionary()

    @property
    def runtime(self) -> Any:
        return self._runtime

    @staticmethod
    def _factory_from_bind(bind: Any) -> async_sessionmaker[AsyncSession]:
        engine: AsyncEngine | None = None
        if isinstance(bind, AsyncSession) and isinstance(bind.bind, AsyncEngine):
            engine = bind.bind
        elif isinstance(bind, AsyncConnection):
            engine = bind.engine
        elif isinstance(bind, AsyncEngine):
            engine = bind
        if engine is None:
            raise CaptchaError("Async SQLAlchemy engine required for CAPTCHA orchestration")
        return async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    def _is_shared_pool(self, factory: async_sessionmaker[AsyncSession]) -> bool:
        engine = factory.kw.get("bind")
        return isinstance(engine, AsyncEngine) and isinstance(engine.pool, StaticPool)

    def _write_scope(
        self, factory: async_sessionmaker[AsyncSession]
    ) -> "_WriteScope":
        # StaticPool (in-memory SQLite in unit tests) multiplexes all sessions onto one
        # DBAPI connection; serialize orchestrator transactions there. Postgres and
        # file-backed SQLite use genuine per-connection atomic CAS without global locks.
        lock: asyncio.Lock | None = None
        if self._is_shared_pool(factory):
            loop = asyncio.get_running_loop()
            lock = self._static_pool_locks.get(loop)
            if lock is None:
                lock = asyncio.Lock()
                self._static_pool_locks[loop] = lock
        return _WriteScope(lock)


    async def _cas_update(
        self,
        factory: async_sessionmaker[AsyncSession],
        session_id: str,
        target: AutomationSessionState,
        *,
        expected_states: set[AutomationSessionState] | None = None,
        extra_values: dict[str, Any] | None = None,
        logs: list[ApplicationLog] | None = None,
    ) -> AutomationSession:
        async with self._write_scope(factory), factory() as db:
            row = await db.get(AutomationSession, session_id)
            if row is None:
                await db.commit()
                raise AutomationSessionNotFoundError("Automation session not found")
            current = AutomationSessionState(row.state)
            if expected_states is not None and current not in expected_states:
                await db.commit()
                raise InvalidStateTransitionError(
                    f"Session is in state {current.value}, expected "
                    f"{sorted(s.value for s in expected_states)}"
                )
            validate_transition(current, target)
            now = datetime.now(UTC)
            values: dict[str, Any] = {
                "state": target.value,
                "version": AutomationSession.version + 1,
                "updated_at": now,
                "heartbeat_at": now,
            }
            if extra_values:
                values.update(extra_values)
            stmt = (
                update(AutomationSession)
                .where(
                    AutomationSession.id == session_id,
                    AutomationSession.state == current.value,
                    AutomationSession.version == row.version,
                )
                .values(**values)
            )
            res = await db.execute(stmt)
            if not isinstance(res, CursorResult) or res.rowcount != 1:
                # Commit rather than rollback: on shared StaticPool connections a
                # rollback would discard other sessions' pending writes.
                await db.commit()
                raise InvalidStateTransitionError(
                    f"Concurrent state modification detected on session {session_id}"
                )
            if logs:
                for log_entry in logs:
                    if not log_entry.user_id:
                        log_entry.user_id = row.user_id
                    if not log_entry.application_id:
                        log_entry.application_id = row.application_id
                db.add_all(logs)
            await db.commit()
            fresh = await db.get(AutomationSession, session_id, populate_existing=True)
            if fresh is None:
                raise AutomationSessionNotFoundError("Automation session not found")
            return fresh

    async def _cas_safe(
        self,
        factory: async_sessionmaker[AsyncSession],
        session_id: str,
        target: AutomationSessionState,
        *,
        extra_values: dict[str, Any] | None = None,
        logs: list[ApplicationLog] | None = None,
    ) -> AutomationSession | None:
        try:
            return await self._cas_update(
                factory,
                session_id,
                target,
                extra_values=extra_values,
                logs=logs,
            )
        except (InvalidStateTransitionError, AutomationSessionNotFoundError):
            try:
                async with factory() as db:
                    return await db.get(AutomationSession, session_id)
            except Exception:  # noqa: BLE001 - intentional best-effort resilience boundary
                return None
        except Exception as exc:  # noqa: BLE001 - intentional best-effort resilience boundary
            logger.debug(
                "captcha_cas_safe_failed session_id=%s target=%s error=%s",
                session_id,
                target.value,
                redact_urls(str(exc), 120),
            )
            return None

    async def _load_row(
        self, factory: async_sessionmaker[AsyncSession], session_id: str
    ) -> AutomationSession | None:
        async with self._write_scope(factory), factory() as db:
            row = await db.get(AutomationSession, session_id)
            await db.commit()
            return row

    # ------------------------------------------------------------------
    # Handoff
    # ------------------------------------------------------------------
    async def start_handoff(
        self,
        *,
        bind: Any,
        application: Application,
        detection: CaptchaDetectionResult,
        target_url: str,
        event_prefix: str,
        submit_selector: str,
        stage: str,
        filled_fields: list[str],
        dry_run: bool,
        browser: Browser,
        context: BrowserContext,
        page: Page,
        playwright: Playwright,
        storage: FileStorage | None,
        resume_callback: ResumeCallback,
        post_submit_inspector: PostSubmitInspector,
        mail_sender: MailSender | None = None,
    ) -> tuple[str | None, bool]:
        """Persist handoff, register live browser, and spawn supervised owner loop.

        Returns (session_id, browser_transferred). When browser_transferred is False the
        caller retains ownership of browser/playwright and must close them. session_id may
        still be non-None when a duplicate handoff was suppressed in favor of an existing
        active session (so the caller can surface that session ID to the user).
        """
        settings = get_settings()
        factory = self._factory_from_bind(bind)
        session_id = str(uuid.uuid4())
        user_id = application.user_id
        application_id = application.id
        initial_missing = list(application.missing_fields or [])

        async with factory() as existing_db:
            existing_id = await existing_db.scalar(
                select(AutomationSession.id)
                .where(
                    AutomationSession.application_id == application_id,
                    AutomationSession.state.in_([st.value for st in ACTIVE_STATES]),
                )
                .limit(1)
            )
            await existing_db.commit()
        if isinstance(existing_id, str):
            logger.info(
                "captcha_handoff_duplicate_suppressed application_id=%s existing_session=%s",
                application_id,
                existing_id,
            )
            return existing_id, False

        if self._runtime.local_count >= settings.captcha_max_active_sessions:
            logger.warning(
                "captcha_handoff_capacity_skipped application_id=%s local_count=%d",
                application_id,
                self._runtime.local_count,
            )
            try:
                async with self._write_scope(factory), factory() as db:
                    db.add(
                        _make_log(
                            user_id=user_id,
                            application_id=application_id,
                            level=LogLevel.WARNING,
                            event=ApplicationEvent.CAPTCHA_DETECTED,
                            detail=(
                                f"CAPTCHA detected ({detection.provider.value}); handoff "
                                f"skipped: local session capacity "
                                f"({settings.captcha_max_active_sessions}) reached"
                            ),
                        )
                    )
                    await db.commit()
            except Exception:  # noqa: BLE001 - intentional best-effort resilience boundary
                logger.debug("captcha_capacity_log_skipped")
            return None, False

        now = datetime.now(UTC)
        expires_at = now + timedelta(seconds=settings.captcha_verification_timeout_seconds)
        checkpoint: dict[str, Any] = {
            "target_url": sanitize_url(target_url),
            "event_prefix": event_prefix,
            "submit_selector": submit_selector,
            "stage": stage,
            "filled_fields": list(filled_fields),
            "dry_run": dry_run,
        }
        row = AutomationSession(
            id=session_id,
            user_id=user_id,
            application_id=application_id,
            state=AutomationSessionState.PENDING.value,
            version=0,
            provider=detection.provider.value,
            owner_instance_id=self._runtime.instance_id,
            checkpoint=checkpoint,
            verification_attempts=0,
            detected_at=now,
            expires_at=expires_at,
            heartbeat_at=now,
            created_at=now,
            updated_at=now,
        )

        async with self._write_scope(factory), factory() as s:
            s.add(row)
            try:
                await s.commit()
            except IntegrityError:
                await s.rollback()
                async with factory() as lookup_db:
                    existing_id = await lookup_db.scalar(
                        select(AutomationSession.id)
                        .where(
                            AutomationSession.application_id == application_id,
                            AutomationSession.state.in_([st.value for st in ACTIVE_STATES]),
                        )
                        .limit(1)
                    )
                    await lookup_db.commit()
                logger.info(
                    "captcha_handoff_race_suppressed application_id=%s existing_session=%s",
                    application_id,
                    existing_id,
                )
                return (existing_id if isinstance(existing_id, str) else None), False

        await self._cas_update(
            factory,
            session_id,
            AutomationSessionState.RUNNING,
            expected_states={AutomationSessionState.PENDING},
        )

        screenshot_key: str | None = None
        try:
            png_bytes = await asyncio.wait_for(
                page.screenshot(type="png", full_page=False), timeout=10.0
            )
            if storage is not None:
                key = f"captcha/{user_id}/{session_id}/initial.png"
                screenshot_key = await asyncio.wait_for(
                    storage.upload_bytes(key, png_bytes, "image/png"), timeout=10.0
                )
        except Exception as exc:  # noqa: BLE001 - intentional best-effort resilience boundary
            screenshot_key = None
            logger.warning(
                "captcha_initial_screenshot_failed session_id=%s error=%s",
                session_id,
                redact_urls(str(exc), 120),
            )

        merged_missing = sorted({*initial_missing, "captcha_required"})
        app_update_ok = False
        async with self._write_scope(factory), factory() as s:
            fresh_app = await s.get(Application, application_id)
            if fresh_app is not None and fresh_app.missing_fields is not None:
                merged_missing = sorted(
                    {*list(fresh_app.missing_fields), "captcha_required"}
                )
            handoff_app_values: dict[str, Any] = {
                "status": PipelineStatus.NEEDS_INPUT.value,
                "missing_fields": merged_missing,
                "updated_at": datetime.now(UTC),
            }
            if stage == "post_submit":
                # Submit was already clicked before a post-submit handoff exists.
                handoff_app_values["submit_attempted"] = True
                handoff_app_values["submit_attempted_at"] = func.coalesce(
                    Application.submit_attempted_at, now
                )
            upd = await s.execute(
                update(Application)
                .where(
                    Application.id == application_id,
                    Application.submitted_at.is_(None),
                    Application.status != PipelineStatus.SUBMITTED.value,
                )
                .values(**handoff_app_values)
            )
            app_update_ok = isinstance(upd, CursorResult) and upd.rowcount == 1
            await s.commit()

        if not app_update_ok:
            await self._cas_safe(
                factory,
                session_id,
                AutomationSessionState.INTERRUPTED,
                extra_values={"failure_category": "application_already_submitted"},
            )
            await self._sync_application_after_non_success(
                factory, session_id, "application_already_submitted"
            )
            logger.info(
                "captcha_handoff_aborted_already_submitted session_id=%s application_id=%s",
                session_id,
                application_id,
            )
            return session_id, False

        handoff_logs = [
            _make_log(
                user_id=user_id,
                application_id=application_id,
                level=LogLevel.WARNING,
                event=ApplicationEvent.CAPTCHA_DETECTED,
                detail=(
                    f"session_id={session_id} provider={detection.provider.value} stage={stage} "
                    f"target={sanitize_url(target_url)} "
                    f"indicators={','.join(detection.indicators)[:200]}"
                ),
            ),
            _make_log(
                user_id=user_id,
                application_id=application_id,
                level=LogLevel.INFO,
                event=ApplicationEvent.CAPTCHA_HANDOFF_STARTED,
                detail=(
                    f"session_id={session_id} state={AutomationSessionState.WAITING_FOR_CAPTCHA.value} "
                    f"expires_at={expires_at.isoformat()}"
                ),
            ),
        ]
        try:
            await self._cas_update(
                factory,
                session_id,
                AutomationSessionState.WAITING_FOR_CAPTCHA,
                expected_states={AutomationSessionState.RUNNING},
                extra_values={"screenshot_key": screenshot_key},
                logs=handoff_logs,
            )
        except InvalidStateTransitionError:
            return session_id, False

        live = LiveCaptchaSession(
            session_id=session_id,
            user_id=user_id,
            application_id=application_id,
            browser=browser,
            context=context,
            page=page,
            playwright=playwright,
            storage=storage,
            target_url=target_url,
            submit_selector=submit_selector,
            stage=stage,
            resume_callback=resume_callback,
            post_submit_inspector=post_submit_inspector,
            session_factory=factory,
        )
        self._attach_lifecycle_listeners(live)

        try:
            self._runtime.register_local(live)
            live.task = asyncio.create_task(
                self._run_session_loop(live, mail_sender=mail_sender),
                name=f"captcha-session-{session_id}",
            )
            live.task.add_done_callback(
                lambda t: self._on_session_task_done(t, live, factory)
            )
        except Exception:  # noqa: BLE001 - intentional best-effort resilience boundary
            self._runtime.unregister_local(session_id, live)
            await self._cas_safe(
                factory,
                session_id,
                AutomationSessionState.INTERRUPTED,
                extra_values={"failure_category": "workflow_interrupted"},
            )
            await self._sync_application_after_non_success(
                factory, session_id, "workflow_interrupted"
            )
            return session_id, False

        application.status = PipelineStatus.NEEDS_INPUT.value
        application.missing_fields = merged_missing
        if stage == "post_submit":
            application.submit_attempted = True
        logger.info(
            "captcha_handoff_started session_id=%s application_id=%s provider=%s stage=%s owner=%s",
            session_id,
            application_id,
            detection.provider.value,
            stage,
            self._runtime.instance_id,
        )
        return session_id, True

    def _on_session_task_done(
        self,
        task: asyncio.Task[None],
        live: LiveCaptchaSession,
        factory: async_sessionmaker[AsyncSession],
    ) -> None:
        self._runtime.unregister_local(live.session_id, live)
        if not live.resources_closed:
            close_task = ensure_live_close_task(live)
            close_task.add_done_callback(_consume_background_task_result)
        exc: BaseException | None = None
        try:
            exc = task.exception()
        except (asyncio.CancelledError, Exception):  # noqa: BLE001 - intentional best-effort resilience boundary
            exc = None
        if exc is not None:
            logger.error(
                "captcha_session_task_unexpected_exit session_id=%s error_type=%s",
                live.session_id,
                type(exc).__name__,
            )
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        async def _ensure_terminal() -> None:
            with suppress(Exception):
                row = await self._load_row(factory, live.session_id)
                if row is not None and AutomationSessionState(row.state) not in TERMINAL_STATES:
                    await self._mark_interrupted_best_effort(
                        factory, live.session_id, "workflow_interrupted"
                    )

        try:
            cleanup_task = loop.create_task(_ensure_terminal())
            self._background_tasks.add(cleanup_task)
            cleanup_task.add_done_callback(self._on_background_task_done)
        except RuntimeError:
            pass

    def _on_background_task_done(self, task: asyncio.Task[Any]) -> None:
        self._background_tasks.discard(task)
        if task.cancelled():
            return
        with suppress(Exception):
            task.exception()

    async def drain_background_tasks(self, timeout: float = 5.0) -> None:
        """Await outstanding background DB tasks on this loop before engine disposal."""
        loop = asyncio.get_running_loop()
        own_tasks = {t for t in self._background_tasks if t.get_loop() is loop}
        self._background_tasks.intersection_update(own_tasks)
        pending = [t for t in own_tasks if not t.done()]
        if not pending:
            return
        _done, still_pending = await asyncio.wait(pending, timeout=timeout)
        for task in still_pending:
            if not task.get_loop().is_closed():
                task.cancel()
        if still_pending:
            with suppress(TimeoutError):
                await asyncio.wait(still_pending, timeout=2.0)

    def _attach_lifecycle_listeners(self, live: LiveCaptchaSession) -> None:
        try:
            live.browser.on("disconnected", lambda *_args: live.disconnected.set())
        except Exception:  # noqa: BLE001 - intentional best-effort resilience boundary
            logger.debug("captcha_browser_disconnect_listener_unavailable")
        try:
            live.page.on("close", lambda *_args: live.page_closed.set())
        except Exception:  # noqa: BLE001 - intentional best-effort resilience boundary
            logger.debug("captcha_page_close_listener_unavailable")

    # ------------------------------------------------------------------
    # Public query / command operations (owner-scoped)
    # ------------------------------------------------------------------
    async def _get_owned_row(
        self, db: AsyncSession, session_id: str, user_id: str
    ) -> AutomationSession:
        row = await db.get(AutomationSession, session_id)
        if row is None or row.user_id != user_id:
            raise AutomationSessionNotFoundError("Automation session not found")
        return row

    async def _reconcile_if_needed(
        self, factory: async_sessionmaker[AsyncSession], row: AutomationSession
    ) -> AutomationSession:
        state = AutomationSessionState(row.state)
        if state not in ACTIVE_STATES:
            return row
        settings = get_settings()
        now = datetime.now(UTC)
        heartbeat_stale = (now - _as_utc(row.heartbeat_at)).total_seconds() > (
            settings.captcha_owner_heartbeat_timeout_seconds
        )
        local_missing = (
            row.owner_instance_id == self._runtime.instance_id
            and self._runtime.get_local(row.id) is None
            and (now - _as_utc(row.updated_at)).total_seconds() > 15.0
        )
        if heartbeat_stale or local_missing:
            reason = "owner_heartbeat_stale" if heartbeat_stale else "owner_task_missing"
            updated = await self._cas_safe(
                factory,
                row.id,
                AutomationSessionState.INTERRUPTED,
                extra_values={"failure_category": reason},
                logs=[
                    _make_log(
                        user_id=row.user_id,
                        application_id=row.application_id,
                        level=LogLevel.WARNING,
                        event=ApplicationEvent.CAPTCHA_INTERRUPTED,
                        detail=f"session_id={row.id} failure_category={reason} prior_state={state.value}",
                    )
                ],
            )
            if updated is not None and AutomationSessionState(updated.state) in TERMINAL_STATES:
                await self._sync_application_after_non_success(factory, row.id, reason)
                return updated
            return row
        return row

    async def get_session(
        self,
        *,
        bind: Any,
        session_id: str,
        user_id: str,
        storage: FileStorage | None = None,
    ) -> AutomationSession:
        factory = self._factory_from_bind(bind)
        async with factory() as db:
            row = await self._get_owned_row(db, session_id, user_id)
            await db.commit()
        row = await self._reconcile_if_needed(factory, row)
        await self._cleanup_retained_screenshot(factory, row, storage)
        return row

    async def list_for_application(
        self,
        *,
        bind: Any,
        application_id: str,
        user_id: str,
        state: AutomationSessionState | None = None,
        limit: int = 50,
        storage: FileStorage | None = None,
    ) -> list[AutomationSession]:
        factory = self._factory_from_bind(bind)
        async with factory() as db:
            owned_app = await db.scalar(
                select(Application.id).where(
                    Application.id == application_id, Application.user_id == user_id
                )
            )
            if owned_app is None:
                raise AutomationSessionNotFoundError("Application not found")
            stmt = select(AutomationSession).where(
                AutomationSession.application_id == application_id,
                AutomationSession.user_id == user_id,
            )
            if state is not None:
                stmt = stmt.where(AutomationSession.state == state.value)
            res = await db.execute(
                stmt.order_by(AutomationSession.created_at.desc()).limit(limit)
            )
            rows = list(res.scalars().all())
            await db.commit()
        return await self._postprocess_rows(factory, rows, storage)

    async def list_for_user(
        self,
        *,
        bind: Any,
        user_id: str,
        active_only: bool = False,
        state: AutomationSessionState | None = None,
        application_id: str | None = None,
        limit: int = 100,
        storage: FileStorage | None = None,
    ) -> list[AutomationSession]:
        factory = self._factory_from_bind(bind)
        async with factory() as db:
            stmt = select(AutomationSession).where(AutomationSession.user_id == user_id)
            if active_only:
                stmt = stmt.where(AutomationSession.state.in_([s.value for s in ACTIVE_STATES]))
            if state is not None:
                stmt = stmt.where(AutomationSession.state == state.value)
            if application_id is not None:
                stmt = stmt.where(AutomationSession.application_id == application_id)
            res = await db.execute(
                stmt.order_by(AutomationSession.created_at.desc()).limit(limit)
            )
            rows = list(res.scalars().all())
            await db.commit()
        return await self._postprocess_rows(factory, rows, storage)

    async def _postprocess_rows(
        self,
        factory: async_sessionmaker[AsyncSession],
        rows: list[AutomationSession],
        storage: FileStorage | None,
    ) -> list[AutomationSession]:
        out: list[AutomationSession] = []
        for row in rows:
            reconciled = await self._reconcile_if_needed(factory, row)
            await self._cleanup_retained_screenshot(factory, reconciled, storage)
            out.append(reconciled)
        return out

    async def _cleanup_retained_screenshot(
        self,
        factory: async_sessionmaker[AsyncSession],
        row: AutomationSession,
        storage: FileStorage | None,
    ) -> None:
        if storage is None or not row.screenshot_key:
            return
        if AutomationSessionState(row.state) not in TERMINAL_STATES:
            return
        retention = get_settings().captcha_screenshot_retention_seconds
        ref_ts = row.completed_at or row.updated_at
        if (datetime.now(UTC) - _as_utc(ref_ts)).total_seconds() < retention:
            return
        key = row.screenshot_key
        try:
            await storage.delete_object(key)
        except Exception:  # noqa: BLE001 - intentional best-effort resilience boundary
            logger.debug("captcha_screenshot_retention_delete_failed session_id=%s", row.id)
            return
        with suppress(Exception):
            async with self._write_scope(factory), factory() as db:
                await db.execute(
                    update(AutomationSession)
                    .where(AutomationSession.id == row.id)
                    .values(screenshot_key=None)
                )
                await db.commit()
            row.screenshot_key = None

    async def get_initial_snapshot(
        self,
        *,
        bind: Any,
        session_id: str,
        user_id: str,
        storage: FileStorage | None,
    ) -> bytes | None:
        if storage is None:
            return None
        async with self._factory_from_bind(bind)() as db:
            row = await self._get_owned_row(db, session_id, user_id)
        if not row.screenshot_key:
            return None
        try:
            return await asyncio.wait_for(
                storage.get_bytes(row.screenshot_key), timeout=10.0
            )
        except Exception:  # noqa: BLE001 - intentional best-effort resilience boundary
            return None

    async def get_screenshot_frame(
        self,
        *,
        bind: Any,
        session_id: str,
        user_id: str,
        enforce_throttle: bool = True,
    ) -> CapturedFrame:
        settings = get_settings()
        factory = self._factory_from_bind(bind)
        async with factory() as db:
            row = await self._get_owned_row(db, session_id, user_id)
        state = AutomationSessionState(row.state)
        if state not in {
            AutomationSessionState.WAITING_FOR_CAPTCHA,
            AutomationSessionState.VERIFYING,
        }:
            raise InvalidStateTransitionError(
                f"Live screenshots are unavailable in state {state.value}"
            )

        live = self._runtime.get_local(session_id)
        if live is not None:
            return await capture_live_screenshot(live, enforce_throttle=enforce_throttle)

        data = await self._runtime.send_relay_command(
            row.owner_instance_id,
            session_id,
            "screenshot",
            {},
            timeout=settings.captcha_command_timeout_seconds,
        )
        raw_b64 = data.get("image_b64")
        if not isinstance(raw_b64, str):
            raise CaptchaRelayError("Relay screenshot response missing image data")
        try:
            png = base64.b64decode(raw_b64.encode("ascii"), validate=True)
        except (binascii.Error, ValueError) as exc:
            raise CaptchaRelayError("Invalid base64 image in relay response") from exc
        width_raw = data.get("width", 1280)
        height_raw = data.get("height", 720)
        width = int(width_raw) if isinstance(width_raw, int | float) else 1280
        height = int(height_raw) if isinstance(height_raw, int | float) else 720
        return CapturedFrame(png_bytes=png, width=width, height=height)

    async def interact(
        self,
        *,
        bind: Any,
        session_id: str,
        user_id: str,
        request: CaptchaInteractionRequest,
    ) -> AutomationSession:
        settings = get_settings()
        factory = self._factory_from_bind(bind)
        async with factory() as db:
            row = await self._get_owned_row(db, session_id, user_id)
        if AutomationSessionState(row.state) != AutomationSessionState.WAITING_FOR_CAPTCHA:
            raise InvalidStateTransitionError(f"User input is not allowed in state {row.state}")

        live = self._runtime.get_local(session_id)
        try:
            if live is not None:
                await run_live_interaction(live, request)
            else:
                await self._runtime.send_relay_command(
                    row.owner_instance_id,
                    session_id,
                    "interact",
                    request.model_dump(mode="json"),
                    timeout=settings.captcha_command_timeout_seconds,
                )
        except BrowserDisconnectedError:
            await self._mark_interrupted_best_effort(factory, session_id, "browser_disconnected")
            raise InvalidStateTransitionError(
                "Browser session disconnected; start a new form run"
            ) from None
        return await self.get_session(bind=bind, session_id=session_id, user_id=user_id)

    async def request_verification(
        self, *, bind: Any, session_id: str, user_id: str
    ) -> AutomationSession:
        """CAS WAITING_FOR_CAPTCHA -> VERIFYING and wake owner. Idempotent for duplicates."""
        factory = self._factory_from_bind(bind)
        should_wake = False

        async with factory() as db:
            row = await self._get_owned_row(db, session_id, user_id)
        row = await self._reconcile_if_needed(factory, row)
        state = AutomationSessionState(row.state)

        if state == AutomationSessionState.COMPLETED:
            return row
        if state in {AutomationSessionState.VERIFYING, AutomationSessionState.RESUMING}:
            should_wake = True
            result_row = row
        elif state in TERMINAL_STATES:
            raise InvalidStateTransitionError(
                f"Cannot verify session in terminal state {state.value}"
            )
        elif state != AutomationSessionState.WAITING_FOR_CAPTCHA:
            raise InvalidStateTransitionError(
                f"Session is not ready for verification ({state.value})"
            )
        elif datetime.now(UTC) >= _as_utc(row.expires_at):
            await self._cas_safe(
                factory,
                session_id,
                AutomationSessionState.EXPIRED,
                extra_values={"failure_category": "verification_timeout"},
                logs=[
                    _make_log(
                        user_id=row.user_id,
                        application_id=row.application_id,
                        level=LogLevel.WARNING,
                        event=ApplicationEvent.CAPTCHA_EXPIRED,
                        detail=f"session_id={row.id} failure_category=verification_timeout attempts={row.verification_attempts}",
                    )
                ],
            )
            await self._sync_application_after_non_success(
                factory, session_id, "verification_timeout"
            )
            raise InvalidStateTransitionError("CAPTCHA verification window has expired")
        else:
            try:
                result_row = await self._cas_update(
                    factory,
                    session_id,
                    AutomationSessionState.VERIFYING,
                    expected_states={AutomationSessionState.WAITING_FOR_CAPTCHA},
                    extra_values={
                        "verification_attempts": AutomationSession.verification_attempts + 1,
                        "failure_category": None,
                    },
                    logs=[
                        _make_log(
                            user_id=row.user_id,
                            application_id=row.application_id,
                            level=LogLevel.INFO,
                            event=ApplicationEvent.CAPTCHA_VERIFY_STARTED,
                            detail=f"session_id={session_id} attempt={row.verification_attempts + 1}",
                        )
                    ],
                )
                should_wake = True
            except InvalidStateTransitionError:
                # Concurrent /verify won the CAS: return current state without side effects.
                current_row = await self._load_row(factory, session_id)
                if current_row is None:
                    raise AutomationSessionNotFoundError("Automation session not found") from None
                cstate = AutomationSessionState(current_row.state)
                if cstate == AutomationSessionState.COMPLETED:
                    return current_row
                if cstate in {AutomationSessionState.VERIFYING, AutomationSessionState.RESUMING}:
                    return current_row
                raise InvalidStateTransitionError(
                    f"Cannot verify session in state {cstate.value}"
                ) from None

        if should_wake:
            await self._wake_owner(result_row)
        return result_row

    async def cancel_session(
        self, *, bind: Any, session_id: str, user_id: str
    ) -> AutomationSession:
        factory = self._factory_from_bind(bind)
        async with factory() as db:
            row = await self._get_owned_row(db, session_id, user_id)

        state = AutomationSessionState(row.state)
        if state == AutomationSessionState.INTERRUPTED:
            updated_row = row
        elif state in TERMINAL_STATES:
            raise InvalidStateTransitionError(
                f"Cannot cancel session in terminal state {state.value}"
            )
        else:
            updated_row = await self._cas_update(
                factory,
                session_id,
                AutomationSessionState.INTERRUPTED,
                extra_values={"failure_category": "user_cancelled"},
                logs=[
                    _make_log(
                        user_id=row.user_id,
                        application_id=row.application_id,
                        level=LogLevel.WARNING,
                        event=ApplicationEvent.CAPTCHA_INTERRUPTED,
                        detail=f"session_id={session_id} failure_category=user_cancelled prior_state={state.value}",
                    )
                ],
            )

        live = self._runtime.get_local(session_id)
        if live is not None:
            live.stop_requested = True
            live.stop_reason = "user_cancelled"
            live.wake_event.set()
            live.frame_event.set()
        else:
            await self._runtime.send_relay_signal_best_effort(
                updated_row.owner_instance_id, session_id, "cancel"
            )
        if AutomationSessionState(updated_row.state) in TERMINAL_STATES:
            await self._sync_application_after_non_success(
                factory, session_id, "user_cancelled"
            )
        return updated_row

    async def _wake_owner(self, row: AutomationSession) -> None:
        live = self._runtime.get_local(row.id)
        if live is not None:
            live.wake_event.set()
            live.frame_event.set()
        else:
            await self._runtime.send_relay_signal_best_effort(
                row.owner_instance_id, row.id, "wake"
            )

    # ------------------------------------------------------------------
    # Supervised owner loop (only place page validation & resume execute)
    # ------------------------------------------------------------------
    async def _run_session_loop(
        self, live: LiveCaptchaSession, *, mail_sender: MailSender | None = None
    ) -> None:
        settings = get_settings()
        factory = live.session_factory
        session_id = live.session_id

        consecutive_db_errors = 0
        try:
            await self._send_notification_best_effort(live, mail_sender or self._mail_sender)
            while True:
                live.wake_event.clear()
                try:
                    row = await self._load_row(factory, session_id)
                    consecutive_db_errors = 0
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 - intentional best-effort resilience boundary
                    consecutive_db_errors += 1
                    logger.warning(
                        "captcha_session_db_poll_error session_id=%s consecutive=%d error=%s",
                        session_id,
                        consecutive_db_errors,
                        redact_urls(str(exc), 120),
                    )
                    if consecutive_db_errors >= 5:
                        logger.error(
                            "captcha_session_db_unreachable_closing session_id=%s",
                            session_id,
                        )
                        await self._mark_interrupted_best_effort(
                            factory, session_id, "database_unreachable"
                        )
                        break
                    with suppress(asyncio.CancelledError):
                        await asyncio.sleep(
                            min(2.0, settings.captcha_detection_poll_interval_seconds)
                        )
                    continue

                if row is None:
                    break
                state = AutomationSessionState(row.state)
                if state in TERMINAL_STATES:
                    break

                disconnected_reason = self._disconnect_reason(live)
                if disconnected_reason is not None:
                    await self._mark_interrupted_best_effort(factory, session_id, disconnected_reason)
                    break

                now = datetime.now(UTC)
                hard_cap_expired = (time.monotonic() - live.started_monotonic) >= (
                    settings.captcha_browser_session_timeout_seconds
                )
                deadline_passed = now >= _as_utc(row.expires_at)
                if deadline_passed or hard_cap_expired:
                    reason = "browser_session_timeout" if (hard_cap_expired and not deadline_passed) else "verification_timeout"
                    await self._expire_session(factory, row, reason)
                    break

                if live.stop_requested:
                    await self._mark_interrupted_best_effort(
                        factory, session_id, live.stop_reason
                    )
                    break

                await self._maybe_touch_heartbeat(live, row, now)

                if state in {AutomationSessionState.PENDING, AutomationSessionState.RUNNING}:
                    next_state = (
                        AutomationSessionState.RUNNING
                        if state == AutomationSessionState.PENDING
                        else AutomationSessionState.WAITING_FOR_CAPTCHA
                    )
                    with suppress(InvalidStateTransitionError):
                        await self._cas_update(factory, session_id, next_state)
                    continue

                if state == AutomationSessionState.VERIFYING:
                    keep_waiting = await self._handle_verifying(live)
                    if not keep_waiting:
                        break
                    continue

                remaining = max(0.05, (_as_utc(row.expires_at) - now).total_seconds())
                sleep_for = max(
                    0.05, min(settings.captcha_detection_poll_interval_seconds, remaining)
                )
                with suppress(TimeoutError):
                    await asyncio.wait_for(live.wake_event.wait(), timeout=sleep_for)
        except asyncio.CancelledError:
            await self._shield_interrupt(factory, session_id, "workflow_interrupted")
            raise
        except Exception as exc:  # noqa: BLE001 - intentional best-effort resilience boundary
            logger.error(
                "captcha_session_loop_error session_id=%s error_type=%s error=%s",
                session_id,
                type(exc).__name__,
                redact_urls(str(exc), 160),
            )
            await self._shield_interrupt(factory, session_id, "workflow_interrupted")
        finally:
            self._runtime.unregister_local(session_id, live)
            close_task = ensure_live_close_task(live)
            await wait_close_task_uninterruptible(close_task)

    def _disconnect_reason(self, live: LiveCaptchaSession) -> str | None:
        if live.disconnected.is_set() or not live.browser.is_connected():
            return "browser_disconnected"
        if live.page_closed.is_set() or live.page.is_closed():
            return "page_closed"
        return None

    async def _maybe_touch_heartbeat(
        self, live: LiveCaptchaSession, row: AutomationSession, now: datetime
    ) -> bool:
        settings = get_settings()
        interval = max(0.5, min(5.0, settings.captcha_owner_heartbeat_timeout_seconds / 4.0))
        if (now - _as_utc(row.heartbeat_at)).total_seconds() < interval:
            return False
        try:
            async with self._write_scope(live.session_factory), live.session_factory() as db:
                await db.execute(
                    update(AutomationSession)
                    .where(
                        AutomationSession.id == live.session_id,
                        AutomationSession.state.in_([s.value for s in ACTIVE_STATES]),
                    )
                    .values(heartbeat_at=now)
                )
                await db.commit()
            row.heartbeat_at = now
            return True
        except Exception:  # noqa: BLE001 - intentional best-effort resilience boundary
            return False

    async def _expire_session(
        self, factory: async_sessionmaker[AsyncSession], row: AutomationSession, reason: str
    ) -> None:
        state = AutomationSessionState(row.state)
        target = (
            AutomationSessionState.EXPIRED
            if state in {AutomationSessionState.WAITING_FOR_CAPTCHA, AutomationSessionState.VERIFYING}
            else AutomationSessionState.FAILED
        )
        await self._cas_safe(
            factory,
            row.id,
            target,
            extra_values={"failure_category": reason},
            logs=[
                _make_log(
                    user_id=row.user_id,
                    application_id=row.application_id,
                    level=LogLevel.WARNING,
                    event=ApplicationEvent.CAPTCHA_EXPIRED,
                    detail=f"session_id={row.id} failure_category={reason} prior_state={state.value} attempts={row.verification_attempts}",
                )
            ],
        )
        await self._sync_application_after_non_success(factory, row.id, reason)
        logger.info(
            "captcha_session_expired session_id=%s failure_category=%s prior_state=%s target=%s",
            row.id,
            reason,
            state.value,
            target.value,
        )

    async def _handle_verifying(self, live: LiveCaptchaSession) -> bool:
        """Validate on the live page and resume from checkpoint only if valid.

        Returns True to continue the loop (validation failed and returned to waiting, or
        external actor transitioned state), False when terminal (loop exits).
        """
        settings = get_settings()
        factory = live.session_factory
        session_id = live.session_id

        try:
            async with asyncio.timeout(settings.captcha_command_timeout_seconds * 3):
                await live.lock.acquire()
        except TimeoutError:
            return True

        try:
            row = await self._load_row(factory, session_id)
            if row is None:
                return False
            state = AutomationSessionState(row.state)
            if state != AutomationSessionState.VERIFYING or live.stop_requested:
                return state not in TERMINAL_STATES and not live.stop_requested

            disconn = self._disconnect_reason(live)
            if disconn is not None:
                await self._mark_interrupted_best_effort(factory, session_id, disconn)
                return False

            if datetime.now(UTC) >= _as_utc(row.expires_at):
                await self._expire_session(factory, row, "verification_timeout")
                return False

            checkpoint = row.checkpoint or {}
            stage = str(checkpoint.get("stage", live.stage))
            submit_selector = str(checkpoint.get("submit_selector", live.submit_selector))
            target_url = live.target_url
            event_prefix = str(checkpoint.get("event_prefix", "career_form"))

            validation_ok = False
            validation_reason = "validation_failed"
            validation_details: dict[str, Any] = {}
            try:
                outcome = await asyncio.wait_for(
                    validate_application_condition(
                        live.page,
                        stage,
                        submit_selector,
                        target_url,
                        live.post_submit_inspector,
                    ),
                    timeout=max(10.0, settings.captcha_command_timeout_seconds * 3),
                )
                validation_ok = outcome.ok
                validation_reason = outcome.reason
                validation_details = outcome.details
            except BrowserDisconnectedError:
                await self._mark_interrupted_best_effort(factory, session_id, "browser_disconnected")
                return False
            except CaptchaStillActiveError:
                validation_ok = False
                validation_reason = "captcha_challenge_still_active"
            except TimeoutError:
                validation_ok = False
                validation_reason = "validation_timed_out"
            except CaptchaDetectionError as exc:
                disconn_after = self._disconnect_reason(live)
                if disconn_after is not None:
                    await self._mark_interrupted_best_effort(factory, session_id, disconn_after)
                    return False
                validation_ok = False
                validation_reason = "validation_error"
                validation_details = {"error_type": type(exc).__name__}

            disconn = self._disconnect_reason(live)
            if disconn is not None:
                await self._mark_interrupted_best_effort(factory, session_id, disconn)
                return False

            fresh_check = await self._load_row(factory, session_id)
            if fresh_check is None:
                return False
            if AutomationSessionState(fresh_check.state) != AutomationSessionState.VERIFYING:
                return AutomationSessionState(fresh_check.state) not in TERMINAL_STATES

            if datetime.now(UTC) >= _as_utc(fresh_check.expires_at):
                await self._expire_session(factory, fresh_check, "verification_timeout")
                return False

            if not validation_ok:
                if row.verification_attempts >= settings.captcha_max_verification_attempts:
                    await self._cas_safe(
                        factory,
                        session_id,
                        AutomationSessionState.FAILED,
                        extra_values={"failure_category": "max_verification_attempts_exceeded"},
                        logs=[
                            _make_log(
                                user_id=row.user_id,
                                application_id=row.application_id,
                                level=LogLevel.ERROR,
                                event=ApplicationEvent.CAPTCHA_FAILED,
                                detail=f"session_id={session_id} failure_category=max_verification_attempts_exceeded attempts={row.verification_attempts} last_reason={validation_reason}",
                            )
                        ],
                    )
                    await self._sync_application_after_non_success(
                        factory, session_id, "max_verification_attempts_exceeded"
                    )
                    return False

                details_str = ",".join(
                    f"{k}={v}" for k, v in validation_details.items() if isinstance(v, int | bool)
                )
                updated_waiting = await self._cas_safe(
                    factory,
                    session_id,
                    AutomationSessionState.WAITING_FOR_CAPTCHA,
                    extra_values={"failure_category": validation_reason[:60]},
                    logs=[
                        _make_log(
                            user_id=row.user_id,
                            application_id=row.application_id,
                            level=LogLevel.WARNING,
                            event=ApplicationEvent.CAPTCHA_VERIFY_FAILED,
                            detail=f"session_id={session_id} attempt={row.verification_attempts} reason={validation_reason} {details_str}".strip(),
                        )
                    ],
                )
                logger.info(
                    "captcha_verify_failed session_id=%s attempt=%d reason=%s",
                    session_id,
                    row.verification_attempts,
                    validation_reason,
                )
                live.frame_event.set()
                return updated_waiting is not None

            # Validation passed: VERIFYING -> RESUMING (guarded by expected state CAS).
            now_verified = datetime.now(UTC)
            try:
                resuming_row = await self._cas_update(
                    factory,
                    session_id,
                    AutomationSessionState.RESUMING,
                    expected_states={AutomationSessionState.VERIFYING},
                    extra_values={"verified_at": now_verified, "failure_category": None},
                    logs=[
                        _make_log(
                            user_id=row.user_id,
                            application_id=row.application_id,
                            level=LogLevel.INFO,
                            event=ApplicationEvent.CAPTCHA_VERIFIED,
                            detail=f"session_id={session_id} attempt={row.verification_attempts} reason={validation_reason}",
                        ),
                        _make_log(
                            user_id=row.user_id,
                            application_id=row.application_id,
                            level=LogLevel.INFO,
                            event=ApplicationEvent.CAPTCHA_RESUME_STARTED,
                            detail=f"session_id={session_id} stage={stage}",
                        ),
                    ],
                )
            except InvalidStateTransitionError:
                # Lost race with cancel/timeout — never resume.
                latest = await self._load_row(factory, session_id)
                return (
                    latest is not None
                    and AutomationSessionState(latest.state) not in TERMINAL_STATES
                )

            disconn = self._disconnect_reason(live)
            if disconn is not None:
                await self._mark_interrupted_best_effort(factory, session_id, disconn)
                return False
            if live.stop_requested or datetime.now(UTC) >= _as_utc(resuming_row.expires_at):
                if datetime.now(UTC) >= _as_utc(resuming_row.expires_at):
                    await self._cas_safe(
                        factory,
                        session_id,
                        AutomationSessionState.FAILED,
                        extra_values={"failure_category": "verification_timeout"},
                        logs=[
                            _make_log(
                                user_id=row.user_id,
                                application_id=row.application_id,
                                level=LogLevel.WARNING,
                                event=ApplicationEvent.CAPTCHA_EXPIRED,
                                detail=f"session_id={session_id} failure_category=verification_timeout phase=pre_resume",
                            )
                        ],
                    )
                    await self._sync_application_after_non_success(
                        factory, session_id, "verification_timeout"
                    )
                else:
                    await self._mark_interrupted_best_effort(factory, session_id, "workflow_interrupted")
                return False

            try:
                fresh_app_for_check = await self._get_application_row(factory, live.application_id)
                if fresh_app_for_check is None:
                    raise CaptchaError("Application row not found for resume")
                if (
                    fresh_app_for_check.status == PipelineStatus.SUBMITTED.value
                    or fresh_app_for_check.submitted_at is not None
                ):
                    now_done = datetime.now(UTC)
                    await self._cas_safe(
                        factory,
                        session_id,
                        AutomationSessionState.COMPLETED,
                        extra_values={"completed_at": now_done, "failure_category": None},
                        logs=[
                            _make_log(
                                user_id=row.user_id,
                                application_id=row.application_id,
                                level=LogLevel.INFO,
                                event=ApplicationEvent.CAPTCHA_RESUMED,
                                detail=f"session_id={session_id} outcome=already_submitted_idempotent",
                            )
                        ],
                    )
                    return False

                async with factory() as s_db:
                    resume_app = await s_db.get(Application, live.application_id)
                    if resume_app is None:
                        raise CaptchaError("Application row not found for resume")
                    result = await asyncio.wait_for(
                        live.resume_callback(live.page, stage, s_db, resume_app),
                        timeout=settings.captcha_resume_timeout_seconds,
                    )

                if "captcha_required" in result.missing_fields:
                    raise CaptchaStillActiveError("captcha_required remained after resume")

                now_done = datetime.now(UTC)
                done_row = await self._cas_safe(
                    factory,
                    session_id,
                    AutomationSessionState.COMPLETED,
                    extra_values={"completed_at": now_done, "failure_category": None},
                    logs=[
                        _make_log(
                            user_id=row.user_id,
                            application_id=row.application_id,
                            level=LogLevel.INFO,
                            event=ApplicationEvent.CAPTCHA_RESUMED,
                            detail=f"session_id={session_id} application_status={result.status.value} event_prefix={event_prefix} filled_count={len(result.filled_fields)}",
                        )
                    ],
                )
                if done_row is None or AutomationSessionState(done_row.state) != (
                    AutomationSessionState.COMPLETED
                ):
                    # e.g. user_cancelled won the CAS during RESUMING: never leave app rerunnable
                    # if this resume attempt had already clicked submit.
                    await self._sync_application_after_non_success(
                        factory, session_id, "user_cancelled"
                    )
                elif result.status == PipelineStatus.NEEDS_VERIFICATION:
                    await self._sync_application_after_non_success(
                        factory,
                        session_id,
                        None,
                        allow_when_completed=True,
                        log_context=f"session_id={session_id} outcome=resume_unverified",
                    )
                logger.info(
                    "captcha_session_completed session_id=%s application_status=%s attempts=%d",
                    session_id,
                    result.status.value,
                    row.verification_attempts,
                )
                return False
            except asyncio.CancelledError:
                raise
            except CaptchaStillActiveError:
                await self._cas_safe(
                    factory,
                    session_id,
                    AutomationSessionState.FAILED,
                    extra_values={"failure_category": "captcha_reappeared"},
                    logs=[
                        _make_log(
                            user_id=row.user_id,
                            application_id=row.application_id,
                            level=LogLevel.WARNING,
                            event=ApplicationEvent.CAPTCHA_FAILED,
                            detail=f"session_id={session_id} failure_category=captcha_reappeared",
                        )
                    ],
                )
                await self._sync_application_after_non_success(
                    factory, session_id, "captcha_reappeared"
                )
                return False
            except BrowserDisconnectedError:
                await self._mark_interrupted_best_effort(factory, session_id, "browser_disconnected")
                return False
            except TimeoutError:
                await self._cas_safe(
                    factory,
                    session_id,
                    AutomationSessionState.FAILED,
                    extra_values={"failure_category": "resume_timeout"},
                    logs=[
                        _make_log(
                            user_id=row.user_id,
                            application_id=row.application_id,
                            level=LogLevel.ERROR,
                            event=ApplicationEvent.CAPTCHA_FAILED,
                            detail=f"session_id={session_id} failure_category=resume_timeout",
                        )
                    ],
                )
                await self._sync_application_after_non_success(
                    factory, session_id, "resume_timeout"
                )
                return False
            except Exception as exc:  # noqa: BLE001 - intentional best-effort resilience boundary
                logger.error(
                    "captcha_resume_exception session_id=%s error_type=%s error=%s",
                    session_id,
                    type(exc).__name__,
                    redact_urls(str(exc), 160),
                )
                await self._cas_safe(
                    factory,
                    session_id,
                    AutomationSessionState.FAILED,
                    extra_values={"failure_category": "resume_failed"},
                    logs=[
                        _make_log(
                            user_id=row.user_id,
                            application_id=row.application_id,
                            level=LogLevel.ERROR,
                            event=ApplicationEvent.CAPTCHA_FAILED,
                            detail=f"session_id={session_id} failure_category=resume_failed error_type={type(exc).__name__}",
                        )
                    ],
                )
                await self._sync_application_after_non_success(
                    factory, session_id, "resume_failed"
                )
                return False
        finally:
            live.lock.release()

    async def _get_application_row(
        self, factory: async_sessionmaker[AsyncSession], application_id: str
    ) -> Application | None:
        async with self._write_scope(factory), factory() as db:
            row = await db.get(Application, application_id)
            await db.commit()
            return row

    async def _sync_application_after_non_success(
        self,
        factory: async_sessionmaker[AsyncSession],
        session_id: str,
        reason_code: str | None,
        *,
        allow_when_completed: bool = False,
        log_context: str = "",
    ) -> None:
        """Best-effort application guard sync when a session ends without confirmed submit.

        Never raises, never mutates session state, never downgrades a submitted app.
        Only enforces needs_verification when submit_attempted is (or for post_submit
        stage must be) set on a non-submitted application; pre-submit sessions whose
        submit_attempted is False keep their rerunnable state untouched.
        """
        try:
            async with self._write_scope(factory), factory() as db:
                srow = await db.get(AutomationSession, session_id)
                if srow is None:
                    await db.commit()
                    return
                sstate = AutomationSessionState(srow.state)
                if sstate not in TERMINAL_STATES:
                    await db.commit()
                    return
                if sstate == AutomationSessionState.COMPLETED and not allow_when_completed:
                    await db.commit()
                    return
                stage = str((srow.checkpoint or {}).get("stage", ""))
                application_id = srow.application_id
                ctx = log_context or (
                    f"session_id={session_id} session_state={sstate.value} stage={stage}"
                )
                await persist_needs_verification(
                    db,
                    application_id,
                    reason_code,
                    mark_attempt_if_missing=(stage == "post_submit"),
                    log_context=ctx,
                )
        except Exception as exc:  # noqa: BLE001 - best-effort guard must never mask session outcome
            logger.debug(
                "captcha_app_guard_sync_skipped session_id=%s error=%s",
                session_id,
                redact_urls(str(exc), 120),
            )

    async def _mark_interrupted_best_effort(
        self,
        factory: async_sessionmaker[AsyncSession],
        session_id: str,
        reason: str,
    ) -> None:
        try:
            irow = await self._cas_safe(
                factory,
                session_id,
                AutomationSessionState.INTERRUPTED,
                extra_values={"failure_category": reason[:60]},
                logs=[
                    _make_log(
                        user_id="",
                        application_id="",
                        level=LogLevel.WARNING,
                        event=ApplicationEvent.CAPTCHA_INTERRUPTED,
                        detail=f"session_id={session_id} failure_category={reason[:60]}",
                    )
                ],
            )
            if irow is not None and AutomationSessionState(irow.state) in TERMINAL_STATES:
                await self._sync_application_after_non_success(
                    factory, session_id, reason[:60]
                )
            logger.info("captcha_session_interrupted session_id=%s reason=%s", session_id, reason)
        except Exception as exc:  # noqa: BLE001 - intentional best-effort resilience boundary
            logger.debug(
                "captcha_interrupt_persist_skipped session_id=%s error=%s",
                session_id,
                redact_urls(str(exc), 120),
            )

    async def _shield_interrupt(
        self,
        factory: async_sessionmaker[AsyncSession],
        session_id: str,
        reason: str,
    ) -> None:
        """Persist INTERRUPTED on task cancellation without blocking loop shutdown."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        worker = asyncio.create_task(
            self._mark_interrupted_best_effort(factory, session_id, reason)
        )
        deadline = time.monotonic() + 3.0
        try:
            while not worker.done() and time.monotonic() < deadline:
                try:
                    await asyncio.shield(worker)
                except asyncio.CancelledError:
                    continue
                except Exception:  # noqa: BLE001
                    break
        finally:
            if not worker.done():
                worker.cancel()
                worker.add_done_callback(
                    lambda t: None if t.cancelled() else t.exception()
                )

    async def _send_notification_best_effort(
        self, live: LiveCaptchaSession, mail_sender: MailSender | None
    ) -> None:
        settings = get_settings()
        sender = mail_sender or get_mail_sender()
        review_url = f"{settings.frontend_url.rstrip('/')}/captcha/{live.session_id}"
        try:
            async with self._write_scope(live.session_factory), live.session_factory() as db:
                user = await db.get(User, live.user_id)
                await db.commit()
            if user is None or not user.email:
                logger.info("captcha_notification_skipped_no_user session_id=%s", live.session_id)
                return
            timeout_min = max(1, round(settings.captcha_verification_timeout_seconds / 60.0))
            message = OutgoingEmail(
                to_email=user.email,
                from_email=settings.smtp_from_email,
                subject=f"Action required: complete CAPTCHA verification ({live.session_id[:8]})",
                body=(
                    "An application workflow has paused for human CAPTCHA verification.\n\n"
                    f"Session ID: {live.session_id}\n"
                    f"Time limit: ~{timeout_min} minutes (timed-out verifications never auto-resume)\n\n"
                    f"Open the secure verification console to complete it manually:\n{review_url}\n\n"
                    "If you do not complete verification in time, the session will expire without resuming."
                ),
                attachments=[],
            )
            await asyncio.wait_for(
                sender.send(message), timeout=settings.captcha_notification_timeout_seconds
            )
            logger.info(
                "captcha_notification_sent session_id=%s user_id=%s", live.session_id, live.user_id
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - intentional best-effort resilience boundary
            logger.warning(
                "captcha_notification_failed session_id=%s error_type=%s",
                live.session_id,
                type(exc).__name__,
            )
            with suppress(Exception):
                async with live.session_factory() as db:
                    db.add(
                        _make_log(
                            user_id=live.user_id,
                            application_id=live.application_id,
                            level=LogLevel.WARNING,
                            event=ApplicationEvent.CAPTCHA_NOTIFICATION_FAILED,
                            detail=f"session_id={live.session_id} error_type={type(exc).__name__}",
                        )
                    )
                    await db.commit()


orchestrator = CaptchaOrchestrator()


def get_captcha_orchestrator() -> CaptchaOrchestrator:
    return orchestrator
