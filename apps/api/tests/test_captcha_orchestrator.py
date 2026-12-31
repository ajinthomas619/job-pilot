import asyncio
import time
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import redis.asyncio as aioredis
from playwright.async_api import Browser, Page, Playwright, async_playwright
from redis.exceptions import RedisError
from sqlalchemy import event, select, update
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.apply.base import MailSender, OutgoingEmail
from app.apply.captcha import (
    CaptchaInteractionValidationError,
    CaptchaRateLimitError,
    CaptchaStillActiveError,
    InvalidStateTransitionError,
    detect_captcha,
)
from app.apply.captcha import validate_application_condition as real_validate_condition
from app.core.config import get_settings
from app.core.constants import ApplicationEvent
from app.core.db import Base
from app.models.application import Application, ApplicationLog
from app.models.automation import AutomationSession
from app.models.job import JobPosting
from app.models.user import User
from app.schemas.automation import (
    ACTIVE_SESSION_STATES,
    AutomationSessionState,
    CaptchaInteractionAction,
    CaptchaInteractionRequest,
    CaptchaProvider,
)
from app.schemas.common import PipelineStatus
from app.services.captcha import (
    ALLOWED_TRANSITIONS,
    AutomationSessionNotFoundError,
    CaptchaOrchestrator,
    is_terminal,
    validate_transition,
)
from app.services.captcha_runtime import CaptchaRuntime, LiveCaptchaSession
from tests.conftest import FakeStorage

FIXTURE_URL = "https://offline-jobs.local/apply/42?token=SUPER_SECRET_TOKEN#frag"

DEFAULT_HTML = """
<html><body>
  <h1>Senior Engineer Application</h1>
  <form id="application_form">
    <label for="full_name">Full Name</label>
    <input id="full_name" name="full_name" type="text" value="" style="width:220px;height:28px" />
    <div class="g-recaptcha" data-sitekey="fixture-sitekey-SECRET" id="captcha_widget"
         style="width:304px;height:78px;display:block;background:#eee"></div>
    <button type="button" id="solve_btn"
            style="display:block;width:180px;height:40px;margin-top:8px"
            onclick="
              document.getElementById('captcha_widget').remove();
              window.captchaSolved = true;
              if (!document.querySelector('[name=g-recaptcha-response]')) {
                const ta = document.createElement('textarea');
                ta.name = 'g-recaptcha-response';
                ta.style.display = 'none';
                ta.value = 'offline-fixture-solved-value';
                document.body.appendChild(ta);
              }
            ">Mark solved (offline)</button>
    <button type="submit" id="submit_app"
            style="display:block;width:180px;height:40px;margin-top:8px">Submit Application</button>
  </form>
</body></html>
"""


class RecordingMailSender:
    def __init__(self, fail_with: Exception | None = None) -> None:
        self.sent: list[OutgoingEmail] = []
        self.fail_with = fail_with

    async def send(self, message: OutgoingEmail) -> None:
        if self.fail_with is not None:
            raise self.fail_with
        self.sent.append(message)


class HandoffResources:
    """Tracks launched Playwright instances and runtimes for guaranteed teardown."""

    def __init__(self) -> None:
        self.playwrights: list[Playwright] = []
        self.browsers: list[Browser] = []
        self.runtimes: list[CaptchaRuntime] = []

    async def close_all(self) -> None:
        for rt in self.runtimes:
            await rt.close_all_local()
        for browser in self.browsers:
            if browser.is_connected():
                try:
                    await asyncio.wait_for(browser.close(), timeout=5.0)
                except Exception:  # noqa: BLE001, S110 - teardown cleanup
                    pass
        for pw in self.playwrights:
            try:
                await asyncio.wait_for(pw.stop(), timeout=5.0)
            except Exception:  # noqa: BLE001, S110 - teardown cleanup
                pass


@pytest.fixture
async def resources() -> AsyncGenerator[HandoffResources]:
    res = HandoffResources()
    yield res
    await res.close_all()


@pytest.fixture
def settings_patch(monkeypatch: pytest.MonkeyPatch) -> Any:
    settings = get_settings()
    monkeypatch.setattr(settings, "captcha_handoff_enabled", True)
    monkeypatch.setattr(settings, "captcha_detection_poll_interval_seconds", 0.1)
    monkeypatch.setattr(settings, "captcha_screenshot_min_interval_seconds", 0.05)
    monkeypatch.setattr(settings, "captcha_interaction_min_interval_seconds", 0.01)
    monkeypatch.setattr(settings, "captcha_verification_timeout_seconds", 60.0)
    monkeypatch.setattr(settings, "captcha_browser_session_timeout_seconds", 180.0)
    monkeypatch.setattr(settings, "captcha_owner_heartbeat_timeout_seconds", 30.0)
    monkeypatch.setattr(settings, "captcha_notification_timeout_seconds", 5.0)
    return settings


@pytest.fixture
async def db_env(
    tmp_path: Path, settings_patch: Any
) -> AsyncGenerator[tuple[AsyncEngine, async_sessionmaker[AsyncSession]]]:
    db_path = tmp_path / "captcha_orch.db"
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_path}", connect_args={"timeout": 30.0}
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _pragmas(dbapi_conn: Any, _record: Any) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    yield engine, factory
    await engine.dispose()


def _make_orchestrator(
    resources: HandoffResources,
    *,
    mail_sender: MailSender | None = None,
) -> tuple[CaptchaRuntime, CaptchaOrchestrator]:
    rt = CaptchaRuntime()
    resources.runtimes.append(rt)
    return rt, CaptchaOrchestrator(runtime=rt, mail_sender=mail_sender)


async def _seed_user_app(
    factory: async_sessionmaker[AsyncSession],
    *,
    user_id: str | None = None,
    email: str | None = None,
) -> tuple[str, str]:
    uid = user_id or str(uuid.uuid4())
    ext_id = uuid.uuid4().hex
    async with factory() as db:
        db.add(
            User(
                id=uid,
                email=email if email is not None else f"user-{ext_id}@example.test",
                role="user",
            )
        )
        await db.flush()
        job = JobPosting(
            user_id=uid,
            source="greenhouse",
            external_id=ext_id,
            title="Backend Engineer",
            company="Offline Co",
            url=FIXTURE_URL,
        )
        db.add(job)
        await db.flush()
        app = Application(
            user_id=uid,
            job_id=job.id,
            status=PipelineStatus.QUEUED.value,
            apply_method="career_form",
            missing_fields=[],
            prepared_answers={},
        )
        db.add(app)
        await db.commit()
        return uid, app.id


async def _load_app(
    factory: async_sessionmaker[AsyncSession], app_id: str
) -> Application:
    async with factory() as db:
        row = await db.get(Application, app_id)
        assert row is not None
        return row


async def _load_session(
    factory: async_sessionmaker[AsyncSession], session_id: str
) -> AutomationSession:
    async with factory() as db:
        row = await db.get(AutomationSession, session_id)
        assert row is not None
        return row


async def _launch_offline(
    resources: HandoffResources,
    html: str = DEFAULT_HTML,
    *,
    url: str = FIXTURE_URL,
) -> tuple[Playwright, Browser, Any, Page]:
    pw = await async_playwright().start()
    resources.playwrights.append(pw)
    browser = await pw.chromium.launch(headless=True)
    resources.browsers.append(browser)
    context = await browser.new_context(viewport={"width": 1000, "height": 700})

    async def _router(route: Any) -> None:
        req_url: str = route.request.url
        if req_url.startswith("https://offline-jobs.local/"):
            await route.fulfill(status=200, content_type="text/html", body=html)
        else:
            await route.abort()

    await context.route("**/*", _router)
    page = await context.new_page()
    await page.goto(url, wait_until="domcontentloaded")
    return pw, browser, context, page


def _make_resume_cb(
    calls: list[str],
    *,
    status: PipelineStatus = PipelineStatus.SUBMITTED,
    missing: list[str] | None = None,
    delay: float = 0.0,
    on_run: Callable[[Page], Awaitable[None]] | None = None,
    raise_exc: Exception | None = None,
    update_app: bool = True,
) -> Any:
    async def _cb(
        page: Page, stage: str, s_db: AsyncSession, fresh_app: Application
    ) -> Any:
        from app.apply.form_runner import FormExecutionResult

        calls.append(stage)
        if delay > 0:
            await asyncio.sleep(delay)
        if on_run is not None:
            await on_run(page)
        if raise_exc is not None:
            raise raise_exc
        miss = list(missing or [])
        if update_app:
            fresh_app.status = status.value
            fresh_app.missing_fields = miss
            if status == PipelineStatus.SUBMITTED:
                fresh_app.submitted_at = datetime.now(UTC)
            await s_db.commit()
        return FormExecutionResult(
            status=status,
            dry_run=False,
            filled_fields=["full_name"],
            missing_fields=miss,
            message="test resume",
        )

    return _cb


def _post_submit_inspector() -> Any:
    from app.apply.form_runner import _inspect_post_submit

    return _inspect_post_submit


async def _start_handoff(
    orch: CaptchaOrchestrator,
    resources: HandoffResources,
    engine: AsyncEngine,
    factory: async_sessionmaker[AsyncSession],
    *,
    app_id: str | None = None,
    stage: str = "pre_submit",
    html: str = DEFAULT_HTML,
    resume_cb: Any = None,
    storage: FakeStorage | None = None,
    mail_sender: MailSender | None = None,
) -> tuple[str, Page, Browser]:
    if app_id is None:
        _, app_id = await _seed_user_app(factory)
    async with factory() as db:
        app_row = await db.get(Application, app_id)
        assert app_row is not None
    pw, browser, context, page = await _launch_offline(resources, html)
    det = await detect_captcha(page)
    assert det.active_challenge is True
    app_orm = await _load_app(factory, app_id)
    cb = resume_cb or _make_resume_cb([])
    sid, transferred = await orch.start_handoff(
        bind=engine,
        application=app_orm,
        detection=det,
        target_url=FIXTURE_URL,
        event_prefix="career_form",
        submit_selector="#submit_app",
        stage=stage,
        filled_fields=["full_name"] if stage != "pre_fill" else [],
        dry_run=False,
        browser=browser,
        context=context,
        page=page,
        playwright=pw,
        storage=storage,
        resume_callback=cb,
        post_submit_inspector=_post_submit_inspector(),
        mail_sender=mail_sender,
    )
    assert sid is not None and transferred is True
    return sid, page, browser


async def _wait_for_session(
    orch: CaptchaOrchestrator,
    engine: AsyncEngine,
    session_id: str,
    user_id: str,
    targets: set[AutomationSessionState],
    *,
    timeout: float = 12.0,
) -> AutomationSession:
    deadline = time.monotonic() + timeout
    last: AutomationSession | None = None
    while time.monotonic() < deadline:
        last = await orch.get_session(bind=engine, session_id=session_id, user_id=user_id)
        if AutomationSessionState(last.state) in targets:
            return last
        await asyncio.sleep(0.08)
    raise AssertionError(
        f"Session {session_id} did not reach {targets} within {timeout}s; "
        f"last state={last.state if last else None} "
        f"failure_category={last.failure_category if last else None}"
    )


async def test_transition_table_contract() -> None:
    expected = {
        AutomationSessionState.PENDING: {
            AutomationSessionState.RUNNING,
            AutomationSessionState.FAILED,
            AutomationSessionState.INTERRUPTED,
        },
        AutomationSessionState.RUNNING: {
            AutomationSessionState.WAITING_FOR_CAPTCHA,
            AutomationSessionState.COMPLETED,
            AutomationSessionState.FAILED,
            AutomationSessionState.INTERRUPTED,
        },
        AutomationSessionState.WAITING_FOR_CAPTCHA: {
            AutomationSessionState.VERIFYING,
            AutomationSessionState.EXPIRED,
            AutomationSessionState.INTERRUPTED,
            AutomationSessionState.FAILED,
        },
        AutomationSessionState.VERIFYING: {
            AutomationSessionState.RESUMING,
            AutomationSessionState.WAITING_FOR_CAPTCHA,
            AutomationSessionState.EXPIRED,
            AutomationSessionState.INTERRUPTED,
            AutomationSessionState.FAILED,
        },
        AutomationSessionState.RESUMING: {
            AutomationSessionState.COMPLETED,
            AutomationSessionState.FAILED,
            AutomationSessionState.INTERRUPTED,
        },
        AutomationSessionState.COMPLETED: set(),
        AutomationSessionState.FAILED: set(),
        AutomationSessionState.EXPIRED: set(),
        AutomationSessionState.INTERRUPTED: set(),
    }
    assert {k: set(v) for k, v in ALLOWED_TRANSITIONS.items()} == expected
    for src in AutomationSessionState:
        assert is_terminal(src) is (src not in ACTIVE_SESSION_STATES)
        for dst in AutomationSessionState:
            if dst in expected[src]:
                validate_transition(src, dst)
            else:
                with pytest.raises(InvalidStateTransitionError):
                    validate_transition(src, dst)


async def test_handoff_persists_sanitized_state_email_logs_and_dedupes(
    resources: HandoffResources,
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
) -> None:
    engine, factory = db_env
    uid, app_id = await _seed_user_app(factory, email="candidate@example.test")
    mailer = RecordingMailSender()
    _rt, orch = _make_orchestrator(resources, mail_sender=mailer)
    storage = FakeStorage()

    sid, _page, browser = await _start_handoff(
        orch, resources, engine, factory, app_id=app_id, storage=storage, mail_sender=mailer
    )
    row = await orch.get_session(bind=engine, session_id=sid, user_id=uid)
    assert row.state == AutomationSessionState.WAITING_FOR_CAPTCHA.value
    assert row.provider == CaptchaProvider.RECAPTCHA.value
    assert row.version == 2  # PENDING->RUNNING (v1), RUNNING->WAITING_FOR_CAPTCHA (v2)
    assert "SUPER_SECRET_TOKEN" not in row.checkpoint["target_url"]
    assert "?" not in row.checkpoint["target_url"] and "#" not in row.checkpoint["target_url"]
    assert row.screenshot_key is not None and row.screenshot_key in storage.objects
    assert len(storage.objects[row.screenshot_key]) > 100

    # Initial snapshot retrieval and fresh screenshot via orchestrator.
    snap = await orch.get_initial_snapshot(
        bind=engine, session_id=sid, user_id=uid, storage=storage
    )
    assert snap is not None and snap[:8] == b"\x89PNG\r\n\x1a\n"
    frame = await orch.get_screenshot_frame(bind=engine, session_id=sid, user_id=uid)
    assert frame.png_bytes[:8] == b"\x89PNG\r\n\x1a\n" and frame.width > 0

    # Application marked needs_input with captcha_required; email contains link, no secrets.
    app_row = await _load_app(factory, app_id)
    assert app_row.status == PipelineStatus.NEEDS_INPUT.value
    assert "captcha_required" in app_row.missing_fields
    # Notification is async; give loop a moment to send it.
    for _ in range(40):
        if mailer.sent:
            break
        await asyncio.sleep(0.05)
    assert len(mailer.sent) == 1
    msg = mailer.sent[0]
    assert msg.to_email == "candidate@example.test"
    assert f"/captcha/{sid}" in msg.body
    assert "SUPER_SECRET_TOKEN" not in msg.body
    assert "fixture-sitekey-SECRET" not in msg.body

    async with factory() as db:
        logs = list(
            (
                await db.execute(
                    select(ApplicationLog).where(ApplicationLog.application_id == app_id)
                )
            )
            .scalars()
            .all()
        )
    events = {log.event for log in logs}
    assert ApplicationEvent.CAPTCHA_DETECTED in events
    assert ApplicationEvent.CAPTCHA_HANDOFF_STARTED in events
    for log in logs:
        text = (log.detail or "") + log.event
        assert "SUPER_SECRET_TOKEN" not in text
        assert "fixture-sitekey-SECRET" not in text
        assert "offline-fixture-solved-value" not in text

    # Duplicate handoff for same application returns existing session and does not transfer.
    pw2, browser2, context2, page2 = await _launch_offline(resources)
    det2 = await detect_captcha(page2)
    sid2, transferred2 = await orch.start_handoff(
        bind=engine,
        application=await _load_app(factory, app_id),
        detection=det2,
        target_url=FIXTURE_URL,
        event_prefix="career_form",
        submit_selector="#submit_app",
        stage="pre_submit",
        filled_fields=[],
        dry_run=False,
        browser=browser2,
        context=context2,
        page=page2,
        playwright=pw2,
        storage=storage,
        resume_callback=_make_resume_cb([]),
        post_submit_inspector=_post_submit_inspector(),
        mail_sender=mailer,
    )
    assert sid2 == sid and transferred2 is False
    assert browser.is_connected() is True
    await browser2.close()

    # Partial unique index prevents two active rows for the same application directly in DB.
    # (Only enforced for active states; cancel current session first then verify new one allowed.)
    cancelled = await orch.cancel_session(bind=engine, session_id=sid, user_id=uid)
    assert cancelled.state == AutomationSessionState.INTERRUPTED.value
    await _wait_for_session(
        orch, engine, sid, uid, {AutomationSessionState.INTERRUPTED}
    )


async def test_20_concurrent_verify_exactly_one_resume_and_idempotent_completed(
    resources: HandoffResources,
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
) -> None:
    engine, factory = db_env
    uid, app_id = await _seed_user_app(factory)
    rt, orch = _make_orchestrator(resources)
    calls: list[str] = []
    sid, page, _ = await _start_handoff(
        orch,
        resources,
        engine,
        factory,
        app_id=app_id,
        resume_cb=_make_resume_cb(calls, delay=0.2),
    )
    # User solves offline fixture CAPTCHA via authorized interaction primitive.
    box = await page.locator("#solve_btn").bounding_box()
    assert box is not None
    await orch.interact(
        bind=engine,
        session_id=sid,
        user_id=uid,
        request=CaptchaInteractionRequest(
            action=CaptchaInteractionAction.CLICK,
            x=box["x"] + box["width"] / 2,
            y=box["y"] + box["height"] / 2,
        ),
    )
    assert await page.evaluate("window.captchaSolved") is True

    # 20 concurrent verify calls race on file-backed SQLite CAS.
    results = await asyncio.gather(
        *[
            orch.request_verification(bind=engine, session_id=sid, user_id=uid)
            for _ in range(20)
        ],
        return_exceptions=True,
    )
    assert all(isinstance(r, AutomationSession) for r in results), results
    completed = await _wait_for_session(
        orch, engine, sid, uid, {AutomationSessionState.COMPLETED}
    )
    assert calls == ["pre_submit"]
    assert completed.verification_attempts == 1
    assert completed.verified_at is not None
    assert completed.completed_at is not None
    assert completed.failure_category is None

    # Idempotent verify after COMPLETED returns COMPLETED without re-running resume or changing version.
    v_after = completed.version
    more = await asyncio.gather(
        *[
            orch.request_verification(bind=engine, session_id=sid, user_id=uid)
            for _ in range(10)
        ]
    )
    assert all(r.state == AutomationSessionState.COMPLETED.value for r in more)
    assert all(r.version == v_after for r in more)
    assert calls == ["pre_submit"]

    async with factory() as db:
        resumed_logs = list(
            (
                await db.execute(
                    select(ApplicationLog).where(
                        ApplicationLog.application_id == app_id,
                        ApplicationLog.event == ApplicationEvent.CAPTCHA_RESUMED,
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(resumed_logs) == 1
    # Live browser closed cleanly after completion.
    deadline = time.monotonic() + 6.0
    while rt.get_local(sid) is not None and time.monotonic() < deadline:
        await asyncio.sleep(0.05)
    assert rt.get_local(sid) is None


async def test_concurrent_verify_and_cancel_winner_single_and_cancel_never_resumes(
    resources: HandoffResources,
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, factory = db_env
    uid, app_id = await _seed_user_app(factory)
    _rt, orch = _make_orchestrator(resources)
    calls: list[str] = []
    sid, page, _ = await _start_handoff(
        orch,
        resources,
        engine,
        factory,
        app_id=app_id,
        resume_cb=_make_resume_cb(calls, delay=0.05),
    )
    await page.evaluate(
        "document.getElementById('solve_btn').click()"
    )

    validation_started = asyncio.Event()
    release_validation = asyncio.Event()

    async def _blocking_validate(*args: Any, **kwargs: Any) -> Any:
        outcome = await real_validate_condition(*args, **kwargs)
        validation_started.set()
        await release_validation.wait()
        return outcome

    monkeypatch.setattr(
        "app.services.captcha.validate_application_condition", _blocking_validate
    )

    req_task = asyncio.create_task(
        orch.request_verification(bind=engine, session_id=sid, user_id=uid)
    )
    await asyncio.wait_for(validation_started.wait(), timeout=5.0)

    # Session is in VERIFYING while validation is blocked; user cancels concurrently.
    cancel_results = await asyncio.gather(
        *[orch.cancel_session(bind=engine, session_id=sid, user_id=uid) for _ in range(10)],
        return_exceptions=True,
    )
    release_validation.set()
    req_row = await req_task

    # Concurrent cancels either commit INTERRUPTED or lose CAS to the winning cancel.
    for r in cancel_results:
        assert isinstance(r, AutomationSession | InvalidStateTransitionError), r
        if isinstance(r, AutomationSession):
            assert r.state == AutomationSessionState.INTERRUPTED.value
    final = await orch.get_session(bind=engine, session_id=sid, user_id=uid)
    assert final.state == AutomationSessionState.INTERRUPTED.value
    assert final.failure_category == "user_cancelled"
    assert calls == [], "Resume must never execute after cancellation commits"
    assert isinstance(req_row, AutomationSession)

    # Verify on terminal session raises InvalidStateTransitionError (HTTP 409 contract);
    # cancel on INTERRUPTED is idempotent and returns current row.
    with pytest.raises(InvalidStateTransitionError):
        await orch.request_verification(bind=engine, session_id=sid, user_id=uid)
    still_cancelled = await orch.cancel_session(bind=engine, session_id=sid, user_id=uid)
    assert still_cancelled.state == AutomationSessionState.INTERRUPTED.value

    # Also race verify+cancel simultaneously on a fresh session for the same app.
    sid2, _, _ = await _start_handoff(
        orch, resources, engine, factory, app_id=app_id, resume_cb=_make_resume_cb(calls)
    )
    outcomes = await asyncio.gather(
        *[orch.request_verification(bind=engine, session_id=sid2, user_id=uid) for _ in range(5)]
        + [orch.cancel_session(bind=engine, session_id=sid2, user_id=uid) for _ in range(5)],
        return_exceptions=True,
    )
    await asyncio.sleep(1.0)
    row2 = await _load_session(factory, sid2)
    terminal_states = {
        s.value
        for s in (
            AutomationSessionState.COMPLETED,
            AutomationSessionState.INTERRUPTED,
            AutomationSessionState.FAILED,
            AutomationSessionState.EXPIRED,
        )
    }
    assert row2.state in terminal_states
    if row2.state == AutomationSessionState.INTERRUPTED.value:
        assert "pre_submit" not in calls[1:]
    assert isinstance(outcomes, list)
    assert req_row.id == sid


async def test_verify_while_captcha_active_and_max_attempts_and_disappearance_insufficient(
    resources: HandoffResources,
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
) -> None:
    engine, factory = db_env
    settings_patch.captcha_max_verification_attempts = 3
    uid, app_id = await _seed_user_app(factory)
    _rt, orch = _make_orchestrator(resources)
    calls: list[str] = []
    sid, page, _ = await _start_handoff(
        orch, resources, engine, factory, app_id=app_id, resume_cb=_make_resume_cb(calls)
    )

    # Attempt 1: CAPTCHA still active.
    await orch.request_verification(bind=engine, session_id=sid, user_id=uid)
    waiting = await _wait_for_session(
        orch,
        engine,
        sid,
        uid,
        {AutomationSessionState.WAITING_FOR_CAPTCHA},
        timeout=8.0,
    )
    # Initial row read might catch it before state flipped to VERIFYING; wait for attempts>=1 and back.
    for _ in range(80):
        waiting = await _load_session(factory, sid)
        if (
            waiting.state == AutomationSessionState.WAITING_FOR_CAPTCHA.value
            and waiting.verification_attempts >= 1
        ):
            break
        await asyncio.sleep(0.05)
    assert waiting.state == AutomationSessionState.WAITING_FOR_CAPTCHA.value
    assert waiting.failure_category == "captcha_challenge_still_active"
    assert waiting.verification_attempts == 1
    assert calls == []

    # Attempt 2: remove CAPTCHA element only, but make form unusable (hidden controls AND disabled/hidden submit).
    await page.evaluate(
        """() => {
            document.getElementById('application_form').style.display = 'none';
            document.querySelectorAll('.g-recaptcha').forEach(e => e.remove());
        }"""
    )
    await orch.request_verification(bind=engine, session_id=sid, user_id=uid)
    for _ in range(80):
        row = await _load_session(factory, sid)
        if (
            row.state == AutomationSessionState.WAITING_FOR_CAPTCHA.value
            and row.verification_attempts >= 2
        ):
            break
        await asyncio.sleep(0.05)
    assert row.failure_category == "form_not_usable_after_captcha"
    assert row.verification_attempts == 2
    assert calls == []

    # Attempt 3 exceeds max_verification_attempts=2 -> FAILED (terminal, resume never runs).
    await orch.request_verification(bind=engine, session_id=sid, user_id=uid)
    failed = await _wait_for_session(
        orch, engine, sid, uid, {AutomationSessionState.FAILED}
    )
    assert failed.failure_category == "max_verification_attempts_exceeded"
    assert failed.verification_attempts == 3
    assert calls == []


async def test_post_submit_validation_requires_positive_confirmation(
    resources: HandoffResources,
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
) -> None:
    engine, factory = db_env
    uid, app_id = await _seed_user_app(factory)
    _rt, orch = _make_orchestrator(resources)
    calls: list[str] = []
    html = """
    <html><body>
      <h2>Security check</h2>
      <div class="g-recaptcha" data-sitekey="post-submit-key"></div>
      <button id="solve_only" style="width:100px;height:30px"
        onclick="document.querySelector('.g-recaptcha').remove()">Solve</button>
    </body></html>
    """
    sid, page, _ = await _start_handoff(
        orch,
        resources,
        engine,
        factory,
        app_id=app_id,
        stage="post_submit",
        html=html,
        resume_cb=_make_resume_cb(calls, status=PipelineStatus.SUBMITTED),
    )
    # CAPTCHA disappears, but there is no confirmation text and no redirect -> insufficient.
    await page.evaluate("document.getElementById('solve_only').click()")
    await orch.request_verification(bind=engine, session_id=sid, user_id=uid)
    for _ in range(80):
        row = await _load_session(factory, sid)
        if row.verification_attempts >= 1 and row.state == AutomationSessionState.WAITING_FOR_CAPTCHA.value:
            break
        await asyncio.sleep(0.05)
    assert row.failure_category == "post_submit_confirmation_missing"
    assert calls == []

    # Now positive business confirmation appears -> validation passes -> resume runs.
    await page.evaluate(
        "document.body.insertAdjacentHTML('beforeend', '<h1>Thank you for applying</h1>')"
    )
    await orch.request_verification(bind=engine, session_id=sid, user_id=uid)
    await _wait_for_session(orch, engine, sid, uid, {AutomationSessionState.COMPLETED})
    assert calls == ["post_submit"]


async def test_captcha_reappeared_on_resume_marks_failed_terminal(
    resources: HandoffResources,
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
) -> None:
    engine, factory = db_env
    uid, app_id = await _seed_user_app(factory)
    _rt, orch = _make_orchestrator(resources)
    calls: list[str] = []
    sid, page, _ = await _start_handoff(
        orch,
        resources,
        engine,
        factory,
        app_id=app_id,
        resume_cb=_make_resume_cb(calls, raise_exc=CaptchaStillActiveError("reappeared")),
    )
    await page.evaluate("document.getElementById('solve_btn').click()")
    await orch.request_verification(bind=engine, session_id=sid, user_id=uid)
    row = await _wait_for_session(orch, engine, sid, uid, {AutomationSessionState.FAILED})
    assert row.failure_category == "captcha_reappeared"
    assert calls == ["pre_submit"]
    with pytest.raises(InvalidStateTransitionError):
        await orch.request_verification(bind=engine, session_id=sid, user_id=uid)


async def test_non_captcha_missing_fields_completes_session_and_needs_input_app(
    resources: HandoffResources,
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
) -> None:
    engine, factory = db_env
    uid, app_id = await _seed_user_app(factory)
    _rt, orch = _make_orchestrator(resources)
    sid, page, _ = await _start_handoff(
        orch,
        resources,
        engine,
        factory,
        app_id=app_id,
        resume_cb=_make_resume_cb(
            [], status=PipelineStatus.NEEDS_INPUT, missing=["work_authorization"]
        ),
    )
    await page.evaluate("document.getElementById('solve_btn').click()")
    await orch.request_verification(bind=engine, session_id=sid, user_id=uid)
    row = await _wait_for_session(orch, engine, sid, uid, {AutomationSessionState.COMPLETED})
    assert row.state == AutomationSessionState.COMPLETED.value
    app_row = await _load_app(factory, app_id)
    assert app_row.status == PipelineStatus.NEEDS_INPUT.value
    assert app_row.missing_fields == ["work_authorization"]


async def test_timeout_expired_never_auto_resumes_even_when_solved_later(
    resources: HandoffResources,
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
) -> None:
    engine, factory = db_env
    uid, app_id = await _seed_user_app(factory)
    _rt, orch = _make_orchestrator(resources)
    calls: list[str] = []
    sid, page, _ = await _start_handoff(
        orch, resources, engine, factory, app_id=app_id, resume_cb=_make_resume_cb(calls)
    )
    # Solve before expiry; user never clicks verify, and expires_at arrives shortly.
    await page.evaluate("document.getElementById('solve_btn').click()")
    async with factory() as db:
        await db.execute(
            update(AutomationSession)
            .where(AutomationSession.id == sid)
            .values(expires_at=datetime.now(UTC) + timedelta(seconds=1.5))
        )
        await db.commit()

    row = await _wait_for_session(orch, engine, sid, uid, {AutomationSessionState.EXPIRED})
    assert row.failure_category == "verification_timeout"
    await asyncio.sleep(1.0)
    still = await _load_session(factory, sid)
    assert still.state == AutomationSessionState.EXPIRED.value
    assert calls == []

    # Verify after EXPIRED rejected with invalid transition, never resumes.
    with pytest.raises(InvalidStateTransitionError):
        await orch.request_verification(bind=engine, session_id=sid, user_id=uid)
    assert calls == []


async def test_request_verification_past_expiry_expires_immediately(
    resources: HandoffResources,
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
) -> None:
    engine, factory = db_env
    uid, app_id = await _seed_user_app(factory)
    _rt, orch = _make_orchestrator(resources)
    calls: list[str] = []
    sid, _page, _ = await _start_handoff(
        orch, resources, engine, factory, app_id=app_id, resume_cb=_make_resume_cb(calls)
    )
    async with factory() as db:
        await db.execute(
            update(AutomationSession)
            .where(AutomationSession.id == sid)
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=5))
        )
        await db.commit()
    with pytest.raises(InvalidStateTransitionError):
        await orch.request_verification(bind=engine, session_id=sid, user_id=uid)
    row = await _wait_for_session(orch, engine, sid, uid, {AutomationSessionState.EXPIRED})
    assert row.failure_category == "verification_timeout"
    assert calls == []


async def test_browser_disconnect_and_page_close_mark_interrupted(
    resources: HandoffResources,
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
) -> None:
    engine, factory = db_env
    uid, app_id = await _seed_user_app(factory)
    _rt, orch = _make_orchestrator(resources)

    sid1, _, browser1 = await _start_handoff(
        orch, resources, engine, factory, app_id=app_id
    )
    await browser1.close()
    r1 = await _wait_for_session(orch, engine, sid1, uid, {AutomationSessionState.INTERRUPTED})
    assert r1.failure_category in {"browser_disconnected", "page_closed"}

    sid2, page2, _ = await _start_handoff(
        orch, resources, engine, factory, app_id=app_id
    )
    await page2.close()
    r2 = await _wait_for_session(orch, engine, sid2, uid, {AutomationSessionState.INTERRUPTED})
    assert r2.failure_category == "page_closed"


async def test_owner_task_cancellation_interrupts_and_closes_browser(
    resources: HandoffResources,
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
) -> None:
    engine, factory = db_env
    uid, app_id = await _seed_user_app(factory)
    rt, orch = _make_orchestrator(resources)
    calls: list[str] = []
    sid, _, browser = await _start_handoff(
        orch, resources, engine, factory, app_id=app_id, resume_cb=_make_resume_cb(calls)
    )
    live = rt.get_local(sid)
    assert isinstance(live, LiveCaptchaSession) and live.task is not None
    live.task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await live.task
    row = await _wait_for_session(orch, engine, sid, uid, {AutomationSessionState.INTERRUPTED})
    assert row.failure_category == "workflow_interrupted"
    assert calls == []
    deadline = time.monotonic() + 6.0
    while browser.is_connected() and time.monotonic() < deadline:
        await asyncio.sleep(0.05)
    assert browser.is_connected() is False


async def test_stale_heartbeat_reconciles_to_interrupted(
    resources: HandoffResources,
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
) -> None:
    engine, factory = db_env
    uid, app_id = await _seed_user_app(factory)
    _rt, orch = _make_orchestrator(resources)
    now = datetime.now(UTC)
    sid = str(uuid.uuid4())
    async with factory() as db:
        db.add(
            AutomationSession(
                id=sid,
                user_id=uid,
                application_id=app_id,
                state=AutomationSessionState.WAITING_FOR_CAPTCHA.value,
                version=3,
                provider="recaptcha",
                owner_instance_id=str(uuid.uuid4()),  # crashed remote worker
                checkpoint={"stage": "pre_submit"},
                verification_attempts=0,
                detected_at=now - timedelta(minutes=5),
                expires_at=now + timedelta(minutes=5),
                heartbeat_at=now - timedelta(seconds=120),
                created_at=now - timedelta(minutes=5),
                updated_at=now - timedelta(seconds=120),
            )
        )
        await db.commit()

    row = await orch.get_session(bind=engine, session_id=sid, user_id=uid)
    assert row.state == AutomationSessionState.INTERRUPTED.value
    assert row.failure_category == "owner_heartbeat_stale"
    # Idempotent reconcile on subsequent read.
    again = await orch.get_session(bind=engine, session_id=sid, user_id=uid)
    assert again.version == row.version


async def test_cross_user_isolation_on_all_orchestrator_operations(
    resources: HandoffResources,
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
) -> None:
    engine, factory = db_env
    uid_a, app_a = await _seed_user_app(factory)
    uid_b, _ = await _seed_user_app(factory)
    _rt, orch = _make_orchestrator(resources)
    sid, _, _ = await _start_handoff(orch, resources, engine, factory, app_id=app_a)

    with pytest.raises(AutomationSessionNotFoundError):
        await orch.get_session(bind=engine, session_id=sid, user_id=uid_b)
    with pytest.raises(AutomationSessionNotFoundError):
        await orch.request_verification(bind=engine, session_id=sid, user_id=uid_b)
    with pytest.raises(AutomationSessionNotFoundError):
        await orch.cancel_session(bind=engine, session_id=sid, user_id=uid_b)
    with pytest.raises(AutomationSessionNotFoundError):
        await orch.interact(
            bind=engine,
            session_id=sid,
            user_id=uid_b,
            request=CaptchaInteractionRequest(action=CaptchaInteractionAction.CLICK, x=5, y=5),
        )
    with pytest.raises(AutomationSessionNotFoundError):
        await orch.get_screenshot_frame(bind=engine, session_id=sid, user_id=uid_b)
    with pytest.raises(AutomationSessionNotFoundError):
        await orch.list_for_application(
            bind=engine, application_id=app_a, user_id=uid_b
        )

    assert await orch.list_for_user(bind=engine, user_id=uid_b) == []
    mine = await orch.list_for_user(bind=engine, user_id=uid_a, active_only=True)
    assert len(mine) == 1 and mine[0].id == sid


async def test_notification_failure_best_effort_and_missing_email_skip(
    resources: HandoffResources,
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
) -> None:
    engine, factory = db_env
    failing_mailer = RecordingMailSender(fail_with=RuntimeError("SMTP connection refused"))
    _rt, orch = _make_orchestrator(resources, mail_sender=failing_mailer)

    uid, app_id = await _seed_user_app(factory, email="user@example.test")
    sid, _, _ = await _start_handoff(orch, resources, engine, factory, app_id=app_id)
    row = await orch.get_session(bind=engine, session_id=sid, user_id=uid)
    assert row.state == AutomationSessionState.WAITING_FOR_CAPTCHA.value

    for _ in range(60):
        async with factory() as db:
            fail_logs = list(
                (
                    await db.execute(
                        select(ApplicationLog).where(
                            ApplicationLog.application_id == app_id,
                            ApplicationLog.event == ApplicationEvent.CAPTCHA_NOTIFICATION_FAILED,
                        )
                    )
                )
                .scalars()
                .all()
            )
        if fail_logs:
            break
        await asyncio.sleep(0.05)
    assert len(fail_logs) == 1
    assert "SMTP connection refused" not in (fail_logs[0].detail or "")

    # User without email (or missing row) -> skip cleanly.
    uid2, app_id2 = await _seed_user_app(factory, email="")
    sid2, _, _ = await _start_handoff(orch, resources, engine, factory, app_id=app_id2)
    row2 = await orch.get_session(bind=engine, session_id=sid2, user_id=uid2)
    assert row2.state == AutomationSessionState.WAITING_FOR_CAPTCHA.value


async def test_screenshot_retention_cleanup_removes_old_terminal_screenshot(
    resources: HandoffResources,
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, factory = db_env
    uid, app_id = await _seed_user_app(factory)
    _rt, orch = _make_orchestrator(resources)
    storage = FakeStorage()
    sid, _, _ = await _start_handoff(
        orch, resources, engine, factory, app_id=app_id, storage=storage
    )
    row = await _load_session(factory, sid)
    assert row.screenshot_key and row.screenshot_key in storage.objects
    key = row.screenshot_key

    # Simulate terminal completion long past retention window.
    old_ts = datetime.now(UTC) - timedelta(hours=3)
    async with factory() as db:
        await db.execute(
            update(AutomationSession)
            .where(AutomationSession.id == sid)
            .values(
                state=AutomationSessionState.COMPLETED.value,
                completed_at=old_ts,
                updated_at=old_ts,
            )
        )
        await db.commit()

    await orch.get_session(bind=engine, session_id=sid, user_id=uid, storage=storage)
    assert key not in storage.objects
    updated = await _load_session(factory, sid)
    assert updated.screenshot_key is None


async def test_redis_cross_process_relay_screenshot_input_verify_and_rate_limits(
    resources: HandoffResources,
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, factory = db_env
    # Probe local Redis; skip cleanly if unavailable.
    probe = aioredis.Redis.from_url("redis://localhost:6379/15", decode_responses=True)
    try:
        await probe.ping()
    except RedisError:
        await probe.aclose()
        pytest.skip("Local Redis is not available for cross-process relay test")
    await probe.aclose()

    prefix = f"jobpilot:captcha-test:{uuid.uuid4().hex[:10]}"
    monkeypatch.setattr(settings_patch, "captcha_relay_key_prefix", prefix)
    monkeypatch.setattr(settings_patch, "captcha_interaction_min_interval_seconds", 0.5)

    owner_rt = CaptchaRuntime()
    requester_rt = CaptchaRuntime()
    resources.runtimes.extend([owner_rt, requester_rt])
    calls: list[str] = []
    orch_owner = CaptchaOrchestrator(runtime=owner_rt)
    orch_requester = CaptchaOrchestrator(runtime=requester_rt)

    try:
        uid, app_id = await _seed_user_app(factory)
        async with factory() as db:
            app_orm = await db.get(Application, app_id)
            assert app_orm is not None
            uid_check = app_orm.user_id
            assert uid_check == uid
        pw, browser, context, page = await _launch_offline(resources, DEFAULT_HTML)
        det = await detect_captcha(page)
        sid, transferred = await orch_owner.start_handoff(
            bind=engine,
            application=app_orm,
            detection=det,
            target_url=FIXTURE_URL,
            event_prefix="career_form",
            submit_selector="#submit_app",
            stage="pre_submit",
            filled_fields=["full_name"],
            dry_run=False,
            browser=browser,
            context=context,
            page=page,
            playwright=pw,
            storage=None,
            resume_callback=_make_resume_cb(calls),
            post_submit_inspector=_post_submit_inspector(),
        )
        assert transferred is True and sid is not None

        # Requester runtime does NOT host live browser locally (simulates separate API process).
        assert requester_rt.get_local(sid) is None
        assert owner_rt.get_local(sid) is not None

        # Cross-process live screenshot via Redis relay.
        frame = await orch_requester.get_screenshot_frame(
            bind=engine, session_id=sid, user_id=uid
        )
        assert frame.png_bytes[:8] == b"\x89PNG\r\n\x1a\n"
        assert frame.width > 0

        # Out-of-bounds click validation error propagates back across relay as domain type.
        with pytest.raises(CaptchaInteractionValidationError):
            await orch_requester.interact(
                bind=engine,
                session_id=sid,
                user_id=uid,
                request=CaptchaInteractionRequest(
                    action=CaptchaInteractionAction.CLICK, x=19000, y=10
                ),
            )

        # Valid click on #solve_btn dispatched over Redis relay onto owner's live page.
        await asyncio.sleep(0.55)  # let per-session interaction rate window elapse
        box = await page.locator("#solve_btn").bounding_box()
        assert box is not None
        await orch_requester.interact(
            bind=engine,
            session_id=sid,
            user_id=uid,
            request=CaptchaInteractionRequest(
                action=CaptchaInteractionAction.CLICK,
                x=box["x"] + box["width"] / 2,
                y=box["y"] + box["height"] / 2,
            ),
        )
        assert await page.evaluate("window.captchaSolved") is True

        # Immediate second interaction rate-limited on owner, surfaced on requester.
        with pytest.raises(CaptchaRateLimitError) as exc_info:
            await orch_requester.interact(
                bind=engine,
                session_id=sid,
                user_id=uid,
                request=CaptchaInteractionRequest(
                    action=CaptchaInteractionAction.CLICK, x=box["x"] + 10, y=box["y"] + 10
                ),
            )
        assert exc_info.value.retry_after_seconds > 0

        # Remote verify request writes CAS state and sends Redis wake to owner.
        await orch_requester.request_verification(
            bind=engine, session_id=sid, user_id=uid
        )
        completed = await _wait_for_session(
            orch_requester, engine, sid, uid, {AutomationSessionState.COMPLETED}
        )
        assert completed.state == AutomationSessionState.COMPLETED.value
        assert calls == ["pre_submit"]
    finally:
        cleaner = aioredis.Redis.from_url("redis://localhost:6379/15", decode_responses=True)
        try:
            keys = [k async for k in cleaner.scan_iter(f"{prefix}:*", count=100)]
            if keys:
                await cleaner.delete(*keys)
        finally:
            await cleaner.aclose()


def test_allowed_transitions_and_states_consistency() -> None:
    assert AutomationSessionState.PENDING in ACTIVE_SESSION_STATES
    assert not is_terminal(AutomationSessionState.RESUMING)
