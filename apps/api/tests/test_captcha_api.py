import asyncio
import base64
import json
import socket
import time
import uuid
from collections.abc import AsyncGenerator, Callable
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from playwright.async_api import Browser, Page, Playwright, async_playwright
from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed
from websockets.typing import Subprotocol

from app.apply.base import OutgoingEmail
from app.apply.form_runner import FormExecutionResult
from app.core.auth import create_access_token
from app.core.config import get_settings
from app.core.db import Base, get_db
from app.core.storage import get_storage
from app.main import app
from app.models.application import Application
from app.models.job import JobPosting
from app.models.user import User
from app.schemas.common import PipelineStatus
from app.services.captcha import get_captcha_orchestrator
from app.services.captcha_runtime import get_captcha_runtime
from tests.conftest import FakeStorage

API_PREFIX = "/api/v1"
FIXTURE_URL = "https://offline-jobs.local/apply/99?secret=QUERY_TOKEN_SECRET#top"

HTML_WITH_CAPTCHA = """
<html><body style="margin:0;height:1200px">
  <h1>Application Form</h1>
  <form id="application_form" onsubmit="return false">
    <input id="full_name" name="full_name" type="text"
           style="position:absolute;left:20px;top:60px;width:240px;height:30px" />
    <div class="g-recaptcha" data-sitekey="api-test-sitekey-SECRET" id="widget"
         style="position:absolute;left:20px;top:110px;width:304px;height:78px;background:#ddd"></div>
    <button type="button" id="solve_btn"
            style="position:absolute;left:20px;top:210px;width:160px;height:36px"
            onclick="
              document.getElementById('widget').remove();
              window.captchaSolved = true;
              const ta = document.createElement('textarea');
              ta.name = 'g-recaptcha-response';
              ta.style.display = 'none';
              ta.value = 'offline-solved-token-should-not-leak';
              document.body.appendChild(ta);
            ">Solve offline</button>
    <button type="submit" id="submit_app"
            style="position:absolute;left:20px;top:270px;width:160px;height:36px">Submit</button>
  </form>
</body></html>
"""


class NullMailSender:
    async def send(self, message: OutgoingEmail) -> None:
        return None


@pytest.fixture
async def api_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[
    tuple[AsyncEngine, async_sessionmaker[AsyncSession], FakeStorage], None
]:
    settings = get_settings()
    monkeypatch.setattr(settings, "captcha_handoff_enabled", True)
    monkeypatch.setattr(settings, "captcha_detection_poll_interval_seconds", 0.1)
    monkeypatch.setattr(settings, "captcha_screenshot_min_interval_seconds", 0.05)
    monkeypatch.setattr(settings, "captcha_interaction_min_interval_seconds", 0.15)
    monkeypatch.setattr(settings, "captcha_verification_timeout_seconds", 60.0)
    monkeypatch.setattr(settings, "captcha_browser_session_timeout_seconds", 180.0)
    monkeypatch.setattr(settings, "captcha_owner_heartbeat_timeout_seconds", 30.0)
    monkeypatch.setattr(settings, "captcha_ws_frame_interval_seconds", 0.6)
    monkeypatch.setattr(settings, "captcha_resume_timeout_seconds", 30.0)

    db_path = tmp_path / "captcha_api.db"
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
    fake_storage = FakeStorage()

    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_storage] = lambda: fake_storage

    yield engine, factory, fake_storage

    await get_captcha_runtime().close_all_local()
    await get_captcha_orchestrator().drain_background_tasks(timeout=10.0)
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_storage, None)
    await engine.dispose()


@pytest.fixture
async def ws_base_url(api_env: Any) -> AsyncGenerator[str, None]:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="error",
        lifespan="off",
        access_log=False,
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    deadline = time.monotonic() + 10.0
    while not server.started and time.monotonic() < deadline:
        if task.done():
            raise AssertionError("uvicorn test server failed to start")
        await asyncio.sleep(0.02)
    assert server.started, "uvicorn did not start in time"
    try:
        yield f"ws://127.0.0.1:{port}{API_PREFIX}"
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, timeout=10.0)


async def _make_user(
    factory: async_sessionmaker[AsyncSession],
    *,
    role: str = "user",
    email_prefix: str = "user",
) -> tuple[str, str, str]:
    uid = str(uuid.uuid4())
    email = f"{email_prefix}-{uid[:8]}@example.test"
    async with factory() as db:
        db.add(User(id=uid, email=email, role=role))
        await db.commit()
    token = create_access_token(uid, email, role)
    return uid, email, token


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _seed_application(
    factory: async_sessionmaker[AsyncSession], user_id: str
) -> str:
    async with factory() as db:
        job = JobPosting(
            user_id=user_id,
            source="greenhouse",
            external_id=uuid.uuid4().hex,
            title="Backend Engineer",
            company="Offline Inc",
            url=FIXTURE_URL,
        )
        db.add(job)
        await db.flush()
        app_row = Application(
            user_id=user_id,
            job_id=job.id,
            status=PipelineStatus.QUEUED.value,
            apply_method="career_form",
            missing_fields=[],
            prepared_answers={},
        )
        db.add(app_row)
        await db.commit()
        return app_row.id


async def _launch_page(html: str = HTML_WITH_CAPTCHA) -> tuple[Playwright, Browser, Page]:
    pw = await async_playwright().start()
    browser = await pw.chromium.launch(headless=True)
    context = await browser.new_context(viewport={"width": 1000, "height": 700})

    async def _router(route: Any) -> None:
        url: str = route.request.url
        if url.startswith("https://offline-jobs.local/"):
            await route.fulfill(status=200, content_type="text/html", body=html)
        else:
            await route.abort()

    await context.route("**/*", _router)
    page = await context.new_page()
    await page.goto(FIXTURE_URL, wait_until="domcontentloaded")
    return pw, browser, page


async def _make_handoff(
    engine: AsyncEngine,
    factory: async_sessionmaker[AsyncSession],
    storage: FakeStorage | None,
    user_id: str,
    *,
    stage: str = "pre_submit",
    html: str = HTML_WITH_CAPTCHA,
    on_resume_status: PipelineStatus = PipelineStatus.SUBMITTED,
) -> tuple[str, str, Page, list[str]]:
    from app.apply.captcha import detect_captcha

    app_id = await _seed_application(factory, user_id)
    orch = get_captcha_orchestrator()
    pw, browser, page = await _launch_page(html)
    context = page.context
    try:
        det = await detect_captcha(page)
        assert det.active_challenge is True
        async with factory() as db:
            app_orm = await db.get(Application, app_id)
            assert app_orm is not None

        resume_calls: list[str] = []

        async def _resume_cb(
            p_page: Page,
            cb_stage: str,
            s_db: AsyncSession,
            fresh_app: Application,
        ) -> FormExecutionResult:
            resume_calls.append(cb_stage)
            fresh_app.status = on_resume_status.value
            fresh_app.missing_fields = []
            if on_resume_status == PipelineStatus.SUBMITTED:
                from datetime import UTC, datetime

                fresh_app.submitted_at = datetime.now(UTC)
            await s_db.commit()
            return FormExecutionResult(
                status=on_resume_status,
                dry_run=False,
                filled_fields=["full_name"],
                missing_fields=[],
                message="resumed after CAPTCHA",
            )

        from app.apply.form_runner import _inspect_post_submit

        sid, transferred = await orch.start_handoff(
            bind=engine,
            application=app_orm,
            detection=det,
            target_url=FIXTURE_URL,
            event_prefix="career_form",
            submit_selector="#submit_app",
            stage=stage,
            filled_fields=["full_name"],
            dry_run=False,
            browser=browser,
            context=context,
            page=page,
            playwright=pw,
            storage=storage,
            resume_callback=_resume_cb,
            post_submit_inspector=_inspect_post_submit,
            mail_sender=NullMailSender(),
        )
        assert sid is not None and transferred is True
        return sid, app_id, page, resume_calls
    except Exception:
        await browser.close()
        await pw.stop()
        raise


async def _seed_plain_session(
    factory: async_sessionmaker[AsyncSession],
    user_id: str,
    app_id: str,
    state: str,
) -> str:
    from datetime import UTC, datetime, timedelta

    from app.models.automation import AutomationSession

    sid = str(uuid.uuid4())
    now = datetime.now(UTC)
    async with factory() as db:
        db.add(
            AutomationSession(
                id=sid,
                user_id=user_id,
                application_id=app_id,
                state=state,
                version=2,
                provider="recaptcha",
                owner_instance_id=str(uuid.uuid4()),
                checkpoint={"stage": "pre_submit", "target_url": "https://offline-jobs.local/apply/99"},
                verification_attempts=0,
                detected_at=now,
                expires_at=now + timedelta(minutes=5),
                heartbeat_at=now,
                created_at=now,
                updated_at=now,
            )
        )
        await db.commit()
    return sid


async def _recv_json_where(
    ws: ClientConnection,
    pred: Callable[[dict[str, Any]], bool],
    *,
    timeout: float = 10.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssertionError("Timed out waiting for matching WebSocket message")
        raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
        assert isinstance(raw, str)
        msg: dict[str, Any] = json.loads(raw)
        if pred(msg):
            return msg
        if msg.get("type") == "error":
            raise AssertionError(f"Unexpected WebSocket error reply: {msg}")


async def _expect_ws_close(
    uri: str,
    expected_code: int,
    *,
    subprotocols: list[Subprotocol] | None = None,
    expect_initial_state: bool = False,
    expected_subprotocol: str | None = None,
) -> None:
    async with connect(
        uri, subprotocols=subprotocols, proxy=None, open_timeout=8, close_timeout=5
    ) as ws:
        if expected_subprotocol is not None:
            assert ws.subprotocol == expected_subprotocol
        elif subprotocols:
            assert ws.subprotocol in {str(s) for s in subprotocols} or ws.subprotocol == "bearer" 
        if expect_initial_state:
            first = json.loads(await asyncio.wait_for(ws.recv(), timeout=8))
            assert first["type"] == "state"
        with pytest.raises(ConnectionClosed) as exc_info:
            await asyncio.wait_for(ws.recv(), timeout=8)
        assert exc_info.value.rcvd is not None
        assert exc_info.value.rcvd.code == expected_code


from httpx import ASGITransport, AsyncClient


@pytest.fixture
async def http_client(api_env: Any) -> AsyncGenerator[AsyncClient, None]:
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as ac:
        yield ac


async def test_rest_list_detail_screenshot_snapshot_and_openapi(
    http_client: AsyncClient,
    api_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession], FakeStorage],
) -> None:
    engine, factory, storage = api_env
    uid, _, token = await _make_user(factory)
    sid, app_id, _, _ = await _make_handoff(engine, factory, storage, uid)

    # List all and active-only filter.
    r = await http_client.get(f"{API_PREFIX}/automation-sessions", headers=_auth_headers(token))
    assert r.status_code == 200, r.text
    items = r.json()
    assert len(items) == 1
    item = items[0]
    assert item["id"] == sid
    assert item["application_id"] == app_id
    assert item["state"] == "waiting_for_captcha"
    assert item["provider"] == "recaptcha"
    assert item["screenshot_available"] is True
    assert item["remaining_seconds"] > 0
    assert "?" not in item["target_url"] and "#" not in item["target_url"]
    assert "QUERY_TOKEN_SECRET" not in json.dumps(item)

    r = await http_client.get(
        f"{API_PREFIX}/automation-sessions",
        params={"active_only": "true", "state": "waiting_for_captcha", "limit": 10},
        headers=_auth_headers(token),
    )
    assert r.status_code == 200 and len(r.json()) == 1

    # Per-application list.
    r = await http_client.get(
        f"{API_PREFIX}/applications/{app_id}/automation-sessions",
        headers=_auth_headers(token),
    )
    assert r.status_code == 200 and [s["id"] for s in r.json()] == [sid]

    # Detail.
    r = await http_client.get(
        f"{API_PREFIX}/automation-sessions/{sid}", headers=_auth_headers(token)
    )
    assert r.status_code == 200 and r.json()["id"] == sid
    assert r.json()["version"] >= 2

    # Live screenshot (PNG, no-store).
    r = await http_client.get(
        f"{API_PREFIX}/automation-sessions/{sid}/screenshot", headers=_auth_headers(token)
    )
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "image/png"
    assert r.headers["cache-control"] == "no-store"
    assert r.content[:8] == b"\x89PNG\r\n\x1a\n"

    # Stored initial snapshot from object storage.
    r = await http_client.get(
        f"{API_PREFIX}/automation-sessions/{sid}/snapshot", headers=_auth_headers(token)
    )
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "image/png"
    assert r.content[:8] == b"\x89PNG\r\n\x1a\n"

    # Session without stored snapshot -> 404 on /snapshot (and 404 when storage lacks key).
    app2 = await _seed_application(factory, uid)
    sid_plain = await _seed_plain_session(
        factory, uid, app2, "pending"
    )
    r = await http_client.get(
        f"{API_PREFIX}/automation-sessions/{sid_plain}/snapshot", headers=_auth_headers(token)
    )
    assert r.status_code == 404

    # Query param validation -> 422.
    for params in ({"limit": 0}, {"limit": 500}, {"state": "not_a_state"}):
        r = await http_client.get(
            f"{API_PREFIX}/automation-sessions",
            params=params,
            headers=_auth_headers(token),
        )
        assert r.status_code == 422

    # OpenAPI schema: routes registered, enums and strict request schema present.
    spec = (await http_client.get("/openapi.json")).json()
    assert "/api/v1/automation-sessions" in spec["paths"]
    assert "/api/v1/automation-sessions/{session_id}/verify" in spec["paths"]
    assert "/api/v1/automation-sessions/{session_id}/interactions" in spec["paths"]
    assert "/api/v1/automation-sessions/{session_id}/cancel" in spec["paths"]
    assert "/api/v1/automation-sessions/{session_id}/screenshot" in spec["paths"]
    assert "/api/v1/automation-sessions/{session_id}/snapshot" in spec["paths"]
    schemas = spec["components"]["schemas"]
    assert set(schemas["AutomationSessionState"]["enum"]) == {
        "pending",
        "running",
        "waiting_for_captcha",
        "verifying",
        "resuming",
        "completed",
        "failed",
        "expired",
        "interrupted",
    }
    assert schemas["CaptchaInteractionRequest"]["additionalProperties"] is False
    assert "captcha_session_id" in schemas["FormFillResponse"]["properties"]


async def test_rest_auth_and_cross_user_isolation(
    http_client: AsyncClient,
    api_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession], FakeStorage],
) -> None:
    engine, factory, storage = api_env
    uid_a, _, _token_a = await _make_user(factory)
    uid_b, _, token_b = await _make_user(factory)
    _, _, token_viewer = await _make_user(factory, role="viewer")
    sid_a, app_a, _, _ = await _make_handoff(engine, factory, storage, uid_a)
    assert uid_b != uid_a

    # Unauthenticated -> 401 on all REST endpoints.
    unauth_calls = [
        http_client.get(f"{API_PREFIX}/automation-sessions"),
        http_client.get(f"{API_PREFIX}/automation-sessions/{sid_a}"),
        http_client.get(f"{API_PREFIX}/automation-sessions/{sid_a}/screenshot"),
        http_client.get(f"{API_PREFIX}/automation-sessions/{sid_a}/snapshot"),
        http_client.get(f"{API_PREFIX}/applications/{app_a}/automation-sessions"),
        http_client.post(
            f"{API_PREFIX}/automation-sessions/{sid_a}/interactions",
            json={"action": "click", "x": 10, "y": 10},
        ),
        http_client.post(f"{API_PREFIX}/automation-sessions/{sid_a}/verify"),
        http_client.post(f"{API_PREFIX}/automation-sessions/{sid_a}/cancel"),
    ]
    for coro in unauth_calls:
        resp = await coro
        assert resp.status_code == 401, resp.text

    r = await http_client.get(
        f"{API_PREFIX}/automation-sessions", headers={"Authorization": "Bearer garbage"}
    )
    assert r.status_code == 401

    # Cross-user isolation: user B sees empty list and 404 on every user A resource.
    r = await http_client.get(
        f"{API_PREFIX}/automation-sessions", headers=_auth_headers(token_b)
    )
    assert r.status_code == 200 and r.json() == []

    cross_user_requests = [
        http_client.get(
            f"{API_PREFIX}/automation-sessions/{sid_a}", headers=_auth_headers(token_b)
        ),
        http_client.get(
            f"{API_PREFIX}/automation-sessions/{sid_a}/screenshot",
            headers=_auth_headers(token_b),
        ),
        http_client.get(
            f"{API_PREFIX}/automation-sessions/{sid_a}/snapshot",
            headers=_auth_headers(token_b),
        ),
        http_client.get(
            f"{API_PREFIX}/applications/{app_a}/automation-sessions",
            headers=_auth_headers(token_b),
        ),
        http_client.post(
            f"{API_PREFIX}/automation-sessions/{sid_a}/interactions",
            json={"action": "click", "x": 10, "y": 10},
            headers=_auth_headers(token_b),
        ),
        http_client.post(
            f"{API_PREFIX}/automation-sessions/{sid_a}/verify",
            headers=_auth_headers(token_b),
        ),
        http_client.post(
            f"{API_PREFIX}/automation-sessions/{sid_a}/cancel",
            headers=_auth_headers(token_b),
        ),
    ]
    for coro in cross_user_requests:
        resp = await coro
        assert resp.status_code == 404, resp.text

    # User without APPLICATIONS_READ/WRITE permission -> 403.
    r = await http_client.get(
        f"{API_PREFIX}/automation-sessions", headers=_auth_headers(token_viewer)
    )
    assert r.status_code == 403
    r = await http_client.post(
        f"{API_PREFIX}/automation-sessions/{sid_a}/verify",
        headers=_auth_headers(token_viewer),
    )
    assert r.status_code == 403


async def test_rest_interactions_validation_and_terminal_conflicts(
    http_client: AsyncClient,
    api_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession], FakeStorage],
) -> None:
    engine, factory, storage = api_env
    uid, _, token = await _make_user(factory)
    sid, _app_id, page, _ = await _make_handoff(engine, factory, storage, uid)

    # Malformed request bodies -> 422 (schema extra="forbid" and validators).
    bad_payloads: list[dict[str, Any]] = [
        {},
        {"action": "evaluate_script", "script": "1+1"},
        {"action": "click", "x": 10},
        {"action": "click", "x": 10, "y": 10, "extra": "nope"},
        {"action": "press_key", "key": "F12"},
        {"action": "type_text", "text": "bad\x00text"},
        {"action": "type_text", "text": ""},
        {"action": "scroll", "delta_y": 999999},
    ]
    for payload in bad_payloads:
        r = await http_client.post(
            f"{API_PREFIX}/automation-sessions/{sid}/interactions",
            json=payload,
            headers=_auth_headers(token),
        )
        assert r.status_code == 422, (payload, r.text)

    # Rapid consecutive interactions trip per-session rate limiter -> 429 + Retry-After.
    r1 = await http_client.post(
        f"{API_PREFIX}/automation-sessions/{sid}/interactions",
        json={"action": "click", "x": 15000, "y": 10},
        headers=_auth_headers(token),
    )
    assert r1.status_code in {422, 429}
    r2 = await http_client.post(
        f"{API_PREFIX}/automation-sessions/{sid}/interactions",
        json={"action": "click", "x": 15000, "y": 10},
        headers=_auth_headers(token),
    )
    assert r2.status_code == 429, r2.text
    assert "retry-after" in r2.headers
    assert float(r2.headers["retry-after"]) > 0

    # Schema-valid coordinates outside viewport -> domain validation 422 once window elapses.
    await asyncio.sleep(0.25)
    r = await http_client.post(
        f"{API_PREFIX}/automation-sessions/{sid}/interactions",
        json={"action": "click", "x": 15000, "y": 10},
        headers=_auth_headers(token),
    )
    assert r.status_code == 422, r.text

    # Valid click on #full_name input via REST focuses and types into it.
    await asyncio.sleep(0.25)
    r = await http_client.post(
        f"{API_PREFIX}/automation-sessions/{sid}/interactions",
        json={"action": "click", "x": 60, "y": 75},
        headers=_auth_headers(token),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["dispatched"] is True and body["session"]["id"] == sid

    await asyncio.sleep(0.25)
    r = await http_client.post(
        f"{API_PREFIX}/automation-sessions/{sid}/interactions",
        json={"action": "type_text", "text": "Ada"},
        headers=_auth_headers(token),
    )
    assert r.status_code == 200, r.text
    assert await page.input_value("#full_name") == "Ada"

    # Out-of-range wait_seconds -> 422.
    r = await http_client.post(
        f"{API_PREFIX}/automation-sessions/{sid}/verify",
        params={"wait_seconds": 31},
        headers=_auth_headers(token),
    )
    assert r.status_code == 422
    r = await http_client.post(
        f"{API_PREFIX}/automation-sessions/{sid}/verify",
        params={"wait_seconds": -1},
        headers=_auth_headers(token),
    )
    assert r.status_code == 422

    # Cancel via REST returns {session: ...}; state INTERRUPTED, active_only now empty.
    r = await http_client.post(
        f"{API_PREFIX}/automation-sessions/{sid}/cancel", headers=_auth_headers(token)
    )
    assert r.status_code == 200, r.text
    assert r.json()["session"]["state"] == "interrupted"

    # Idempotent cancel on INTERRUPTED -> 200; interact and verify on INTERRUPTED -> 409.
    r = await http_client.post(
        f"{API_PREFIX}/automation-sessions/{sid}/cancel", headers=_auth_headers(token)
    )
    assert r.status_code == 200
    r = await http_client.post(
        f"{API_PREFIX}/automation-sessions/{sid}/interactions",
        json={"action": "click", "x": 60, "y": 75},
        headers=_auth_headers(token),
    )
    assert r.status_code == 409
    r = await http_client.post(
        f"{API_PREFIX}/automation-sessions/{sid}/verify", headers=_auth_headers(token)
    )
    assert r.status_code == 409

    # Completed session: verify idempotent 200, cancel 409 InvalidStateTransitionError.
    app2 = await _seed_application(factory, uid)
    completed_sid = await _seed_plain_session(factory, uid, app2, "completed")
    r = await http_client.post(
        f"{API_PREFIX}/automation-sessions/{completed_sid}/verify",
        headers=_auth_headers(token),
    )
    assert r.status_code == 200 and r.json()["state"] == "completed"
    r = await http_client.post(
        f"{API_PREFIX}/automation-sessions/{completed_sid}/cancel",
        headers=_auth_headers(token),
    )
    assert r.status_code == 409

    r = await http_client.get(
        f"{API_PREFIX}/automation-sessions",
        params={"active_only": "true"},
        headers=_auth_headers(token),
    )
    assert r.status_code == 200 and r.json() == []


async def test_rest_verify_still_active_then_solve_and_resume_to_completed(
    http_client: AsyncClient,
    api_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession], FakeStorage],
) -> None:
    engine, factory, storage = api_env
    uid, _, token = await _make_user(factory)
    sid, _app_id, page, resume_calls = await _make_handoff(
        engine, factory, storage, uid
    )

    # Verify while challenge active: bounded wait returns after validation -> waiting_for_captcha.
    r = await http_client.post(
        f"{API_PREFIX}/automation-sessions/{sid}/verify",
        params={"wait_seconds": 10},
        headers=_auth_headers(token),
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["state"] == "waiting_for_captcha"
    assert data["failure_category"] == "captcha_challenge_still_active"
    assert data["verification_attempts"] == 1
    assert resume_calls == []

    # User clicks offline solve control, then verifies again -> COMPLETED.
    box = await page.locator("#solve_btn").bounding_box()
    assert box is not None
    r = await http_client.post(
        f"{API_PREFIX}/automation-sessions/{sid}/interactions",
        json={
            "action": "click",
            "x": box["x"] + box["width"] / 2,
            "y": box["y"] + box["height"] / 2,
        },
        headers=_auth_headers(token),
    )
    assert r.status_code == 200, r.text
    # Response JSON must never contain sitekey, token, or query secrets.
    assert "api-test-sitekey-SECRET" not in r.text
    assert "offline-solved-token-should-not-leak" not in r.text
    assert "QUERY_TOKEN_SECRET" not in r.text

    r = await http_client.post(
        f"{API_PREFIX}/automation-sessions/{sid}/verify",
        params={"wait_seconds": 15},
        headers=_auth_headers(token),
    )
    assert r.status_code == 200, r.text
    final = r.json()
    assert final["state"] == "completed"
    assert final["completed_at"] is not None
    assert final["verified_at"] is not None
    assert final["failure_category"] is None
    assert resume_calls == ["pre_submit"]
    # Remaining seconds is 0 for terminal state.
    assert final["remaining_seconds"] == 0


async def test_websocket_auth_close_codes_and_subprotocols(
    ws_base_url: str,
    api_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession], FakeStorage],
) -> None:
    engine, factory, storage = api_env
    uid_a, _, token_a = await _make_user(factory)
    _, _, token_b = await _make_user(factory)
    _, _, token_viewer = await _make_user(factory, role="viewer")
    sid_a, _, _, _ = await _make_handoff(engine, factory, storage, uid_a)
    sid_completed = await _seed_plain_session(
        factory, uid_a, await _seed_application(factory, uid_a), "completed"
    )

    base = f"{ws_base_url}/automation-sessions"

    # 4401: missing token, invalid subprotocol token, invalid query token.
    await _expect_ws_close(f"{base}/{sid_a}/ws", 4401)
    await _expect_ws_close(
        f"{base}/{sid_a}/ws", 4401, subprotocols=[Subprotocol("bearer"), Subprotocol("bad.token.value")]
    )
    await _expect_ws_close(f"{base}/{sid_a}/ws?token=bad", 4401)

    # 4403: authenticated user lacking APPLICATIONS_WRITE permission.
    await _expect_ws_close(
        f"{base}/{sid_a}/ws",
        4403,
        subprotocols=[Subprotocol("bearer"), Subprotocol(token_viewer)],
        expected_subprotocol="bearer",
    )

    # 4404: cross-user session or nonexistent session.
    await _expect_ws_close(
        f"{base}/{sid_a}/ws",
        4404,
        subprotocols=[Subprotocol("bearer"), Subprotocol(token_b)],
        expected_subprotocol="bearer",
    )
    await _expect_ws_close(
        f"{base}/{uuid.uuid4()!s}/ws",
        4404,
        subprotocols=[Subprotocol("bearer"), Subprotocol(token_a)],
        expected_subprotocol="bearer",
    )

    # 4409: already-terminal session sends final state then closes with 4409.
    await _expect_ws_close(
        f"{base}/{sid_completed}/ws",
        4409,
        subprotocols=[Subprotocol("bearer"), Subprotocol(token_a)],
        expect_initial_state=True,
        expected_subprotocol="bearer",
    )

    # Query token fallback (?token=) without Sec-WebSocket-Protocol succeeds.
    async with connect(f"{base}/{sid_a}/ws?token={token_a}", proxy=None) as ws:
        assert ws.subprotocol is None
        state_msg = await _recv_json_where(ws, lambda m: m.get("type") == "state")
        assert state_msg["session"]["id"] == sid_a



async def test_websocket_live_frames_commands_and_terminal_close(
    ws_base_url: str,
    api_env: tuple[AsyncEngine, async_sessionmaker[AsyncSession], FakeStorage],
) -> None:
    engine, factory, storage = api_env
    uid, _, token = await _make_user(factory)
    sid, _, page, resume_calls = await _make_handoff(engine, factory, storage, uid)
    base = f"{ws_base_url}/automation-sessions"

    async with connect(
        f"{base}/{sid}/ws",
        subprotocols=[Subprotocol("bearer"), Subprotocol(token)],
        proxy=None,
        open_timeout=8,
        close_timeout=5,
    ) as ws:
        assert ws.subprotocol == "bearer"
        # Initial state and frame stream.
        state_msg = await _recv_json_where(ws, lambda m: m.get("type") == "state")
        assert state_msg["session"]["state"] == "waiting_for_captcha"
        frame_msg = await _recv_json_where(ws, lambda m: m.get("type") == "frame")
        png = base64.b64decode(frame_msg["data"])
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        assert frame_msg["width"] == 1000 and frame_msg["height"] == 700
        assert frame_msg["session_id"] == sid
        assert "api-test-sitekey-SECRET" not in json.dumps(frame_msg)

        # Ping / pong (text and binary frame).
        await ws.send(json.dumps({"type": "ping"}))
        pong = await _recv_json_where(ws, lambda m: m.get("type") == "pong")
        assert pong["session_id"] == sid
        await ws.send(b'{"type":"ping"}')
        await _recv_json_where(ws, lambda m: m.get("type") == "pong")

        # Invalid JSON, non-object JSON, unknown type, disallowed key, oversized payload.
        await ws.send("not-json{")
        err = await _recv_json_where(ws, lambda m: m.get("type") == "error")
        assert err["code"] == "invalid_json"

        await ws.send("[1,2,3]")
        err = await _recv_json_where(ws, lambda m: m.get("type") == "error")
        assert err["code"] == "validation_error"

        await ws.send(
            json.dumps({"type": "run_script", "script": "window.pwned = true"})
        )
        err = await _recv_json_where(ws, lambda m: m.get("type") == "error")
        assert err["code"] == "validation_error"

        await ws.send(json.dumps({"type": "press_key", "key": "F12"}))
        err = await _recv_json_where(ws, lambda m: m.get("type") == "error")
        assert err["code"] == "validation_error"

        await ws.send("x" * 9000)
        err = await _recv_json_where(ws, lambda m: m.get("type") == "error")
        assert err["code"] == "message_too_large"
        assert await page.evaluate("typeof window.pwned") == "undefined"

        # Click #full_name then type_text via WS commands.
        await ws.send(json.dumps({"type": "click", "x": 60, "y": 75}))
        ack = await _recv_json_where(
            ws, lambda m: m.get("type") == "ack" and m.get("command") == "click"
        )
        assert ack["command"] == "click"
        await asyncio.sleep(0.22)  # respect interaction min interval
        await ws.send(json.dumps({"type": "type_text", "text": "Grace"}))
        await _recv_json_where(
            ws, lambda m: m.get("type") == "ack" and m.get("command") == "type_text"
        )
        assert await page.input_value("#full_name") == "Grace"

        # press_key Backspace and scroll and out-of-bounds error over WS.
        await asyncio.sleep(0.22)
        await ws.send(json.dumps({"type": "press_key", "key": "Backspace"}))
        await _recv_json_where(
            ws, lambda m: m.get("type") == "ack" and m.get("command") == "press_key"
        )
        assert await page.input_value("#full_name") == "Grac"

        await asyncio.sleep(0.22)
        await ws.send(json.dumps({"type": "scroll", "delta_y": 200}))
        await _recv_json_where(
            ws, lambda m: m.get("type") == "ack" and m.get("command") == "scroll"
        )

        await asyncio.sleep(0.22)
        await ws.send(json.dumps({"type": "click", "x": 19999, "y": 10}))
        err = await _recv_json_where(ws, lambda m: m.get("type") == "error")
        assert err["code"] == "validation_error"

        # Click solve offline via WS coordinates, then verify over WS -> COMPLETED -> close 1000.
        await asyncio.sleep(0.25)
        box = await page.locator("#solve_btn").bounding_box()
        assert box is not None
        await ws.send(
            json.dumps(
                {
                    "type": "click",
                    "x": box["x"] + box["width"] / 2,
                    "y": box["y"] + box["height"] / 2,
                }
            )
        )
        await _recv_json_where(ws, lambda m: m.get("type") == "ack")

        await ws.send(json.dumps({"type": "verify"}))
        completed_msg = await _recv_json_where(
            ws,
            lambda m: m.get("type") == "state"
            and m.get("session", {}).get("state") == "completed",
            timeout=15,
        )
        assert completed_msg["session"]["failure_category"] is None

        with pytest.raises(ConnectionClosed) as exc_info:
            while True:
                await asyncio.wait_for(ws.recv(), timeout=8)
        assert exc_info.value.rcvd is not None
        assert exc_info.value.rcvd.code == 1000

    assert resume_calls == ["pre_submit"]
