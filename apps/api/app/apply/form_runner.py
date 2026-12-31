import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from playwright.async_api import (
    Browser,
    BrowserContext,
    Locator,
    Page,
    Playwright,
    async_playwright,
)
from playwright.async_api import Error as PlaywrightError
from sqlalchemy.ext.asyncio import AsyncSession

from app.apply.base import MailSender
from app.apply.captcha import (
    CaptchaDetectionResult,
    CaptchaError,
    CaptchaStillActiveError,
    detect_captcha,
    redact_urls,
    sanitize_url,
)
from app.apply.form_mapper import CAPTCHA_SELECTORS, is_demographic_or_consent
from app.core.config import get_settings
from app.core.constants import ApplicationEvent, PreparedAnswerKey
from app.core.storage import FileStorage
from app.models.application import Application, ApplicationLog
from app.schemas.common import LogLevel, PipelineStatus
from app.services.submit_guard import (
    POST_SUBMIT_VERIFICATION_MARKER,
    blocked_or_submitted_result,
    claim_submit_attempt,
    has_unresolved_submit_attempt,
    persist_needs_verification,
    persist_needs_verification_shielded,
    submit_blocked_detail,
)

if TYPE_CHECKING:
    from app.services.captcha_runtime import ResumeCallback

logger = logging.getLogger(__name__)

_SAFE_TEARDOWN_ERRORS = (Exception, asyncio.CancelledError)


async def _safe_close_resource(coro: Coroutine[Any, Any, Any], label: str) -> None:
    try:
        await asyncio.wait_for(coro, timeout=5.0)
    except _SAFE_TEARDOWN_ERRORS as exc:
        logger.debug("browser_teardown_resource_skipped resource=%s error=%s", label, type(exc).__name__)

_CONFIRMATION_PHRASES = (
    "thank you",
    "thanks for applying",
    "application received",
    "application submitted",
    "we have received",
    "your response has been recorded",
    "successfully submitted",
)

_VALIDATION_ERROR_PHRASES = (
    "this is a required question",
    "this field is required",
    "please enter a valid",
    "must be a valid",
)


@dataclass(frozen=True)
class FormExecutionResult:
    status: PipelineStatus
    dry_run: bool
    filled_fields: list[str]
    missing_fields: list[str]
    message: str
    captcha_session_id: str | None = None


async def _legacy_selector_captcha(page: Page) -> bool:
    for selector in CAPTCHA_SELECTORS:
        if await page.locator(selector).count() > 0:
            return True
    return False


async def has_captcha(page: Page) -> bool:
    """Active CAPTCHA detection with selector fallback (never relies on hidden widgets)."""
    try:
        detection = await detect_captcha(page)
        return detection.active_challenge
    except CaptchaError:
        return await _legacy_selector_captcha(page)


async def is_fillable(element: Locator) -> bool:
    return await element.is_visible() and await element.is_enabled()


async def detect_consent_checkboxes(page: Page) -> list[str]:
    """Detect visible consent/terms/demographic checkboxes that must be left to the user."""
    flagged: list[str] = []
    checkboxes = page.locator("input[type='checkbox']")
    count = await checkboxes.count()
    for idx in range(count):
        checkbox = checkboxes.nth(idx)
        if not await checkbox.is_visible():
            continue
        checkbox_id = await checkbox.get_attribute("id")
        label = (
            await checkbox.get_attribute("aria-label")
            or await checkbox.get_attribute("name")
            or ""
        )
        if checkbox_id:
            label_loc = page.locator(f"label[for='{checkbox_id}']")
            if await label_loc.count() > 0:
                label = (await label_loc.first.inner_text()).strip() or label
        if label and is_demographic_or_consent(label):
            flagged.append(f"user_consent_or_demographic:{label}")
    return flagged


async def _save_proof_screenshot(
    page: Page, application: Application, storage: FileStorage | None
) -> str | None:
    if storage is None:
        return None
    try:
        png_bytes = await page.screenshot(full_page=True)
        key = f"proofs/{application.user_id}/{application.id}/submitted.png"
        await storage.upload_bytes(key, png_bytes, "image/png")
        return key
    except Exception:  # noqa: BLE001 - intentional best-effort resilience boundary
        return None


async def _inspect_post_submit(page: Page, target_url: str) -> tuple[bool, str]:
    """Verify whether the post-submit page shows positive confirmation or needs review."""
    invalid_count = await page.locator("[aria-invalid='true']").count()
    body_text = ""
    try:
        body_text = (await page.inner_text("body")).strip()
    except PlaywrightError:
        body_text = ""
    lowered = body_text.lower()

    if invalid_count > 0 or any(phrase in lowered for phrase in _VALIDATION_ERROR_PHRASES):
        return False, "Form validation error detected after submit"

    if any(phrase in lowered for phrase in _CONFIRMATION_PHRASES):
        return True, "Confirmation message detected on page"

    if sanitize_url(page.url) != sanitize_url(target_url):
        return True, f"Navigated to {sanitize_url(page.url)}"

    return False, "No confirmation message or redirect detected after submit"


def _apply_submitted_state(
    application: Application,
    filled: list[str],
    proof_key: str | None,
    confirmation_summary: str,
    page_url: str,
) -> None:
    now = datetime.now(UTC)
    proof_updates: dict[str, str] = {
        PreparedAnswerKey.SUBMISSION_FILLED_FIELDS.value: ", ".join(filled),
        PreparedAnswerKey.SUBMISSION_URL.value: sanitize_url(page_url),
        PreparedAnswerKey.SUBMISSION_CONFIRMATION.value: confirmation_summary,
        PreparedAnswerKey.SUBMISSION_MODE.value: "live_browser",
    }
    if proof_key:
        proof_updates[PreparedAnswerKey.SUBMISSION_PROOF_KEY.value] = proof_key
    application.prepared_answers = {**application.prepared_answers, **proof_updates}
    application.status = PipelineStatus.SUBMITTED.value
    application.submitted_at = now
    application.follow_up_at = now + timedelta(days=7)
    application.missing_fields = []


async def _resume_after_captcha(
    page: Page,
    stage: str,
    s_db: AsyncSession,
    fresh_app: Application,
    *,
    target_url: str,
    event_prefix: str,
    submit_selector: str,
    fill_callback: Callable[[Page], Awaitable[tuple[list[str], list[str]]]],
    storage: FileStorage | None,
) -> FormExecutionResult:
    """Continue workflow from checkpoint on the same browser/page after CAPTCHA solved.

    Never submits twice: post_submit never clicks submit again, and already-submitted
    applications short-circuit before any browser interaction.
    """
    settings = get_settings()
    if (
        fresh_app.status == PipelineStatus.SUBMITTED.value
        or fresh_app.submitted_at is not None
    ):
        return FormExecutionResult(
            status=PipelineStatus.SUBMITTED,
            dry_run=settings.dry_run,
            filled_fields=[],
            missing_fields=[],
            message="Already submitted (idempotency guard)",
        )

    # Never click submit again on a pre-submit resume if a prior attempt is unresolved.
    if stage != "post_submit" and has_unresolved_submit_attempt(fresh_app):
        await persist_needs_verification(
            s_db, fresh_app.id, "submit_attempt_already_claimed"
        )
        return FormExecutionResult(
            status=PipelineStatus.NEEDS_VERIFICATION,
            dry_run=settings.dry_run,
            filled_fields=[],
            missing_fields=[POST_SUBMIT_VERIFICATION_MARKER],
            message=submit_blocked_detail(fresh_app),
        )

    # Re-check CAPTCHA state right before resuming workflow steps.
    det = await detect_captcha(page)
    if det.active_challenge:
        raise CaptchaStillActiveError("CAPTCHA challenge still active at resume checkpoint")

    if stage == "post_submit":
        verified, summary = await _inspect_post_submit(page, target_url)
        proof_key = await _save_proof_screenshot(page, fresh_app, storage)
        safe_summary = redact_urls(summary, max_length=200)
        if verified:
            _apply_submitted_state(fresh_app, [], proof_key, safe_summary, page.url)
            fresh_app.prepared_answers = {
                **fresh_app.prepared_answers,
                PreparedAnswerKey.SUBMISSION_CONFIRMATION.value: safe_summary,
            }
            s_db.add(
                ApplicationLog(
                    user_id=fresh_app.user_id,
                    application_id=fresh_app.id,
                    level=LogLevel.INFO.value,
                    event=f"{event_prefix}_submitted",
                    detail=f"Post-CAPTCHA confirmation verified: {safe_summary}",
                )
            )
            await s_db.commit()
            return FormExecutionResult(
                status=PipelineStatus.SUBMITTED,
                dry_run=False,
                filled_fields=[],
                missing_fields=[],
                message=f"Submitted {event_prefix}: {safe_summary}",
            )

        now = datetime.now(UTC)
        fresh_app.submit_attempted = True
        fresh_app.submit_attempted_at = fresh_app.submit_attempted_at or now
        fresh_app.status = PipelineStatus.NEEDS_VERIFICATION.value
        fresh_app.missing_fields = [POST_SUBMIT_VERIFICATION_MARKER]
        proof_updates: dict[str, str] = {
            PreparedAnswerKey.SUBMIT_ATTEMPT_OUTCOME.value: "post_submit_unverified_after_captcha",
        }
        if proof_key:
            proof_updates[PreparedAnswerKey.SUBMISSION_PROOF_KEY.value] = proof_key
        fresh_app.prepared_answers = {**fresh_app.prepared_answers, **proof_updates}
        s_db.add(
            ApplicationLog(
                user_id=fresh_app.user_id,
                application_id=fresh_app.id,
                level=LogLevel.WARNING.value,
                event=f"{event_prefix}_unverified",
                detail=safe_summary,
            )
        )
        await s_db.commit()
        return FormExecutionResult(
            status=PipelineStatus.NEEDS_VERIFICATION,
            dry_run=False,
            filled_fields=[],
            missing_fields=[POST_SUBMIT_VERIFICATION_MARKER],
            message=safe_summary,
        )

    # pre_fill / pre_submit: re-run field mapping on the same page, then submit at most once.
    filled, missing = await fill_callback(page)
    det_after_fill = await detect_captcha(page)
    if det_after_fill.active_challenge or "captcha_required" in missing:
        raise CaptchaStillActiveError("CAPTCHA reappeared during form fill after handoff")

    non_captcha_missing = sorted({m for m in missing if m != "captcha_required"})
    if non_captcha_missing:
        fresh_app.status = PipelineStatus.NEEDS_INPUT.value
        fresh_app.missing_fields = non_captcha_missing
        s_db.add(
            ApplicationLog(
                user_id=fresh_app.user_id,
                application_id=fresh_app.id,
                level=LogLevel.WARNING.value,
                event=f"{event_prefix}_needs_input",
                detail=", ".join(non_captcha_missing),
            )
        )
        await s_db.commit()
        return FormExecutionResult(
            status=PipelineStatus.NEEDS_INPUT,
            dry_run=settings.dry_run,
            filled_fields=filled,
            missing_fields=non_captcha_missing,
            message="Stopped for user input: " + ", ".join(non_captcha_missing),
        )

    if not filled:
        proof_key = await _save_proof_screenshot(page, fresh_app, storage)
        updates: dict[str, str] = {}
        if proof_key:
            updates[PreparedAnswerKey.SUBMISSION_PROOF_KEY.value] = proof_key
        fresh_app.prepared_answers = {**fresh_app.prepared_answers, **updates}
        fresh_app.status = PipelineStatus.NEEDS_INPUT.value
        fresh_app.missing_fields = ["no_fillable_form_fields_found"]
        await s_db.commit()
        return FormExecutionResult(
            status=PipelineStatus.NEEDS_INPUT,
            dry_run=settings.dry_run,
            filled_fields=[],
            missing_fields=["no_fillable_form_fields_found"],
            message="Stopped: no fillable application form fields found on page",
        )

    if settings.dry_run:
        fresh_app.prepared_answers = {
            **fresh_app.prepared_answers,
            PreparedAnswerKey.SUBMISSION_FILLED_FIELDS.value: ", ".join(filled),
            PreparedAnswerKey.SUBMISSION_MODE.value: "dry_run",
        }
        fresh_app.status = PipelineStatus.DRAFTED.value
        fresh_app.missing_fields = []
        s_db.add(
            ApplicationLog(
                user_id=fresh_app.user_id,
                application_id=fresh_app.id,
                level=LogLevel.INFO.value,
                event=f"{event_prefix}_dry_run",
                detail=f"Dry-run filled {len(filled)} fields after CAPTCHA verification",
            )
        )
        await s_db.commit()
        return FormExecutionResult(
            status=PipelineStatus.DRAFTED,
            dry_run=True,
            filled_fields=filled,
            missing_fields=[],
            message=f"Dry-run filled {len(filled)} {event_prefix} fields",
        )

    submit_button = page.locator(submit_selector)
    if await submit_button.count() == 0:
        fresh_app.status = PipelineStatus.NEEDS_INPUT.value
        fresh_app.missing_fields = ["submit_button_not_found"]
        await s_db.commit()
        return FormExecutionResult(
            status=PipelineStatus.NEEDS_INPUT,
            dry_run=False,
            filled_fields=filled,
            missing_fields=["submit_button_not_found"],
            message="Stopped: submit button not found on page",
        )

    # Final guard before the single submit click.
    det_pre_submit = await detect_captcha(page)
    if det_pre_submit.active_challenge:
        raise CaptchaStillActiveError("CAPTCHA reappeared right before submit")

    # Atomically persist submit_attempted=True (committed) before any click happens.
    if not await claim_submit_attempt(s_db, fresh_app, event_prefix):
        return blocked_or_submitted_result(
            fresh_app, dry_run=settings.dry_run, event_prefix=event_prefix
        )

    app_id_for_guard = fresh_app.id
    post_click_failure_reason = "resume_post_click_error"
    try:
        await submit_button.first.click()
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=10000)
            await page.wait_for_timeout(1500)
        except PlaywrightError:
            pass

        det_post = await detect_captcha(page)
        if det_post.active_challenge:
            # Challenge popped up as a result of clicking submit: never click submit again.
            post_click_failure_reason = "captcha_reappeared_after_submit"
            raise CaptchaStillActiveError("CAPTCHA reappeared after resume submit click")

        proof_key = await _save_proof_screenshot(page, fresh_app, storage)
        verified_submitted, confirmation_summary = await _inspect_post_submit(page, target_url)
        safe_summary = redact_urls(confirmation_summary, max_length=200)

        if not verified_submitted:
            fresh_app.prepared_answers = {
                **fresh_app.prepared_answers,
                PreparedAnswerKey.SUBMISSION_FILLED_FIELDS.value: ", ".join(filled),
                PreparedAnswerKey.SUBMISSION_MODE.value: "live_browser",
                PreparedAnswerKey.SUBMISSION_CONFIRMATION.value: safe_summary,
                PreparedAnswerKey.SUBMIT_ATTEMPT_OUTCOME.value: "post_submit_unverified",
            }
            if proof_key:
                fresh_app.prepared_answers = {
                    **fresh_app.prepared_answers,
                    PreparedAnswerKey.SUBMISSION_PROOF_KEY.value: proof_key,
                }
            fresh_app.status = PipelineStatus.NEEDS_VERIFICATION.value
            fresh_app.missing_fields = [POST_SUBMIT_VERIFICATION_MARKER]
            s_db.add(
                ApplicationLog(
                    user_id=fresh_app.user_id,
                    application_id=fresh_app.id,
                    level=LogLevel.WARNING.value,
                    event=f"{event_prefix}_unverified",
                    detail=safe_summary,
                )
            )
            await s_db.commit()
            return FormExecutionResult(
                status=PipelineStatus.NEEDS_VERIFICATION,
                dry_run=False,
                filled_fields=filled,
                missing_fields=[POST_SUBMIT_VERIFICATION_MARKER],
                message=safe_summary,
            )

        _apply_submitted_state(fresh_app, filled, proof_key, safe_summary, page.url)
        s_db.add(
            ApplicationLog(
                user_id=fresh_app.user_id,
                application_id=fresh_app.id,
                level=LogLevel.INFO.value,
                event=f"{event_prefix}_submitted",
                detail=f"Submitted {event_prefix} ({len(filled)} fields) after CAPTCHA — {safe_summary}",
            )
        )
        await s_db.commit()
        return FormExecutionResult(
            status=PipelineStatus.SUBMITTED,
            dry_run=False,
            filled_fields=filled,
            missing_fields=[],
            message=f"Submitted {event_prefix}: {safe_summary}",
        )
    except (Exception, asyncio.CancelledError):
        await persist_needs_verification_shielded(
            s_db, app_id_for_guard, post_click_failure_reason
        )
        raise


async def run_browser_form(
    db: AsyncSession,
    application: Application,
    target_url: str,
    event_prefix: str,
    submit_selector: str,
    fill_callback: Callable[[Page], Awaitable[tuple[list[str], list[str]]]],
    storage: FileStorage | None = None,
    mail_sender: MailSender | None = None,
) -> FormExecutionResult:
    """Execute a Playwright form-filling flow with CAPTCHA handoff, idempotency, and dry-run."""
    from app.services.captcha import get_captcha_orchestrator

    settings = get_settings()
    if application.status == PipelineStatus.SUBMITTED.value or application.submitted_at is not None:
        return FormExecutionResult(
            status=PipelineStatus.SUBMITTED,
            dry_run=settings.dry_run,
            filled_fields=[],
            missing_fields=[],
            message="Already submitted (idempotency guard)",
        )

    # Short-circuit before launching a browser if an active handoff already owns this application.
    if settings.captcha_handoff_enabled:
        from sqlalchemy import select

        from app.models.automation import AutomationSession
        from app.schemas.automation import ACTIVE_SESSION_STATES

        active_row = (
            (
                await db.execute(
                    select(AutomationSession)
                    .where(
                        AutomationSession.application_id == application.id,
                        AutomationSession.user_id == application.user_id,
                        AutomationSession.state.in_([s.value for s in ACTIVE_SESSION_STATES]),
                    )
                    .limit(1)
                )
            )
            .scalars()
            .first()
        )
        if active_row is not None:
            merged_missing = sorted(
                {*list(application.missing_fields or []), "captcha_required"}
            )
            application.status = PipelineStatus.NEEDS_INPUT.value
            application.missing_fields = merged_missing
            await db.commit()
            return FormExecutionResult(
                status=PipelineStatus.NEEDS_INPUT,
                dry_run=settings.dry_run,
                filled_fields=[],
                missing_fields=merged_missing,
                message="CAPTCHA verification already in progress for this application",
                captcha_session_id=active_row.id,
            )

    if has_unresolved_submit_attempt(application):
        await persist_needs_verification(db, application.id, None)
        await db.refresh(application)
        return FormExecutionResult(
            status=PipelineStatus.NEEDS_VERIFICATION,
            dry_run=settings.dry_run,
            filled_fields=[],
            missing_fields=[POST_SUBMIT_VERIFICATION_MARKER],
            message=submit_blocked_detail(application),
        )

    playwright: Playwright | None = None
    browser: Browser | None = None
    context: BrowserContext | None = None
    browser_transferred = False
    submit_click_claimed = False
    app_id_for_guard = application.id
    post_click_failure_reason = "post_click_error"

    async def _try_captcha_handoff(
        page: Page,
        detection: CaptchaDetectionResult,
        filled: list[str],
        stage: str,
    ) -> FormExecutionResult | None:
        nonlocal browser_transferred
        assert browser is not None and context is not None and playwright is not None
        await db.commit()
        resume_cb = _make_resume_callback(
            target_url=target_url,
            event_prefix=event_prefix,
            submit_selector=submit_selector,
            fill_callback=fill_callback,
            storage=storage,
        )
        session_id, transferred = await get_captcha_orchestrator().start_handoff(
            bind=db.bind,
            application=application,
            detection=detection,
            target_url=target_url,
            event_prefix=event_prefix,
            submit_selector=submit_selector,
            stage=stage,
            filled_fields=filled,
            dry_run=settings.dry_run,
            browser=browser,
            context=context,
            page=page,
            playwright=playwright,
            storage=storage,
            resume_callback=resume_cb,
            post_submit_inspector=_inspect_post_submit,
            mail_sender=mail_sender,
        )
        if session_id is None:
            return None
        if transferred:
            browser_transferred = True
        merged_missing = sorted({*list(application.missing_fields or []), "captcha_required"})
        application.status = PipelineStatus.NEEDS_INPUT.value
        application.missing_fields = merged_missing
        await db.commit()
        message = (
            "CAPTCHA verification required — complete it in the verification console"
            if transferred
            else "CAPTCHA verification already in progress for this application"
        )
        return FormExecutionResult(
            status=PipelineStatus.NEEDS_INPUT,
            dry_run=settings.dry_run,
            filled_fields=filled,
            missing_fields=merged_missing,
            message=message,
            captcha_session_id=session_id,
        )

    try:
        playwright = await async_playwright().start()
        browser = await playwright.chromium.launch(headless=True)
        context = await browser.new_context()
        page = await context.new_page()
        try:
            await page.goto(target_url, wait_until="domcontentloaded", timeout=25000)
            try:
                await page.wait_for_load_state("networkidle", timeout=8000)
            except PlaywrightError:
                pass
            await page.wait_for_timeout(1000)
            filled, missing = await fill_callback(page)
        except PlaywrightError as exc:
            application.status = PipelineStatus.FAILED.value
            safe_error = redact_urls(str(exc), max_length=450)
            db.add(
                ApplicationLog(
                    user_id=application.user_id,
                    application_id=application.id,
                    level=LogLevel.ERROR.value,
                    event=f"{event_prefix}_browser_error",
                    detail=safe_error,
                )
            )
            await db.commit()
            return FormExecutionResult(
                status=PipelineStatus.FAILED,
                dry_run=settings.dry_run,
                filled_fields=[],
                missing_fields=[],
                message=f"Browser error: {safe_error}",
            )

        # Pre-fill checkpoint: CAPTCHA present on page load or blocking initial fill.
        initial_det = None
        try:
            initial_det = await detect_captcha(page)
        except CaptchaError:
            initial_det = None

        captcha_at_fill = (
            (initial_det is not None and initial_det.active_challenge)
            or "captcha_required" in missing
        )
        if (
            captcha_at_fill
            and settings.captcha_handoff_enabled
            and initial_det is not None
            and initial_det.active_challenge
        ):
            handoff_res = await _try_captcha_handoff(
                page, initial_det, filled, "pre_fill" if not filled else "pre_submit"
            )
            if handoff_res is not None:
                return handoff_res
        if captcha_at_fill and "captcha_required" not in missing:
            missing = [*missing, "captcha_required"]

        if missing:
            application.status = PipelineStatus.NEEDS_INPUT.value
            application.missing_fields = sorted(set(missing))
            db.add(
                ApplicationLog(
                    user_id=application.user_id,
                    application_id=application.id,
                    level=LogLevel.WARNING.value,
                    event=f"{event_prefix}_needs_input",
                    detail=", ".join(application.missing_fields),
                )
            )
            await db.commit()
            return FormExecutionResult(
                status=PipelineStatus.NEEDS_INPUT,
                dry_run=settings.dry_run,
                filled_fields=filled,
                missing_fields=application.missing_fields,
                message="Stopped for user input: " + ", ".join(application.missing_fields),
            )

        if not filled:
            proof_key = await _save_proof_screenshot(page, application, storage)
            empty_updates: dict[str, str] = {}
            if proof_key:
                empty_updates[PreparedAnswerKey.SUBMISSION_PROOF_KEY.value] = proof_key
            application.prepared_answers = {**application.prepared_answers, **empty_updates}
            application.status = PipelineStatus.NEEDS_INPUT.value
            application.missing_fields = ["no_fillable_form_fields_found"]
            db.add(
                ApplicationLog(
                    user_id=application.user_id,
                    application_id=application.id,
                    level=LogLevel.WARNING.value,
                    event=f"{event_prefix}_needs_input",
                    detail="No fillable application form fields found on page",
                )
            )
            await db.commit()
            return FormExecutionResult(
                status=PipelineStatus.NEEDS_INPUT,
                dry_run=settings.dry_run,
                filled_fields=[],
                missing_fields=["no_fillable_form_fields_found"],
                message="Stopped: no fillable application form fields found on page",
            )

        if settings.dry_run:
            application.prepared_answers = {
                **application.prepared_answers,
                PreparedAnswerKey.SUBMISSION_FILLED_FIELDS.value: ", ".join(filled),
                PreparedAnswerKey.SUBMISSION_MODE.value: "dry_run",
            }
            application.status = PipelineStatus.DRAFTED.value
            application.missing_fields = []
            db.add(
                ApplicationLog(
                    user_id=application.user_id,
                    application_id=application.id,
                    level=LogLevel.INFO.value,
                    event=f"{event_prefix}_dry_run",
                    detail=f"Dry-run filled {len(filled)} fields",
                )
            )
            await db.commit()
            return FormExecutionResult(
                status=PipelineStatus.DRAFTED,
                dry_run=True,
                filled_fields=filled,
                missing_fields=[],
                message=f"Dry-run filled {len(filled)} {event_prefix} fields",
            )

        submit_button = page.locator(submit_selector)
        if await submit_button.count() == 0:
            proof_key = await _save_proof_screenshot(page, application, storage)
            updates: dict[str, str] = {
                PreparedAnswerKey.SUBMISSION_FILLED_FIELDS.value: ", ".join(filled),
            }
            if proof_key:
                updates[PreparedAnswerKey.SUBMISSION_PROOF_KEY.value] = proof_key
            application.prepared_answers = {**application.prepared_answers, **updates}
            application.status = PipelineStatus.NEEDS_INPUT.value
            application.missing_fields = ["submit_button_not_found"]
            db.add(
                ApplicationLog(
                    user_id=application.user_id,
                    application_id=application.id,
                    level=LogLevel.WARNING.value,
                    event=f"{event_prefix}_needs_input",
                    detail="Submit button not found on page",
                )
            )
            await db.commit()
            return FormExecutionResult(
                status=PipelineStatus.NEEDS_INPUT,
                dry_run=False,
                filled_fields=filled,
                missing_fields=["submit_button_not_found"],
                message="Stopped: submit button not found on page",
            )

        # Pre-submit checkpoint: challenge injected after initial fill before clicking submit.
        if settings.captcha_handoff_enabled:
            try:
                pre_det = await detect_captcha(page)
            except CaptchaError:
                pre_det = None
            if pre_det is not None and pre_det.active_challenge:
                handoff_res = await _try_captcha_handoff(page, pre_det, filled, "pre_submit")
                if handoff_res is not None:
                    return handoff_res
                return await _record_captcha_blocked_without_session(
                    db, application, event_prefix, filled, settings.dry_run, stage="pre_submit"
                )

        if not await claim_submit_attempt(db, application, event_prefix):
            return blocked_or_submitted_result(
                application, dry_run=settings.dry_run, event_prefix=event_prefix
            )
        submit_click_claimed = True

        await submit_button.first.click()
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=10000)
            await page.wait_for_timeout(1500)
        except PlaywrightError:
            pass

        # Post-submit checkpoint: challenge returned as a gate on submission confirmation.
        if settings.captcha_handoff_enabled:
            try:
                post_det = await detect_captcha(page)
            except CaptchaError:
                post_det = None
            if post_det is not None and post_det.active_challenge:
                handoff_res = await _try_captcha_handoff(page, post_det, filled, "post_submit")
                if handoff_res is not None:
                    return handoff_res
                return await _record_captcha_blocked_without_session(
                    db, application, event_prefix, filled, settings.dry_run, stage="post_submit"
                )

        proof_key = await _save_proof_screenshot(page, application, storage)
        verified_submitted, confirmation_summary = await _inspect_post_submit(
            page, target_url
        )

        if not verified_submitted:
            proof_updates: dict[str, str] = {
                PreparedAnswerKey.SUBMISSION_FILLED_FIELDS.value: ", ".join(filled),
                PreparedAnswerKey.SUBMISSION_URL.value: sanitize_url(page.url),
                PreparedAnswerKey.SUBMISSION_CONFIRMATION.value: confirmation_summary,
                PreparedAnswerKey.SUBMISSION_MODE.value: "live_browser",
                PreparedAnswerKey.SUBMIT_ATTEMPT_OUTCOME.value: "post_submit_unverified",
            }
            if proof_key:
                proof_updates[PreparedAnswerKey.SUBMISSION_PROOF_KEY.value] = proof_key
            application.prepared_answers = {**application.prepared_answers, **proof_updates}
            application.status = PipelineStatus.NEEDS_VERIFICATION.value
            application.missing_fields = [POST_SUBMIT_VERIFICATION_MARKER]
            db.add(
                ApplicationLog(
                    user_id=application.user_id,
                    application_id=application.id,
                    level=LogLevel.WARNING.value,
                    event=f"{event_prefix}_unverified",
                    detail=confirmation_summary,
                )
            )
            await db.commit()
            return FormExecutionResult(
                status=PipelineStatus.NEEDS_VERIFICATION,
                dry_run=False,
                filled_fields=filled,
                missing_fields=[POST_SUBMIT_VERIFICATION_MARKER],
                message=confirmation_summary,
            )

        _apply_submitted_state(
            application, filled, proof_key, confirmation_summary, page.url
        )
        db.add(
            ApplicationLog(
                user_id=application.user_id,
                application_id=application.id,
                level=LogLevel.INFO.value,
                event=f"{event_prefix}_submitted",
                detail=f"Submitted {event_prefix} ({len(filled)} fields) — {confirmation_summary}",
            )
        )
        await db.commit()
        return FormExecutionResult(
            status=PipelineStatus.SUBMITTED,
            dry_run=False,
            filled_fields=filled,
            missing_fields=[],
            message=f"Submitted {event_prefix}: {confirmation_summary}",
        )
    except (Exception, asyncio.CancelledError) as exc:
        if submit_click_claimed and not browser_transferred:
            await persist_needs_verification_shielded(
                db,
                app_id_for_guard,
                f"{post_click_failure_reason}:{type(exc).__name__}"[:100],
            )
        raise
    finally:
        if not browser_transferred:
            if context is not None:
                await _safe_close_resource(context.close(), "context")
            if browser is not None:
                await _safe_close_resource(browser.close(), "browser")
            if playwright is not None:
                await _safe_close_resource(playwright.stop(), "playwright")


async def _record_captcha_blocked_without_session(
    db: AsyncSession,
    application: Application,
    event_prefix: str,
    filled: list[str],
    dry_run: bool,
    *,
    stage: str = "pre_submit",
) -> FormExecutionResult:
    """When handoff is at capacity, pause safely without submitting over a live challenge.

    Pre-submit: no submit click happened, so app remains rerunnable needs_input.
    Post-submit: submit was already clicked, so block reruns pending verification.
    """
    if stage == "post_submit":
        now = datetime.now(UTC)
        application.submit_attempted = True
        application.submit_attempted_at = application.submit_attempted_at or now
        application.status = PipelineStatus.NEEDS_VERIFICATION.value
        application.missing_fields = [POST_SUBMIT_VERIFICATION_MARKER]
        application.prepared_answers = {
            **application.prepared_answers,
            PreparedAnswerKey.SUBMIT_ATTEMPT_OUTCOME.value: "post_submit_capacity_unavailable",
        }
        db.add(
            ApplicationLog(
                user_id=application.user_id,
                application_id=application.id,
                level=LogLevel.WARNING.value,
                event=ApplicationEvent.SUBMIT_VERIFICATION_REQUIRED.value,
                detail="Submit clicked, CAPTCHA blocks confirmation, handoff capacity unavailable",
            )
        )
        await db.commit()
        return FormExecutionResult(
            status=PipelineStatus.NEEDS_VERIFICATION,
            dry_run=dry_run,
            filled_fields=filled,
            missing_fields=[POST_SUBMIT_VERIFICATION_MARKER],
            message=(
                "Submit clicked but CAPTCHA blocked confirmation and handoff capacity is "
                "unavailable — check whether your application was received before retrying"
            ),
            captcha_session_id=None,
        )

    missing = sorted({*list(application.missing_fields or []), "captcha_required"})
    application.status = PipelineStatus.NEEDS_INPUT.value
    application.missing_fields = missing
    db.add(
        ApplicationLog(
            user_id=application.user_id,
            application_id=application.id,
            level=LogLevel.WARNING.value,
            event=f"{event_prefix}_needs_input",
            detail="captcha_required (live handoff capacity unavailable)",
        )
    )
    await db.commit()
    return FormExecutionResult(
        status=PipelineStatus.NEEDS_INPUT,
        dry_run=dry_run,
        filled_fields=filled,
        missing_fields=missing,
        message="Stopped for CAPTCHA verification: live handoff session capacity unavailable",
        captcha_session_id=None,
    )


def _make_resume_callback(
    *,
    target_url: str,
    event_prefix: str,
    submit_selector: str,
    fill_callback: Callable[[Page], Awaitable[tuple[list[str], list[str]]]],
    storage: FileStorage | None,
) -> "ResumeCallback":
    async def _cb(
        page: Page,
        stage: str,
        s_db: AsyncSession,
        fresh_app: Application,
    ) -> FormExecutionResult:
        return await _resume_after_captcha(
            page,
            stage,
            s_db,
            fresh_app,
            target_url=target_url,
            event_prefix=event_prefix,
            submit_selector=submit_selector,
            fill_callback=fill_callback,
            storage=storage,
        )

    return _cb
