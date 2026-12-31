from pathlib import Path

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_google_form_dry_run_and_file_upload_stop(
    client: AsyncClient, tmp_path: Path
) -> None:
    await client.put(
        "/api/v1/profile",
        json={
            "full_name": "Alex Rivera",
            "email": "alex@example.com",
            "phone": "+1-555-0100",
            "location": "Remote",
            "summary": "Backend engineer",
        },
    )

    gform_ok = tmp_path / "gform_ok.html"
    gform_ok.write_text(
        """
        <html><body>
          <form>
            <input type="text" aria-label="Full Name" required />
            <input type="email" aria-label="Email" required />
            <button type="submit">Submit</button>
          </form>
        </body></html>
        """,
        encoding="utf-8",
    )

    paste_res = await client.post(
        "/api/v1/jobs/paste",
        json={
            "title": "Google Form Role",
            "company": "FormCo",
            "url": f"https://docs.google.com/forms/d/e/test/viewform",
            "raw_text": f"Apply here: {gform_ok.as_uri()}",
        },
    )
    assert paste_res.status_code == 200

    # Directly test execute_google_form via paste with file:// URL on a form that has file upload
    gform_file = tmp_path / "gform_file.html"
    gform_file.write_text(
        """
        <html><body>
          <form>
            <input type="text" aria-label="Full Name" />
            <input type="file" />
          </form>
        </body></html>
        """,
        encoding="utf-8",
    )

    from app.apply.google_form import execute_google_form
    from app.models.application import Application
    from app.models.job import JobPosting
    from app.models.profile import Profile
    from app.schemas.common import ApplyMethod, JobSourceType, PipelineStatus
    from app.core.db import Base, create_engine_and_sessionmaker

    engine, session_factory = create_engine_and_sessionmaker("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with session_factory() as db:
        prof = Profile(user_id="u1", full_name="Alex Rivera", email="alex@example.com")
        job_ok = JobPosting(
            user_id="u1",
            source=JobSourceType.PASTE.value,
            external_id="g1",
            title="Role 1",
            company="Co",
            url=gform_ok.as_uri(),
            apply_url=gform_ok.as_uri(),
            apply_method=ApplyMethod.GOOGLE_FORM.value,
        )
        job_file = JobPosting(
            user_id="u1",
            source=JobSourceType.PASTE.value,
            external_id="g2",
            title="Role 2",
            company="Co",
            url=gform_file.as_uri(),
            apply_url=gform_file.as_uri(),
            apply_method=ApplyMethod.GOOGLE_FORM.value,
        )
        db.add_all([prof, job_ok, job_file])
        await db.flush()
        app_ok = Application(user_id="u1", job_id=job_ok.id, apply_method=ApplyMethod.GOOGLE_FORM.value)
        app_file = Application(user_id="u1", job_id=job_file.id, apply_method=ApplyMethod.GOOGLE_FORM.value)
        db.add_all([app_ok, app_file])
        await db.commit()

        res_ok = await execute_google_form(db, app_ok, job_ok, prof, [])
        assert res_ok.status == PipelineStatus.DRAFTED
        assert res_ok.dry_run is True
        assert "Full Name" in res_ok.filled_fields
        assert "Email" in res_ok.filled_fields

        res_file = await execute_google_form(db, app_file, job_file, prof, [])
        assert res_file.status == PipelineStatus.NEEDS_INPUT
        assert "google_form_file_upload_requires_user" in res_file.missing_fields

    await engine.dispose()


@pytest.mark.asyncio
async def test_career_form_greenhouse_upload_and_captcha_stop(tmp_path: Path) -> None:
    from app.apply.career_form import execute_career_form
    from app.core.db import Base, create_engine_and_sessionmaker
    from app.models.application import Application
    from app.models.job import JobPosting
    from app.models.profile import Profile, ResumeVersion
    from app.schemas.common import ApplyMethod, JobSourceType, PipelineStatus
    from tests.conftest import FakeStorage

    gh_ok = tmp_path / "greenhouse_ok.html"
    gh_ok.write_text(
        """
        <html><body>
          <form id="application_form">
            <label for="first_name">First Name</label>
            <input id="first_name" type="text" required />
            <label for="email">Email</label>
            <input id="email" type="email" required />
            <input id="resume" type="file" />
            <button id="submit_app" type="submit">Submit Application</button>
          </form>
        </body></html>
        """,
        encoding="utf-8",
    )

    gh_captcha = tmp_path / "greenhouse_captcha.html"
    gh_captcha.write_text(
        """
        <html><body>
          <form>
            <div class="g-recaptcha" data-sitekey="abc"></div>
            <input type="text" aria-label="Full Name" />
          </form>
        </body></html>
        """,
        encoding="utf-8",
    )

    engine, session_factory = create_engine_and_sessionmaker("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    storage = FakeStorage()
    await storage.upload_bytes("resumes/alex.pdf", b"%PDF-1.4", "application/pdf")

    async with session_factory() as db:
        prof = Profile(user_id="u1", full_name="Alex Rivera", email="alex@example.com")
        db.add(prof)
        await db.flush()
        rv = ResumeVersion(
            user_id="u1",
            profile_id=prof.id,
            label="Main",
            file_key="resumes/alex.pdf",
            file_name="alex.pdf",
            is_default=True,
        )
        job_ok = JobPosting(
            user_id="u1",
            source=JobSourceType.GREENHOUSE.value,
            external_id="gh1",
            title="Backend Eng",
            company="Acme",
            url=gh_ok.as_uri(),
            apply_url=gh_ok.as_uri(),
            apply_method=ApplyMethod.CAREER_FORM.value,
        )
        job_cap = JobPosting(
            user_id="u1",
            source=JobSourceType.GREENHOUSE.value,
            external_id="gh2",
            title="Backend Eng 2",
            company="Acme",
            url=gh_captcha.as_uri(),
            apply_url=gh_captcha.as_uri(),
            apply_method=ApplyMethod.CAREER_FORM.value,
        )
        db.add_all([rv, job_ok, job_cap])
        await db.flush()
        app_ok = Application(user_id="u1", job_id=job_ok.id, apply_method=ApplyMethod.CAREER_FORM.value)
        app_cap = Application(user_id="u1", job_id=job_cap.id, apply_method=ApplyMethod.CAREER_FORM.value)
        db.add_all([app_ok, app_cap])
        await db.commit()

        res_ok = await execute_career_form(db, app_ok, job_ok, prof, [], storage)
        assert res_ok.status == PipelineStatus.DRAFTED
        assert res_ok.dry_run is True
        assert "First Name" in res_ok.filled_fields
        assert "resume_upload" in res_ok.filled_fields

        res_cap = await execute_career_form(db, app_cap, job_cap, prof, [], storage)
        assert res_cap.status == PipelineStatus.NEEDS_INPUT
        assert "captcha_required" in res_cap.missing_fields

    # Cancel and join the background handoff owner loop (and close its browser) before
    # disposing the shared :memory: StaticPool engine so it cannot race engine.dispose().
    if res_cap.captcha_session_id:
        from app.services.captcha import get_captcha_orchestrator
        from app.services.captcha_runtime import get_captcha_runtime

        await get_captcha_orchestrator().cancel_session(
            bind=engine, session_id=res_cap.captcha_session_id, user_id="u1"
        )
        await get_captcha_runtime().close_all_local()

    await engine.dispose()
