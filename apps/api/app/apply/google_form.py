from playwright.async_api import Page
from sqlalchemy.ext.asyncio import AsyncSession

from app.apply.form_mapper import (
    build_fact_map,
    detect_sign_in_wall,
    is_demographic_or_consent,
    match_label_to_fact,
)
from app.apply.form_runner import (
    FormExecutionResult,
    detect_consent_checkboxes,
    has_captcha,
    is_fillable,
    run_browser_form,
)
from app.core.storage import FileStorage
from app.models.application import Application
from app.models.job import JobPosting
from app.models.profile import Profile, ScreeningAnswer


async def execute_google_form(
    db: AsyncSession,
    application: Application,
    job: JobPosting,
    profile: Profile,
    screening_answers: list[ScreeningAnswer],
    storage: FileStorage | None = None,
) -> FormExecutionResult:
    """Fill (and optionally submit when dry_run=False) a Google Form safely."""
    facts = build_fact_map(profile, screening_answers)

    async def _fill(page: Page) -> tuple[list[str], list[str]]:
        filled: list[str] = []
        missing: list[str] = []

        body_text = await page.inner_text("body")
        if detect_sign_in_wall(body_text, page.url):
            missing.append("google_sign_in_required")
        if await has_captcha(page):
            missing.append("captcha_required")
        if await page.locator("input[type='file']").count() > 0:
            missing.append("google_form_file_upload_requires_user")
        missing.extend(await detect_consent_checkboxes(page))

        if missing:
            return filled, missing

        inputs = page.locator("input[type='text'], input[type='email'], textarea")
        count = await inputs.count()
        for idx in range(count):
            element = inputs.nth(idx)
            if not await is_fillable(element):
                continue
            label = (
                await element.get_attribute("aria-label")
                or await element.get_attribute("name")
                or await element.get_attribute("placeholder")
                or ""
            )
            if not label:
                continue
            if is_demographic_or_consent(label):
                missing.append(f"user_consent_or_demographic:{label}")
                continue
            value = match_label_to_fact(label, facts)
            if value:
                await element.fill(value)
                filled.append(label)
            else:
                is_required = (await element.get_attribute("required")) is not None or (
                    await element.get_attribute("aria-required")
                ) == "true"
                if is_required:
                    missing.append(label)

        return filled, missing

    return await run_browser_form(
        db=db,
        application=application,
        target_url=job.apply_url or job.url,
        event_prefix="google_form",
        submit_selector="div[role='button']:has-text('Submit'), button[type='submit']",
        fill_callback=_fill,
        storage=storage,
    )
