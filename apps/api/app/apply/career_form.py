import tempfile
from pathlib import Path

from playwright.async_api import Page
from sqlalchemy import select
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
from app.models.profile import Profile, ResumeVersion, ScreeningAnswer


async def _extract_label_for_element(page: Page, element_id: str | None, fallback: str) -> str:
    if element_id:
        label_locator = page.locator(f"label[for='{element_id}']")
        if await label_locator.count() > 0:
            text = (await label_locator.first.inner_text()).strip()
            if text:
                return text
    return fallback


async def execute_career_form(
    db: AsyncSession,
    application: Application,
    job: JobPosting,
    profile: Profile,
    screening_answers: list[ScreeningAnswer],
    storage: FileStorage,
) -> FormExecutionResult:
    """Fill Greenhouse, Workday, or generic label-mapped career forms safely."""
    facts = build_fact_map(profile, screening_answers)

    resume_stmt = select(ResumeVersion).where(ResumeVersion.user_id == application.user_id)
    if application.resume_version_id:
        resume_stmt = resume_stmt.where(ResumeVersion.id == application.resume_version_id)
    else:
        resume_stmt = resume_stmt.where(ResumeVersion.is_default.is_(True))
    resume = (await db.execute(resume_stmt)).scalar_one_or_none()

    async def _fill(page: Page) -> tuple[list[str], list[str]]:
        filled: list[str] = []
        missing: list[str] = []

        body_text = await page.inner_text("body")
        if detect_sign_in_wall(body_text, page.url):
            missing.append("account_sign_in_required")
        if await has_captcha(page):
            missing.append("captcha_required")
        missing.extend(await detect_consent_checkboxes(page))

        if missing:
            return filled, missing

        inputs = page.locator(
            "input[type='text'], input[type='email'], input[type='tel'], input[type='url'], textarea"
        )
        count = await inputs.count()
        for idx in range(count):
            element = inputs.nth(idx)
            if not await is_fillable(element):
                continue
            element_id = await element.get_attribute("id")
            fallback = (
                await element.get_attribute("aria-label")
                or await element.get_attribute("placeholder")
                or await element.get_attribute("name")
                or ""
            )
            label = await _extract_label_for_element(page, element_id, fallback)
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

        file_inputs = page.locator("input[type='file']")
        if await file_inputs.count() > 0:
            if resume is None:
                missing.append("resume_file_required")
            else:
                raw_bytes = await storage.get_bytes(resume.file_key)
                with tempfile.TemporaryDirectory() as tmpdir:
                    tmp_path = Path(tmpdir) / resume.file_name
                    tmp_path.write_bytes(raw_bytes)
                    await file_inputs.first.set_input_files(str(tmp_path))
                    filled.append("resume_upload")

        return filled, missing

    return await run_browser_form(
        db=db,
        application=application,
        target_url=job.apply_url or job.url,
        event_prefix="career_form",
        submit_selector="#submit_app, button[type='submit'], input[type='submit']",
        fill_callback=_fill,
        storage=storage,
    )
