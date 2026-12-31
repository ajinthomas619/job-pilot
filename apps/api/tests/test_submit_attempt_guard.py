"""Offline tests for the submit-attempt double-submission guard.

Safety: every page is served either by an in-process HTTP server bound to 127.0.0.1
on an ephemeral port or by Playwright ``page.route`` fulfilled HTML. No real CAPTCHA
provider, employer site, or external network endpoint is ever contacted.
"""

import asyncio
import time
import uuid
from collections.abc import AsyncGenerator, Callable
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from playwright.async_api import Browser, BrowserContext, Page, Playwright, Route, async_playwright
from sqlalchemy import event, select, update
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.apply.base import MailSender, OutgoingEmail
from app.apply.captcha import InvalidStateTransitionError, detect_captcha
from app.apply.form_runner import (
    FormExecutionResult,
    _inspect_post_submit,
    _make_resume_callback,
    run_browser_form,
)
from app.core.auth import create_access_token
from app.core.config import get_settings
from app.core.constants import ApplicationEvent
from app.core.db import Base, get_db
from app.core.storage import get_storage
from app.main import app
from app.models.application import Application, ApplicationLog
from app.models.automation import AutomationSession
from app.models.job import JobPosting
from app.models.profile import Profile
from app.models.user import User
from app.schemas.automation import AutomationSessionState
from app.schemas.common import PipelineStatus, SubmitAttemptResolution
from app.services.auto_apply import (
    AutoApplyContext,
    evaluate_auto_apply_gate,
    run_auto_apply,
)
from app.services.captcha import CaptchaOrchestrator, get_captcha_orchestrator
from app.services.captcha_runtime import CaptchaRuntime, get_captcha_runtime
from app.services.submit_guard import (
    POST_SUBMIT_VERIFICATION_MARKER,
    claim_submit_attempt,
    has_unresolved_submit_attempt,
    persist_needs_verification,
)
from tests.conftest import FakeStorage

API_PREFIX = "/api/v1"
LOOPBACK_HOST = "127.0.0.1"


class NullMailSender:
    async def send(self, message: OutgoingEmail) -> None:
        return None


class LoopbackFormServer:
    """Tiny HTTP/1.1 server on 127.0.0.1 serving a form and counting real POSTs."""

    def __init__(self, mode: str = "unverified") -> None:
        self.mode = mode
        self.post_count = 0
        self.flag_observations: list[tuple[bool, str]] = []
        self.observe_app_id: str | None = None
        self.observe_factory: async_sessionmaker[AsyncSession] | None = None
        self._server: asyncio.AbstractServer | None = None
        self.port = 0

    @property
    def url(self) -> str:
        return f"http://{LOOPBACK_HOST}:{self.port}/apply?token=query_secret"

    def html(self) -> str:
        return f"""<!DOCTYPE html>
<html><body>
  <h1>Offline Application Form</h1>
  <form id="application_form">
    <label for="full_name">Full Name</label>
    <input id="full_name" name="full_name" type="text" value=""
           style="width:240px;height:28px" />
    <button type="submit" id="submit_app"
            style="display:block;width:200px;height:40px;margin-top:8px">Submit Application</button>
  </form>
  <script>
    document.getElementById('application_form').addEventListener('submit', function(ev) {{
      ev.preventDefault();
      const body = 'full_name=' + encodeURIComponent(document.getElementById('full_name').value);
      const mode = {self.mode!r};
      fetch('/submit', {{method: 'POST', body: body}}).then(function() {{
        if (mode === 'confirmed') {{
          document.body.innerHTML = '<h1>Thank you for applying</h1>';
        }}
      }});
      if (mode === 'captcha_after_submit') {{
        const cap = document.createElement('div');
        cap.className = 'g-recaptcha';
        cap.id = 'post_submit_cap';
        cap.setAttribute('data-sitekey', 'offline-post-cap-secret');
        cap.style.display = 'block';
        cap.style.width = '304px';
        cap.style.height = '78px';
        cap.style.background = '#ccc';
        document.body.appendChild(cap);
      }}
      return false;
    }});
  </script>
</body></html>"""

    async def start(self) -> "LoopbackFormServer":
        self._server = await asyncio.start_server(self._handle_client, LOOPBACK_HOST, 0)
        sockets = self._server.sockets
        assert sockets
        self.port = int(sockets[0].getsockname()[1])
        return self

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            with suppress(Exception):
                await asyncio.wait_for(self._server.wait_closed(), timeout=5.0)
            self._server = None

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            raw_head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10.0)
            lines = raw_head.decode("latin-1").split("\r\n")
            parts = lines[0].split(" ")
            method = parts[0] if parts else "GET"
            target = parts[1] if len(parts) > 1 else "/"
            path = target.split("?", 1)[0]
            content_length = 0
            for line in lines[1:]:
                if line.lower().startswith("content-length:"):
                    with suppress(ValueError):
                        content_length = int(line.split(":", 1)[1].strip())
            if content_length > 0:
                await asyncio.wait_for(reader.readexactly(content_length), timeout=10.0)

            if method == "POST" and path == "/submit":
                self.post_count += 1
                if self.observe_factory is not None and self.observe_app_id is not None:
                    async with self.observe_factory() as obs_db:
                        obs_app = await obs_db.get(Application, self.observe_app_id)
                        assert obs_app is not None
                        self.flag_observations.append(
                            (bool(obs_app.submit_attempted), str(obs_app.status))
                        )
                payload = b'{"received": true}'
                writer.write(
                    (
                        "HTTP/1.1 200 OK\r\n"
                        "Content-Type: application/json\r\n"
                        f"Content-Length: {len(payload)}\r\n"
                        "Connection: close\r\n\r\n"
                    ).encode("latin-1")
                    + payload
                )
            elif method == "GET" and path in ("/apply", "/"):
                payload = self.html().encode("utf-8")
                writer.write(
                    (
                        "HTTP/1.1 200 OK\r\n"
                        "Content-Type: text/html; charset=utf-8\r\n"
                        f"Content-Length: {len(payload)}\r\n"
                        "Connection: close\r\n\r\n"
                    ).encode("latin-1")
                    + payload
                )
            else:
                writer.write(
                    b"HTTP/1.1 204 No Content\r\nConnection: close\r\nContent-Length: 0\r\n\r\n"
                )
            await writer.drain()
        except (
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
            TimeoutError,
            ConnectionError,
        ):
            return
        finally:
            writer.close()
            with suppress(Exception):
                await writer.wait_closed()


class GuardResources:
    def __init__(self) -> None:
        self.playwrights: list[Playwright] = []
        self.browsers: list[Browser] = []
        self.runtimes: list[CaptchaRuntime] = []
        self.servers: list[LoopbackFormServer] = []

    async def make_server(self, mode: str = "unverified") -> LoopbackFormServer:
        srv = LoopbackFormServer(mode=mode)
        self.servers.append(srv)
        await srv.start()
        return srv

    def new_orchestrator(
        self, mail_sender: MailSender | None = None
    ) -> tuple[CaptchaRuntime, CaptchaOrchestrator]:
        rt = CaptchaRuntime()
        self.runtimes.append(rt)
        return rt, CaptchaOrchestrator(runtime=rt, mail_sender=mail_sender or NullMailSender())

    async def close_all(self) -> None:
        for srv in self.servers:
            await srv.stop()
        for rt in self.runtimes:
            with suppress(Exception):
                await rt.close_all_local()
        for browser in self.browsers:
            if browser.is_connected():
                with suppress(Exception):
                    await asyncio.wait_for(browser.close(), timeout=5.0)
        for pw in self.playwrights:
            with suppress(Exception):
                await asyncio.wait_for(pw.stop(), timeout=5.0)


@pytest.fixture
async def resources() -> AsyncGenerator[GuardResources, None]:
    res = GuardResources()
    yield res
    await res.close_all()


@pytest.fixture
def settings_patch(monkeypatch: pytest.MonkeyPatch) -> Any:
    settings = get_settings()
    monkeypatch.setattr(settings, "dry_run", False)
    monkeypatch.setattr(settings, "captcha_handoff_enabled", True)
    monkeypatch.setattr(settings, "captcha_detection_poll_interval_seconds", 0.1)
    monkeypatch.setattr(settings, "captcha_screenshot_min_interval_seconds", 0.05)
    monkeypatch.setattr(settings, "captcha_interaction_min_interval_seconds", 0.01)
    monkeypatch.setattr(settings, "captcha_verification_timeout_seconds", 60.0)
    monkeypatch.setattr(settings, "captcha_browser_session_timeout_seconds", 180.0)
    monkeypatch.setattr(settings, "captcha_owner_heartbeat_timeout_seconds", 30.0)
    monkeypatch.setattr(settings, "captcha_notification_timeout_seconds", 3.0)
    monkeypatch.setattr(settings, "captcha_resume_timeout_seconds", 30.0)
    monkeypatch.setattr("app.services.captcha.get_mail_sender", lambda: NullMailSender())
    return settings


@pytest.fixture
async def db_env(
    tmp_path: Path, settings_patch: Any
) -> AsyncGenerator[tuple[AsyncEngine, async_sessionmaker[AsyncSession]], None]:
    db_path = tmp_path / "submit_guard.db"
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
    with suppress(Exception):
        await get_captcha_runtime().close_all_local()
    await engine.dispose()


@pytest.fixture
async def api_client(
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
) -> AsyncGenerator[AsyncClient, None]:
    _engine, factory = db_env
    fake_storage = FakeStorage()

    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_storage] = lambda: fake_storage
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_storage, None)


async def _seed_app(
    factory: async_sessionmaker[AsyncSession],
    *,
    status: str = PipelineStatus.MATCHED.value,
    submit_attempted: bool = False,
    apply_method: str = "career_form",
) -> tuple[str, str, str, str]:
    uid = str(uuid.uuid4())
    ext_id = uuid.uuid4().hex
    email = f"guard-{ext_id[:8]}@example.test"
    app_id = str(uuid.uuid4())
    async with factory() as db:
        db.add(User(id=uid, email=email, role="user", auto_apply_enabled=True))
        await db.flush()
        db.add(Profile(user_id=uid, email=email, full_name="Alex Rivera"))
        job = JobPosting(
            user_id=uid,
            source="greenhouse",
            external_id=ext_id,
            title=f"Backend Engineer {ext_id[:6]}",
            company="Offline Canonical Clone",
            url=f"http://{LOOPBACK_HOST}:1/apply/{ext_id}",
            role_domain="tech",
        )
        db.add(job)
        await db.flush()
        row = Application(
            id=app_id,
            user_id=uid,
            job_id=job.id,
            status=status,
            apply_method=apply_method,
            match_score=0.9,
            filter_passed=True,
            missing_fields=[],
            prepared_answers={},
            submit_attempted=submit_attempted,
            submit_attempted_at=datetime.now(UTC) if submit_attempted else None,
        )
        db.add(row)
        await db.commit()
    token = create_access_token(uid, email, "user")
    return uid, app_id, job.id, token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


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


def _default_handoff_html() -> str:
    return (
        "<html><body><form id='application_form'>"
        "<input id='full_name' name='full_name' type='text' value='' "
        "style='width:220px;height:28px' />"
        "<div class='g-recaptcha' data-sitekey='secret-sitekey' id='capw' "
        "style='display:block;width:304px;height:78px;background:#ddd'></div>"
        "<button type='button' id='solve_btn' style='width:150px;height:36px' "
        "onclick=\"document.getElementById('capw').remove(); "
        "const ta=document.createElement('textarea'); "
        "ta.name='g-recaptcha-response'; ta.style.display='none'; "
        "ta.value='offline-token-never-logged'; document.body.appendChild(ta);\">Solve</button>"
        "<button type='submit' id='submit_app' style='width:150px;height:40px'>Submit</button>"
        "</form></body></html>"
    )


async def _launch_routed(
    resources: GuardResources,
    html: str,
    url: str = "https://offline-jobs.local/apply/7?tok=secret",
    on_ping: Callable[[], None] | None = None,
) -> tuple[Playwright, Browser, BrowserContext, Page]:
    pw = await async_playwright().start()
    resources.playwrights.append(pw)
    browser = await pw.chromium.launch(headless=True)
    resources.browsers.append(browser)
    context = await browser.new_context(viewport={"width": 1000, "height": 700})

    async def _route_handler(route: Route) -> None:
        req_url = route.request.url
        if req_url.endswith(("/submit-ping", "/submitted-endpoint")):
            if on_ping is not None:
                on_ping()
            await route.fulfill(status=200, content_type="application/json", body="{}")
        elif req_url.startswith("https://offline-jobs.local/"):
            await route.fulfill(status=200, content_type="text/html", body=html)
        else:
            await route.abort()

    await context.route("**/*", _route_handler)
    page = await context.new_page()
    await page.goto(url, wait_until="domcontentloaded")
    return pw, browser, context, page


async def _wait_session_state(
    orch: CaptchaOrchestrator,
    engine: AsyncEngine,
    session_id: str,
    user_id: str,
    targets: set[AutomationSessionState],
    timeout: float = 20.0,
) -> AutomationSession:
    deadline = time.monotonic() + timeout
    last: AutomationSession | None = None
    while time.monotonic() < deadline:
        last = await orch.get_session(bind=engine, session_id=session_id, user_id=user_id)
        if AutomationSessionState(last.state) in targets:
            return last
        await asyncio.sleep(0.08)
    raise AssertionError(
        f"Session {session_id} did not reach {targets}; "
        f"last={last.state if last else None} cat={last.failure_category if last else None}"
    )


async def _start_orch_handoff(
    orch: CaptchaOrchestrator,
    resources: GuardResources,
    engine: AsyncEngine,
    factory: async_sessionmaker[AsyncSession],
    *,
    app_id: str,
    uid: str,
    stage: str = "pre_submit",
    html: str | None = None,
    resume_cb: Any = None,
    storage: FakeStorage | None = None,
    on_ping: Callable[[], None] | None = None,
    use_real_resume_cb: bool = False,
    target_url_override: str | None = None,
) -> tuple[str, Page, Browser]:
    page_html = html if html is not None else _default_handoff_html()
    pw, browser, context, page = await _launch_routed(
        resources,
        page_html,
        target_url_override or f"https://offline-jobs.local/apply/{app_id[:8]}?tok=secret",
        on_ping=on_ping,
    )
    det = await detect_captcha(page)
    assert det.active_challenge is True
    eff_storage = storage or FakeStorage()
    if use_real_resume_cb:
        cb: Any = _make_resume_callback(
            target_url=page.url,
            event_prefix="career_form",
            submit_selector="#submit_app",
            fill_callback=_simple_fill_callback,
            storage=eff_storage,
        )
    else:
        cb = resume_cb or _simple_resume_cb()

    async with factory() as db:
        app_orm = await db.get(Application, app_id)
        assert app_orm is not None
        sid, transferred = await orch.start_handoff(
            bind=engine,
            application=app_orm,
            detection=det,
            target_url=page.url,
            event_prefix="career_form",
            submit_selector="#submit_app",
            stage=stage,
            filled_fields=["full_name"],
            dry_run=False,
            browser=browser,
            context=context,
            page=page,
            playwright=pw,
            storage=eff_storage,
            resume_callback=cb,
            post_submit_inspector=_inspect_post_submit,
            mail_sender=NullMailSender(),
        )
        assert sid is not None and transferred is True
    return sid, page, browser


def _simple_resume_cb(
    *,
    status: PipelineStatus = PipelineStatus.SUBMITTED,
    missing: list[str] | None = None,
) -> Any:
    async def _cb(
        page: Page, stage: str, s_db: AsyncSession, fresh_app: Application
    ) -> FormExecutionResult:
        miss = list(missing or [])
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
            message="ok",
        )

    return _cb


async def _simple_fill_callback(page: Page) -> tuple[list[str], list[str]]:
    await page.fill("#full_name", "Alex Rivera")
    return ["full_name"], []


# ---------------------------------------------------------------------------
# Atomic claim & guard primitives
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_atomic_claim_only_one_concurrent_winner_and_commits_immediately(
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
) -> None:
    _engine, factory = db_env
    uid, app_id, _job_id, _tok = await _seed_app(factory)

    async def _try_claim() -> bool:
        async with factory() as db:
            row = await db.get(Application, app_id)
            assert row is not None
            return await claim_submit_attempt(db, row, "career_form")

    results = await asyncio.gather(*[_try_claim() for _ in range(4)])
    assert sorted(results) == [False, False, False, True]

    async with factory() as check_db:
        row = await check_db.get(Application, app_id)
        assert row is not None
        assert row.submit_attempted is True
        assert row.submit_attempted_at is not None
        assert row.status == PipelineStatus.NEEDS_VERIFICATION.value
        assert has_unresolved_submit_attempt(row) is True
        logs = list(
            (
                await check_db.execute(
                    select(ApplicationLog).where(
                        ApplicationLog.application_id == app_id,
                        ApplicationLog.event == ApplicationEvent.SUBMIT_ATTEMPTED.value,
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(logs) == 1
        assert logs[0].user_id == uid

    async with factory() as db:
        row = await db.get(Application, app_id)
        assert row is not None
        assert await claim_submit_attempt(db, row, "career_form") is False


@pytest.mark.asyncio
async def test_claim_refused_when_submitted_and_guard_never_downgrades_submitted(
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
) -> None:
    _engine, factory = db_env
    _uid, app_id, _job_id, _tok = await _seed_app(factory)
    now = datetime.now(UTC)
    async with factory() as db:
        await db.execute(
            update(Application)
            .where(Application.id == app_id)
            .values(
                status=PipelineStatus.SUBMITTED.value,
                submitted_at=now,
                submit_attempted=True,
                submit_attempted_at=now,
            )
        )
        await db.commit()

    async with factory() as db:
        row = await db.get(Application, app_id)
        assert row is not None
        assert has_unresolved_submit_attempt(row) is False
        assert await claim_submit_attempt(db, row, "career_form") is False

    async with factory() as db:
        res = await persist_needs_verification(
            db, app_id, "late_failure", mark_attempt_if_missing=True
        )
        assert res is False
    fresh = await _load_app(factory, app_id)
    assert fresh.status == PipelineStatus.SUBMITTED.value
    assert fresh.submitted_at is not None


# ---------------------------------------------------------------------------
# Real run_browser_form over loopback HTTP (real Chromium clicks, real POSTs)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_run_browser_form_unverified_submit_blocks_reruns_until_human_resolution(
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
    resources: GuardResources,
    api_client: AsyncClient,
) -> None:
    _engine, factory = db_env
    srv = await resources.make_server(mode="unverified")
    uid, app_id, _job_id, token = await _seed_app(factory)
    srv.observe_app_id = app_id
    srv.observe_factory = factory
    storage = FakeStorage()

    async with factory() as db:
        app_row = await db.get(Application, app_id)
        assert app_row is not None
        res1 = await run_browser_form(
            db,
            app_row,
            srv.url,
            "career_form",
            "#submit_app",
            _simple_fill_callback,
            storage=storage,
            mail_sender=NullMailSender(),
        )

    assert res1.status == PipelineStatus.NEEDS_VERIFICATION
    assert res1.missing_fields == [POST_SUBMIT_VERIFICATION_MARKER]
    assert srv.post_count == 1
    # Flag and needs_verification status were committed BEFORE the POST hit the server.
    assert srv.flag_observations and srv.flag_observations[0][0] is True
    assert srv.flag_observations[0][1] == PipelineStatus.NEEDS_VERIFICATION.value

    row = await _load_app(factory, app_id)
    assert row.submit_attempted is True
    assert row.submit_attempted_at is not None
    assert row.status == PipelineStatus.NEEDS_VERIFICATION.value
    assert row.submitted_at is None

    for _ in range(2):
        r = await api_client.post(
            f"{API_PREFIX}/applications/{app_id}/run-form", headers=_auth(token)
        )
        assert r.status_code == 409
        assert "Submit was already attempted" in r.json()["detail"]
    assert srv.post_count == 1

    # Direct runner rerun also short-circuits without clicking.
    async with factory() as db:
        row2 = await db.get(Application, app_id)
        assert row2 is not None
        res2 = await run_browser_form(
            db,
            row2,
            srv.url,
            "career_form",
            "#submit_app",
            _simple_fill_callback,
            storage=storage,
            mail_sender=NullMailSender(),
        )
    assert res2.status == PipelineStatus.NEEDS_VERIFICATION
    assert srv.post_count == 1

    # draft-email endpoint also refuses while submit attempt unresolved.
    draft = await api_client.post(
        f"{API_PREFIX}/applications/{app_id}/draft-email", json={}, headers=_auth(token)
    )
    assert draft.status_code == 409

    # Generic PATCH cannot sneak status back to a rerunnable state.
    for bad_status in ("needs_input", "matched", "discovered", "queued"):
        pr = await api_client.patch(
            f"{API_PREFIX}/applications/{app_id}",
            json={"status": bad_status},
            headers=_auth(token),
        )
        assert pr.status_code == 409, bad_status

    # Auto-apply gate blocks even if DB status was manually tampered to matched.
    async with factory() as db:
        await db.execute(
            update(Application)
            .where(Application.id == app_id)
            .values(status=PipelineStatus.MATCHED.value, missing_fields=[])
        )
        await db.commit()
    app_row = await _load_app(factory, app_id)
    async with factory() as db:
        user = await db.get(User, uid)
        job = await db.get(JobPosting, app_row.job_id)
        assert user is not None and job is not None
        gate = evaluate_auto_apply_gate(
            user,
            app_row,
            job,
            0.5,
            AutoApplyContext(
                daily_submissions=0,
                submitted_urls=set(),
                submitted_company_titles=set(),
            ),
        )
        assert gate.allowed is False
        assert gate.reason == "submit_attempt_unverified"
        checked, submitted, queued, reasons = await run_auto_apply(
            db, user, await _profile_for(db, uid), 0.1, storage, NullMailSender()
        )
        assert submitted == 0 and checked >= 1 and queued >= 1
        assert any("submit_attempt_unverified" in r for r in reasons)

    # Resolution as NOT submitted clears flag -> exactly ONE new click permitted.
    rr = await api_client.post(
        f"{API_PREFIX}/applications/{app_id}/submit-attempt-resolution",
        json={"resolution": SubmitAttemptResolution.NOT_SUBMITTED.value},
        headers=_auth(token),
    )
    assert rr.status_code == 200, rr.text
    body = rr.json()
    assert body["submit_attempted"] is False
    assert body["status"] == PipelineStatus.MATCHED.value
    assert body["missing_fields"] == []

    srv.mode = "confirmed"
    async with factory() as db:
        row3 = await db.get(Application, app_id)
        assert row3 is not None
        res3 = await run_browser_form(
            db,
            row3,
            srv.url,
            "career_form",
            "#submit_app",
            _simple_fill_callback,
            storage=storage,
            mail_sender=NullMailSender(),
        )
    assert res3.status == PipelineStatus.SUBMITTED, res3.message
    assert srv.post_count == 2  # exactly one additional submission

    final = await _load_app(factory, app_id)
    assert final.status == PipelineStatus.SUBMITTED.value
    assert final.submitted_at is not None
    assert final.submit_attempted is True  # historical fact preserved
    assert has_unresolved_submit_attempt(final) is False

    rr_bad = await api_client.post(
        f"{API_PREFIX}/applications/{app_id}/submit-attempt-resolution",
        json={"resolution": "not_submitted"},
        headers=_auth(token),
    )
    assert rr_bad.status_code == 409
    rr_rerun = await api_client.post(
        f"{API_PREFIX}/applications/{app_id}/run-form", headers=_auth(token)
    )
    assert rr_rerun.status_code == 409
    assert srv.post_count == 2


async def _profile_for(db: AsyncSession, uid: str) -> Profile:
    prof = await db.scalar(select(Profile).where(Profile.user_id == uid))
    assert prof is not None
    return prof


@pytest.mark.asyncio
async def test_concurrent_runners_after_clear_only_one_clicks(
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
    resources: GuardResources,
    api_client: AsyncClient,
) -> None:
    _engine, factory = db_env
    srv = await resources.make_server(mode="unverified")
    _uid, app_id, _job_id, token = await _seed_app(factory)

    async with factory() as db:
        row = await db.get(Application, app_id)
        assert row is not None
        assert await claim_submit_attempt(db, row, "test") is True

    r1, r2 = await asyncio.gather(
        api_client.post(f"{API_PREFIX}/applications/{app_id}/run-form", headers=_auth(token)),
        api_client.post(f"{API_PREFIX}/applications/{app_id}/run-form", headers=_auth(token)),
    )
    assert r1.status_code == 409 and r2.status_code == 409
    assert srv.post_count == 0

    rr = await api_client.post(
        f"{API_PREFIX}/applications/{app_id}/submit-attempt-resolution",
        json={"resolution": "not_submitted"},
        headers=_auth(token),
    )
    assert rr.status_code == 200
    storage = FakeStorage()

    async def _runner() -> FormExecutionResult:
        async with factory() as db:
            row = await db.get(Application, app_id)
            assert row is not None
            return await run_browser_form(
                db,
                row,
                srv.url,
                "career_form",
                "#submit_app",
                _simple_fill_callback,
                storage=storage,
                mail_sender=NullMailSender(),
            )

    results = await asyncio.gather(_runner(), _runner(), _runner())
    assert srv.post_count == 1
    assert [r.status for r in results] == [PipelineStatus.NEEDS_VERIFICATION] * 3


# ---------------------------------------------------------------------------
# Post-submit handoff lifecycle & orchestrator non-success paths
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_post_submit_handoff_cancel_expire_disconnect_paths_block_reruns(
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
    resources: GuardResources,
    api_client: AsyncClient,
) -> None:
    engine, factory = db_env
    global_orch = get_captcha_orchestrator()

    # Case 1: real run_browser_form initial click triggers post_submit handoff; user cancels.
    srv = await resources.make_server(mode="captcha_after_submit")
    uid, app_id, _job_id, token = await _seed_app(factory)
    async with factory() as db:
        row = await db.get(Application, app_id)
        assert row is not None
        res = await run_browser_form(
            db,
            row,
            srv.url,
            "career_form",
            "#submit_app",
            _simple_fill_callback,
            storage=FakeStorage(),
            mail_sender=NullMailSender(),
        )
    assert res.captcha_session_id is not None
    assert srv.post_count == 1
    sid1 = res.captcha_session_id
    srow1 = await _load_session(factory, sid1)
    assert (srow1.checkpoint or {}).get("stage") == "post_submit"
    mid = await _load_app(factory, app_id)
    assert mid.submit_attempted is True

    # While handoff is still active, /run-form is 409 (both active session and/or attempt guard).
    r_active = await api_client.post(
        f"{API_PREFIX}/applications/{app_id}/run-form", headers=_auth(token)
    )
    assert r_active.status_code == 409

    cancelled = await global_orch.cancel_session(bind=engine, session_id=sid1, user_id=uid)
    assert cancelled.state == AutomationSessionState.INTERRUPTED.value
    assert cancelled.failure_category == "user_cancelled"
    after_cancel = await _load_app(factory, app_id)
    assert after_cancel.submit_attempted is True
    assert after_cancel.status == PipelineStatus.NEEDS_VERIFICATION.value
    assert after_cancel.missing_fields == [POST_SUBMIT_VERIFICATION_MARKER]
    with pytest.raises(InvalidStateTransitionError):
        await global_orch.request_verification(bind=engine, session_id=sid1, user_id=uid)
    r_cancel = await api_client.post(
        f"{API_PREFIX}/applications/{app_id}/run-form", headers=_auth(token)
    )
    assert r_cancel.status_code == 409
    assert srv.post_count == 1

    # Case 2: post_submit session expires -> app blocked needs_verification.
    uid2, app_id2, _job_id2, token2 = await _seed_app(factory)
    sid2, _p2, _b2 = await _start_orch_handoff(
        global_orch, resources, engine, factory, app_id=app_id2, uid=uid2, stage="post_submit"
    )
    async with factory() as db:
        await db.execute(
            update(AutomationSession)
            .where(AutomationSession.id == sid2)
            .values(expires_at=datetime.now(UTC) + timedelta(seconds=0.4))
        )
        await db.commit()
    exp_row = await _wait_session_state(
        global_orch, engine, sid2, uid2, {AutomationSessionState.EXPIRED}
    )
    assert exp_row.failure_category == "verification_timeout"
    app2 = await _load_app(factory, app_id2)
    assert app2.submit_attempted is True
    assert app2.status == PipelineStatus.NEEDS_VERIFICATION.value
    r2 = await api_client.post(
        f"{API_PREFIX}/applications/{app_id2}/run-form", headers=_auth(token2)
    )
    assert r2.status_code == 409

    # Case 3: browser disconnects during post_submit session -> INTERRUPTED + app blocked.
    uid3, app_id3, _job_id3, token3 = await _seed_app(factory)
    sid3, _p3, b3 = await _start_orch_handoff(
        global_orch, resources, engine, factory, app_id=app_id3, uid=uid3, stage="post_submit"
    )
    await b3.close()
    disc_row = await _wait_session_state(
        global_orch,
        engine,
        sid3,
        uid3,
        {AutomationSessionState.INTERRUPTED, AutomationSessionState.FAILED},
    )
    assert disc_row.failure_category == "browser_disconnected"
    app3 = await _load_app(factory, app_id3)
    assert app3.submit_attempted is True
    assert app3.status == PipelineStatus.NEEDS_VERIFICATION.value
    r3 = await api_client.post(
        f"{API_PREFIX}/applications/{app_id3}/run-form", headers=_auth(token3)
    )
    assert r3.status_code == 409


@pytest.mark.asyncio
async def test_stale_heartbeat_post_submit_reconciles_and_enforces_guard(
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
    resources: GuardResources,
) -> None:
    engine, factory = db_env
    _rt, orch = resources.new_orchestrator()

    for already_flagged in (True, False):
        uid, app_id, _job_id, _tok = await _seed_app(
            factory,
            status=PipelineStatus.NEEDS_INPUT.value,
            submit_attempted=already_flagged,
        )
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
                    owner_instance_id=str(uuid.uuid4()),
                    checkpoint={"stage": "post_submit"},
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

        app_row = await _load_app(factory, app_id)
        assert app_row.submit_attempted is True
        assert app_row.submit_attempted_at is not None
        assert app_row.status == PipelineStatus.NEEDS_VERIFICATION.value
        assert app_row.missing_fields == [POST_SUBMIT_VERIFICATION_MARKER]


@pytest.mark.asyncio
async def test_max_verification_attempts_exceeded_post_submit_blocks_reruns(
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
    resources: GuardResources,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, factory = db_env
    monkeypatch.setattr(settings_patch, "captcha_max_verification_attempts", 1)
    uid, app_id, _job_id, _tok = await _seed_app(factory)
    _rt, orch = resources.new_orchestrator()
    sid, _page, _browser = await _start_orch_handoff(
        orch, resources, engine, factory, app_id=app_id, uid=uid, stage="post_submit"
    )

    # Never solve CAPTCHA: validation fails -> max attempts (1) exceeded -> FAILED.
    await orch.request_verification(bind=engine, session_id=sid, user_id=uid)
    failed = await _wait_session_state(orch, engine, sid, uid, {AutomationSessionState.FAILED})
    assert failed.failure_category == "max_verification_attempts_exceeded"
    app_row = await _load_app(factory, app_id)
    assert app_row.submit_attempted is True
    assert app_row.status == PipelineStatus.NEEDS_VERIFICATION.value


# ---------------------------------------------------------------------------
# Resume paths: click claim, CAPTCHA reappear, timeout, crash, cancel race
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_resume_pre_submit_confirmed_submits_once_and_completes(
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
    resources: GuardResources,
) -> None:
    engine, factory = db_env
    uid, app_id, _job_id, _tok = await _seed_app(factory)
    resume_html = """
    <html><body>
      <form id="application_form" onsubmit="return false">
        <input id="full_name" name="full_name" type="text" style="width:200px;height:28px" />
        <div class="g-recaptcha" id="capw" data-sitekey="site-secret"
             style="display:block;width:304px;height:78px;background:#ddd"></div>
        <button type="button" id="solve_btn" style="width:120px;height:34px"
          onclick="
            document.getElementById('capw').remove();
            const ta=document.createElement('textarea');
            ta.name='g-recaptcha-response'; ta.style.display='none';
            ta.value='offline-solved-token'; document.body.appendChild(ta);
          ">Solve</button>
        <button type="submit" id="submit_app" style="width:120px;height:38px">Submit</button>
      </form>
      <script>
        document.getElementById('application_form').addEventListener('submit', function(ev) {
          ev.preventDefault();
          fetch('/submitted-endpoint', {method: 'POST'}).then(function() {
            document.body.innerHTML = '<h1>Thank you for applying</h1>';
          });
        });
      </script>
    </body></html>
    """
    clicks = {"count": 0}
    _rt, orch = resources.new_orchestrator()
    sid, _page, _b = await _start_orch_handoff(
        orch,
        resources,
        engine,
        factory,
        app_id=app_id,
        uid=uid,
        html=resume_html,
        use_real_resume_cb=True,
        on_ping=lambda: clicks.__setitem__("count", clicks["count"] + 1),
    )

    await orch.request_verification(bind=engine, session_id=sid, user_id=uid)
    # CAPTCHA not solved yet: first attempt fails validation -> back to WAITING_FOR_CAPTCHA.
    await _wait_session_state(orch, engine, sid, uid, {AutomationSessionState.WAITING_FOR_CAPTCHA})
    assert clicks["count"] == 0

    # Now solve via JS on live page and verify again (get live page from runtime).
    live = orch.runtime.get_local(sid)
    assert live is not None
    await live.page.evaluate("document.getElementById('solve_btn').click()")
    await orch.request_verification(bind=engine, session_id=sid, user_id=uid)
    done = await _wait_session_state(orch, engine, sid, uid, {AutomationSessionState.COMPLETED})
    assert done.failure_category is None
    final = await _load_app(factory, app_id)
    assert final.status == PipelineStatus.SUBMITTED.value
    assert final.submitted_at is not None
    assert final.submit_attempted is True
    assert clicks["count"] == 1


@pytest.mark.asyncio
async def test_resume_captcha_reappears_after_submit_click_marks_needs_verification(
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
    resources: GuardResources,
    api_client: AsyncClient,
) -> None:
    engine, factory = db_env
    uid, app_id, _job_id, token = await _seed_app(factory)
    resume_html = """
    <html><body>
      <form id="application_form" onsubmit="return false">
        <input id="full_name" name="full_name" type="text" style="width:200px;height:28px" />
        <div class="g-recaptcha" id="capw" data-sitekey="site-secret"
             style="display:block;width:304px;height:78px;background:#ddd"></div>
        <button type="button" id="solve_btn" style="width:120px;height:34px"
          onclick="
            const old = document.getElementById('capw'); if (old) old.remove();
            const oldBtn = document.getElementById('solve_btn'); if (oldBtn) oldBtn.remove();
            const ta=document.createElement('textarea');
            ta.name='g-recaptcha-response'; ta.style.display='none';
            ta.value='offline-solved-token'; document.body.appendChild(ta);
          ">Solve</button>
        <button type="submit" id="submit_app" style="width:120px;height:38px">Submit</button>
      </form>
      <script>
        document.getElementById('application_form').addEventListener('submit', function(ev) {
          ev.preventDefault();
          fetch('/submit-ping', {method: 'POST'});
          // Like grecaptcha.reset(): a fresh unsolved widget has an empty response token.
          document.querySelectorAll("textarea[name='g-recaptcha-response']").forEach(function(e) { e.value = ''; });
          const div = document.createElement('div');
          div.className = 'g-recaptcha';
          div.id = 'reappeared_cap';
          div.setAttribute('data-sitekey', 'site-secret');
          div.style.cssText = 'display:block;width:304px;height:78px;background:#ccc';
          document.body.appendChild(div);
        });
      </script>
    </body></html>
    """
    clicks = {"count": 0}
    _rt, orch = resources.new_orchestrator()
    sid, _page, _b = await _start_orch_handoff(
        orch,
        resources,
        engine,
        factory,
        app_id=app_id,
        uid=uid,
        html=resume_html,
        use_real_resume_cb=True,
        on_ping=lambda: clicks.__setitem__("count", clicks["count"] + 1),
    )

    live = orch.runtime.get_local(sid)
    assert live is not None
    await live.page.evaluate("document.getElementById('solve_btn').click()")
    await orch.request_verification(bind=engine, session_id=sid, user_id=uid)
    failed = await _wait_session_state(orch, engine, sid, uid, {AutomationSessionState.FAILED})
    assert failed.failure_category == "captcha_reappeared"
    assert clicks["count"] == 1

    row = await _load_app(factory, app_id)
    assert row.submit_attempted is True
    assert row.status == PipelineStatus.NEEDS_VERIFICATION.value
    assert row.missing_fields == [POST_SUBMIT_VERIFICATION_MARKER]

    with pytest.raises(InvalidStateTransitionError):
        await orch.request_verification(bind=engine, session_id=sid, user_id=uid)
    r = await api_client.post(
        f"{API_PREFIX}/applications/{app_id}/run-form", headers=_auth(token)
    )
    assert r.status_code == 409
    assert clicks["count"] == 1


@pytest.mark.asyncio
async def test_resume_stale_token_detector_miss_still_blocks_unverified_submit(
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
    resources: GuardResources,
    api_client: AsyncClient,
) -> None:
    """Even if stale token makes detect_captcha miss a re-rendered widget, unverified
    post-submit outcome keeps application needs_verification and blocks reruns."""
    engine, factory = db_env
    uid, app_id, _job_id, token = await _seed_app(factory)
    resume_html = _default_handoff_html().replace(
        "</form>",
        "</form><script>"
        "document.getElementById('application_form').addEventListener('submit', function(ev) {"
        "ev.preventDefault(); fetch('/submit-ping', {method: 'POST'});"
        "const div = document.createElement('div'); div.className = 'g-recaptcha';"
        "div.setAttribute('data-sitekey', 'sk2');"
        "div.style.cssText = 'display:block;width:304px;height:78px';"
        "document.body.appendChild(div); });</script>",
    )
    clicks = {"count": 0}
    _rt, orch = resources.new_orchestrator()
    sid, _page, _b = await _start_orch_handoff(
        orch,
        resources,
        engine,
        factory,
        app_id=app_id,
        uid=uid,
        html=resume_html,
        use_real_resume_cb=True,
        on_ping=lambda: clicks.__setitem__("count", clicks["count"] + 1),
    )
    live = orch.runtime.get_local(sid)
    assert live is not None
    await live.page.evaluate("document.getElementById('solve_btn').click()")
    await orch.request_verification(bind=engine, session_id=sid, user_id=uid)
    done = await _wait_session_state(orch, engine, sid, uid, {AutomationSessionState.COMPLETED})
    assert done.state == AutomationSessionState.COMPLETED.value
    assert clicks["count"] == 1

    row = await _load_app(factory, app_id)
    assert row.submit_attempted is True
    assert row.submitted_at is None
    assert row.status == PipelineStatus.NEEDS_VERIFICATION.value
    assert row.missing_fields == [POST_SUBMIT_VERIFICATION_MARKER]
    r = await api_client.post(
        f"{API_PREFIX}/applications/{app_id}/run-form", headers=_auth(token)
    )
    assert r.status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["resume_timeout", "resume_failed"])
async def test_resume_timeout_and_crash_after_click_stay_blocked(
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
    resources: GuardResources,
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    engine, factory = db_env
    import app.apply.form_runner as fr

    uid, app_id, _job_id, token = await _seed_app(factory)
    html = """
    <html><body><form id='application_form' onsubmit='return false'>
      <input id='full_name' name='full_name' type='text' value='' style='width:200px;height:28px' />
      <div class='g-recaptcha' id='capw' data-sitekey='sk'
           style='display:block;width:304px;height:78px;background:#ddd'></div>
      <button type='button' id='solve_btn' style='width:120px;height:34px'
        onclick="document.getElementById('capw').remove();
          const ta=document.createElement('textarea'); ta.name='g-recaptcha-response';
          ta.style.display='none'; ta.value='tok'; document.body.appendChild(ta);">Solve</button>
      <button type='submit' id='submit_app' style='width:120px;height:38px'
        onclick="event.preventDefault(); fetch('/submit-ping', {method: 'POST'});">Submit</button>
    </form></body></html>
    """
    clicks = {"count": 0}

    async def _slow_or_failing_shot(*args: Any, **kwargs: Any) -> str | None:
        if mode == "resume_timeout":
            await asyncio.sleep(15.0)
            return None
        raise RuntimeError("simulated crash while capturing post-submit screenshot")

    monkeypatch.setattr(settings_patch, "captcha_resume_timeout_seconds", 4.0)
    monkeypatch.setattr(fr, "_save_proof_screenshot", _slow_or_failing_shot)

    _rt, orch = resources.new_orchestrator()
    sid, _page, _b = await _start_orch_handoff(
        orch,
        resources,
        engine,
        factory,
        app_id=app_id,
        uid=uid,
        html=html,
        use_real_resume_cb=True,
        on_ping=lambda: clicks.__setitem__("count", clicks["count"] + 1),
    )
    live = orch.runtime.get_local(sid)
    assert live is not None
    await live.page.evaluate("document.getElementById('solve_btn').click()")
    await orch.request_verification(bind=engine, session_id=sid, user_id=uid)
    failed = await _wait_session_state(
        orch, engine, sid, uid, {AutomationSessionState.FAILED}, timeout=20.0
    )
    assert failed.failure_category == mode
    assert clicks["count"] == 1

    row = await _load_app(factory, app_id)
    assert row.submit_attempted is True
    assert row.status == PipelineStatus.NEEDS_VERIFICATION.value
    assert row.missing_fields == [POST_SUBMIT_VERIFICATION_MARKER]

    r = await api_client.post(
        f"{API_PREFIX}/applications/{app_id}/run-form", headers=_auth(token)
    )
    assert r.status_code == 409


@pytest.mark.asyncio
async def test_cancel_during_resuming_survives_late_callback_write_and_never_runs_twice(
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
    resources: GuardResources,
) -> None:
    engine, factory = db_env
    uid, app_id, _job_id, _tok = await _seed_app(factory)
    _rt, orch = resources.new_orchestrator()

    entered = asyncio.Event()
    release = asyncio.Event()
    callback_committed = asyncio.Event()
    calls = {"count": 0}

    async def _cb(
        page: Page, stage: str, s_db: AsyncSession, fresh_app: Application
    ) -> FormExecutionResult:
        calls["count"] += 1
        claimed = await claim_submit_attempt(s_db, fresh_app, "resume")
        assert claimed is True
        entered.set()
        await release.wait()
        # Simulate late callback writing needs_input AFTER user cancelled.
        fresh_app.status = PipelineStatus.NEEDS_INPUT.value
        fresh_app.missing_fields = ["work_authorization"]
        await s_db.commit()
        callback_committed.set()
        return FormExecutionResult(
            status=PipelineStatus.NEEDS_INPUT,
            dry_run=False,
            filled_fields=[],
            missing_fields=["work_authorization"],
            message="late non-captcha input needed",
        )

    sid, _page, _browser = await _start_orch_handoff(
        orch, resources, engine, factory, app_id=app_id, uid=uid, resume_cb=_cb
    )
    live = orch.runtime.get_local(sid)
    assert live is not None
    await live.page.evaluate("document.getElementById('solve_btn').click()")
    await orch.request_verification(bind=engine, session_id=sid, user_id=uid)
    await asyncio.wait_for(entered.wait(), timeout=10.0)

    cancelled = await orch.cancel_session(bind=engine, session_id=sid, user_id=uid)
    assert cancelled.state == AutomationSessionState.INTERRUPTED.value
    assert cancelled.failure_category == "user_cancelled"
    row_mid = await _load_app(factory, app_id)
    assert row_mid.submit_attempted is True
    assert row_mid.status == PipelineStatus.NEEDS_VERIFICATION.value

    release.set()
    await asyncio.wait_for(callback_committed.wait(), timeout=10.0)

    # Give the owner loop a moment to run its post-COMPLETED-CAS guard, then verify it
    # overrode the late needs_input write and session stayed INTERRUPTED.
    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline:
        final_app = await _load_app(factory, app_id)
        if (
            final_app.status == PipelineStatus.NEEDS_VERIFICATION.value
            and final_app.missing_fields == [POST_SUBMIT_VERIFICATION_MARKER]
        ):
            break
        await asyncio.sleep(0.05)
    await asyncio.sleep(0.4)
    final_app = await _load_app(factory, app_id)
    final_s = await _load_session(factory, sid)
    assert final_s.state == AutomationSessionState.INTERRUPTED.value
    assert final_app.submit_attempted is True
    assert final_app.status == PipelineStatus.NEEDS_VERIFICATION.value
    assert final_app.missing_fields == [POST_SUBMIT_VERIFICATION_MARKER]
    assert calls["count"] == 1


@pytest.mark.asyncio
async def test_pre_submit_resume_blocked_if_submit_attempt_already_unresolved(
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
    resources: GuardResources,
) -> None:
    engine, factory = db_env
    uid, app_id, _job_id, _tok = await _seed_app(factory, submit_attempted=True)
    async with factory() as db:
        await db.execute(
            update(Application)
            .where(Application.id == app_id)
            .values(
                status=PipelineStatus.NEEDS_INPUT.value,
                missing_fields=["captcha_required"],
            )
        )
        await db.commit()

    _rt, orch = resources.new_orchestrator()
    pings = {"count": 0}
    html = _default_handoff_html().replace(
        "<button type='submit' id='submit_app'",
        "<button type='submit' id='submit_app' onclick=\"fetch('/submit-ping', {method: 'POST'})\"",
    )
    sid, _page, _b = await _start_orch_handoff(
        orch,
        resources,
        engine,
        factory,
        app_id=app_id,
        uid=uid,
        html=html,
        use_real_resume_cb=True,
        on_ping=lambda: pings.__setitem__("count", pings["count"] + 1),
    )
    live = orch.runtime.get_local(sid)
    assert live is not None
    await live.page.evaluate("document.getElementById('solve_btn').click()")
    await orch.request_verification(bind=engine, session_id=sid, user_id=uid)
    done = await _wait_session_state(orch, engine, sid, uid, {AutomationSessionState.COMPLETED})
    assert done.state == AutomationSessionState.COMPLETED.value
    assert pings["count"] == 0
    row = await _load_app(factory, app_id)
    assert row.status == PipelineStatus.NEEDS_VERIFICATION.value
    assert row.submit_attempted is True


@pytest.mark.asyncio
async def test_post_submit_resume_unverified_completes_session_but_keeps_app_guarded(
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
    resources: GuardResources,
    api_client: AsyncClient,
) -> None:
    engine, factory = db_env
    uid, app_id, _job_id, token = await _seed_app(factory, submit_attempted=True)
    _rt, orch = resources.new_orchestrator()

    # Validator passes (confirmation visible), then resume reports unverified (e.g. confirmation
    # vanished mid-resume). Session CAS COMPLETED must not clear the app's needs_verification.
    html = _default_handoff_html().replace(
        "</body>",
        "<h1>Thank you for applying</h1></body>",
    )
    unverified_cb = _simple_resume_cb(
        status=PipelineStatus.NEEDS_VERIFICATION,
        missing=[POST_SUBMIT_VERIFICATION_MARKER],
    )
    sid, _p, _b = await _start_orch_handoff(
        orch,
        resources,
        engine,
        factory,
        app_id=app_id,
        uid=uid,
        stage="post_submit",
        html=html,
        resume_cb=unverified_cb,
    )
    live = orch.runtime.get_local(sid)
    assert live is not None
    await live.page.evaluate("document.getElementById('solve_btn').click()")
    await orch.request_verification(bind=engine, session_id=sid, user_id=uid)
    done = await _wait_session_state(orch, engine, sid, uid, {AutomationSessionState.COMPLETED})
    assert done.state == AutomationSessionState.COMPLETED.value
    row = await _load_app(factory, app_id)
    assert row.submit_attempted is True
    assert row.status == PipelineStatus.NEEDS_VERIFICATION.value
    assert row.missing_fields == [POST_SUBMIT_VERIFICATION_MARKER]
    r = await api_client.post(
        f"{API_PREFIX}/applications/{app_id}/run-form", headers=_auth(token)
    )
    assert r.status_code == 409


@pytest.mark.asyncio
async def test_pre_submit_cancel_and_expire_with_no_attempt_leave_app_rerunnable(
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
    resources: GuardResources,
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, factory = db_env
    _rt, orch = resources.new_orchestrator()

    uid1, app_id1, _j1, _t1 = await _seed_app(factory)
    sid1, _p1, _b1 = await _start_orch_handoff(
        orch, resources, engine, factory, app_id=app_id1, uid=uid1, stage="pre_submit"
    )
    await orch.cancel_session(bind=engine, session_id=sid1, user_id=uid1)
    row1 = await _load_app(factory, app_id1)
    assert row1.submit_attempted is False
    assert row1.status != PipelineStatus.NEEDS_VERIFICATION.value
    assert has_unresolved_submit_attempt(row1) is False

    uid2, app_id2, _j2, _t2 = await _seed_app(factory)
    sid2, _p2, _b2 = await _start_orch_handoff(
        orch, resources, engine, factory, app_id=app_id2, uid=uid2, stage="pre_submit"
    )
    async with factory() as db:
        await db.execute(
            update(AutomationSession)
            .where(AutomationSession.id == sid2)
            .values(expires_at=datetime.now(UTC) + timedelta(seconds=0.5))
        )
        await db.commit()
    await _wait_session_state(orch, engine, sid2, uid2, {AutomationSessionState.EXPIRED})
    row2 = await _load_app(factory, app_id2)
    assert row2.submit_attempted is False
    assert row2.status != PipelineStatus.NEEDS_VERIFICATION.value

    # Prove dry-run rerun works (not blocked by submit guard, never clicks).
    monkeypatch.setattr(settings_patch, "dry_run", True)
    srv = await resources.make_server(mode="confirmed")
    async with factory() as db:
        app_orm = await db.get(Application, app_id2)
        assert app_orm is not None
        res = await run_browser_form(
            db,
            app_orm,
            srv.url,
            "career_form",
            "#submit_app",
            _simple_fill_callback,
            storage=FakeStorage(),
            mail_sender=NullMailSender(),
        )
    assert res.status == PipelineStatus.DRAFTED
    assert res.dry_run is True
    assert srv.post_count == 0


# ---------------------------------------------------------------------------
# Resolution API, Mark Applied, dashboard counts, and security edges
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_resolution_endpoint_semantics_authz_and_dashboard_count(
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
    api_client: AsyncClient,
) -> None:
    _engine, factory = db_env
    _uid, app_id, _job_id, token = await _seed_app(factory, submit_attempted=True)
    async with factory() as db:
        await db.execute(
            update(Application)
            .where(Application.id == app_id)
            .values(status=PipelineStatus.NEEDS_VERIFICATION.value)
        )
        await db.commit()

    summ = await api_client.get(f"{API_PREFIX}/dashboard/summary", headers=_auth(token))
    assert summ.status_code == 200, summ.text
    base_count = summ.json()["needs_verification_count"]
    assert base_count >= 1

    _uid_b, _app_b, _j_b, token_b = await _seed_app(factory)
    cross = await api_client.post(
        f"{API_PREFIX}/applications/{app_id}/submit-attempt-resolution",
        json={"resolution": "not_submitted"},
        headers=_auth(token_b),
    )
    assert cross.status_code == 404

    unauth = await api_client.post(
        f"{API_PREFIX}/applications/{app_id}/submit-attempt-resolution",
        json={"resolution": "not_submitted"},
    )
    assert unauth.status_code == 401

    bad_enum = await api_client.post(
        f"{API_PREFIX}/applications/{app_id}/submit-attempt-resolution",
        json={"resolution": "maybe"},
        headers=_auth(token),
    )
    assert bad_enum.status_code == 422
    extra = await api_client.post(
        f"{API_PREFIX}/applications/{app_id}/submit-attempt-resolution",
        json={"resolution": "not_submitted", "force": True},
        headers=_auth(token),
    )
    assert extra.status_code == 422

    ok = await api_client.post(
        f"{API_PREFIX}/applications/{app_id}/submit-attempt-resolution",
        json={"resolution": "submitted"},
        headers=_auth(token),
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "submitted"
    assert ok.json()["submit_attempted"] is True
    assert ok.json()["submitted_at"] is not None

    ok_again = await api_client.post(
        f"{API_PREFIX}/applications/{app_id}/submit-attempt-resolution",
        json={"resolution": "submitted"},
        headers=_auth(token),
    )
    assert ok_again.status_code == 200
    assert ok_again.json()["status"] == "submitted"

    summ_after = await api_client.get(f"{API_PREFIX}/dashboard/summary", headers=_auth(token))
    assert summ_after.json()["needs_verification_count"] == base_count - 1

    async with factory() as db:
        ev = list(
            (
                await db.execute(
                    select(ApplicationLog).where(
                        ApplicationLog.application_id == app_id,
                        ApplicationLog.event == ApplicationEvent.SUBMIT_ATTEMPT_RESOLVED.value,
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(ev) == 1


@pytest.mark.asyncio
async def test_patch_mark_applied_resolves_unresolved_attempt_and_blocks_other_statuses(
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
    api_client: AsyncClient,
) -> None:
    _engine, factory = db_env
    _uid, app_id, _job_id, token = await _seed_app(factory, submit_attempted=True)
    async with factory() as db:
        await db.execute(
            update(Application)
            .where(Application.id == app_id)
            .values(
                status=PipelineStatus.NEEDS_VERIFICATION.value,
                missing_fields=[POST_SUBMIT_VERIFICATION_MARKER],
            )
        )
        await db.commit()

    pr = await api_client.patch(
        f"{API_PREFIX}/applications/{app_id}",
        json={"status": "submitted"},
        headers=_auth(token),
    )
    assert pr.status_code == 200, pr.text
    assert pr.json()["status"] == "submitted"
    assert pr.json()["submitted_at"] is not None
    assert pr.json()["missing_fields"] == []
    assert pr.json()["submit_attempted"] is True

    rr = await api_client.post(
        f"{API_PREFIX}/applications/{app_id}/submit-attempt-resolution",
        json={"resolution": "not_submitted"},
        headers=_auth(token),
    )
    assert rr.status_code == 409


@pytest.mark.asyncio
async def test_resolve_not_submitted_blocked_while_session_is_resuming(
    db_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession]],
    settings_patch: Any,
    api_client: AsyncClient,
) -> None:
    _engine, factory = db_env
    uid, app_id, _job_id, token = await _seed_app(factory, submit_attempted=True)
    now = datetime.now(UTC)
    async with factory() as db:
        db.add(
            AutomationSession(
                id=str(uuid.uuid4()),
                user_id=uid,
                application_id=app_id,
                state=AutomationSessionState.RESUMING.value,
                version=1,
                provider="recaptcha",
                owner_instance_id=str(uuid.uuid4()),
                checkpoint={"stage": "pre_submit"},
                verification_attempts=1,
                detected_at=now,
                expires_at=now + timedelta(minutes=5),
                heartbeat_at=now,
                created_at=now,
                updated_at=now,
            )
        )
        await db.commit()

    rr = await api_client.post(
        f"{API_PREFIX}/applications/{app_id}/submit-attempt-resolution",
        json={"resolution": "not_submitted"},
        headers=_auth(token),
    )
    assert rr.status_code == 409
    assert "resuming" in rr.json()["detail"].lower()
