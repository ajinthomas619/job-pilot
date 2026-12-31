from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Locator, Page, async_playwright
from sqlalchemy.ext.asyncio import AsyncSession

from app.apply.form_mapper import CAPTCHA_SELECTORS, is_demographic_or_consent
from app.core.config import get_settings
from app.core.constants import PreparedAnswerKey
from app.core.storage import FileStorage
from app.models.application import Application, ApplicationLog
from app.schemas.common import LogLevel, PipelineStatus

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


async def has_captcha(page: Page) -> bool:
    for selector in CAPTCHA_SELECTORS:
        if await page.locator(selector).count() > 0:
            return True
    return False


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
    except Exception:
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

    if page.url != target_url:
        return True, f"Navigated to {page.url}"

    return False, "No confirmation message or redirect detected after submit"


async def run_browser_form(
    db: AsyncSession,
    application: Application,
    target_url: str,
    event_prefix: str,
    submit_selector: str,
    fill_callback: Callable[[Page], Awaitable[tuple[list[str], list[str]]]],
    storage: FileStorage | None = None,
) -> FormExecutionResult:
    """Execute a Playwright form-filling flow with idempotency, dry-run, and error handling."""
    settings = get_settings()
    if application.status == PipelineStatus.SUBMITTED.value or application.submitted_at is not None:
        return FormExecutionResult(
            status=PipelineStatus.SUBMITTED,
            dry_run=settings.dry_run,
            filled_fields=[],
            missing_fields=[],
            message="Already submitted (idempotency guard)",
        )

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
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
                db.add(
                    ApplicationLog(
                        user_id=application.user_id,
                        application_id=application.id,
                        level=LogLevel.ERROR.value,
                        event=f"{event_prefix}_browser_error",
                        detail=str(exc)[:500],
                    )
                )
                await db.commit()
                return FormExecutionResult(
                    status=PipelineStatus.FAILED,
                    dry_run=settings.dry_run,
                    filled_fields=[],
                    missing_fields=[],
                    message=f"Browser error: {exc}",
                )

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

            await submit_button.first.click()
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=10000)
                await page.wait_for_timeout(1500)
            except PlaywrightError:
                pass

            proof_key = await _save_proof_screenshot(page, application, storage)
            verified_submitted, confirmation_summary = await _inspect_post_submit(
                page, target_url
            )

            proof_updates: dict[str, str] = {
                PreparedAnswerKey.SUBMISSION_FILLED_FIELDS.value: ", ".join(filled),
                PreparedAnswerKey.SUBMISSION_URL.value: page.url,
                PreparedAnswerKey.SUBMISSION_CONFIRMATION.value: confirmation_summary,
                PreparedAnswerKey.SUBMISSION_MODE.value: "live_browser",
            }
            if proof_key:
                proof_updates[PreparedAnswerKey.SUBMISSION_PROOF_KEY.value] = proof_key
            application.prepared_answers = {**application.prepared_answers, **proof_updates}

            if not verified_submitted:
                application.status = PipelineStatus.NEEDS_INPUT.value
                application.missing_fields = ["post_submit_verification_required"]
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
                    status=PipelineStatus.NEEDS_INPUT,
                    dry_run=False,
                    filled_fields=filled,
                    missing_fields=["post_submit_verification_required"],
                    message=confirmation_summary,
                )

            now = datetime.now(UTC)
            application.status = PipelineStatus.SUBMITTED.value
            application.submitted_at = now
            application.follow_up_at = now + timedelta(days=7)
            application.missing_fields = []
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
        finally:
            await browser.close()
