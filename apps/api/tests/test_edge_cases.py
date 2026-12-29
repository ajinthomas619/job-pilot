from pathlib import Path

import pytest
from httpx import AsyncClient

from app.apply.career_form import execute_career_form
from app.core.db import Base, create_engine_and_sessionmaker
from app.models.application import Application
from app.models.job import JobPosting
from app.models.profile import Profile
from app.schemas.common import ApplyMethod, JobSourceType, PipelineStatus
from tests.conftest import FakeStorage


@pytest.mark.asyncio
async def test_profile_salary_range_and_empty_paste_validation(client: AsyncClient) -> None:
    bad_profile = await client.put(
        "/api/v1/profile",
        json={
            "full_name": "Alex",
            "email": "alex@example.com",
            "expected_salary_min": 200000,
            "expected_salary_max": 100000,
        },
    )
    assert bad_profile.status_code == 422

    bad_paste = await client.post(
        "/api/v1/jobs/paste",
        json={"raw_text": "   ", "url": ""},
    )
    assert bad_paste.status_code == 422


@pytest.mark.asyncio
async def test_playwright_hidden_inputs_consent_checkbox_and_bad_url(tmp_path: Path) -> None:
    consent_form = tmp_path / "consent_form.html"
    consent_form.write_text(
        """
        <html><body>
          <form>
            <input type="text" aria-label="Full Name" style="display:none" />
            <input id="agree" type="checkbox" />
            <label for="agree">I agree to the privacy policy</label>
          </form>
        </body></html>
        """,
        encoding="utf-8",
    )

    engine, session_factory = create_engine_and_sessionmaker("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    storage = FakeStorage()
    async with session_factory() as db:
        profile = Profile(user_id="u1", full_name="Alex Rivera", email="alex@example.com")
        job_consent = JobPosting(
            user_id="u1",
            source=JobSourceType.PASTE.value,
            external_id="edge-1",
            title="Consent Role",
            company="Co",
            url=consent_form.as_uri(),
            apply_url=consent_form.as_uri(),
            apply_method=ApplyMethod.CAREER_FORM.value,
        )
        job_bad_url = JobPosting(
            user_id="u1",
            source=JobSourceType.PASTE.value,
            external_id="edge-2",
            title="Unreachable Role",
            company="Co",
            url="http://127.0.0.1:59999/nonexistent",
            apply_url="http://127.0.0.1:59999/nonexistent",
            apply_method=ApplyMethod.CAREER_FORM.value,
        )
        db.add_all([profile, job_consent, job_bad_url])
        await db.flush()
        app_consent = Application(
            user_id="u1", job_id=job_consent.id, apply_method=ApplyMethod.CAREER_FORM.value
        )
        app_bad = Application(
            user_id="u1", job_id=job_bad_url.id, apply_method=ApplyMethod.CAREER_FORM.value
        )
        db.add_all([app_consent, app_bad])
        await db.commit()

        res_consent = await execute_career_form(db, app_consent, job_consent, profile, [], storage)
        assert res_consent.status == PipelineStatus.NEEDS_INPUT
        assert any("privacy policy" in item.lower() for item in res_consent.missing_fields)

        res_bad = await execute_career_form(db, app_bad, job_bad_url, profile, [], storage)
        assert res_bad.status == PipelineStatus.FAILED
        assert "Browser error" in res_bad.message

    await engine.dispose()
