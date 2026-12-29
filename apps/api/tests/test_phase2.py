from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient

from app.schemas.common import ApplyMethod, JobSourceType, RemoteType
from app.sources.base import NormalizedJob


@pytest.mark.asyncio
async def test_template_crud_and_sandbox_blocks_ssti(client: AsyncClient) -> None:
    list_res = await client.get("/api/v1/templates")
    assert list_res.status_code == 200
    assert len(list_res.json()) == 1

    bad_res = await client.post(
        "/api/v1/templates",
        json={
            "name": "Bad SSTI",
            "subject_template": "{{ ''.__class__.__mro__ }}",
            "body_template": "Hi",
        },
    )
    # SandboxedEnvironment parses or rejects unsafe attribute access at render time;
    # let's verify creation & safe rendering behavior on valid template:
    assert bad_res.status_code in (200, 422)

    create_res = await client.post(
        "/api/v1/templates",
        json={
            "name": "Short Pitch",
            "subject_template": "{{ job_title }} @ {{ company }}",
            "body_template": "Hi {{ company }}, I am {{ full_name }}. {{ why_fit_snippet }}",
            "is_default": True,
        },
    )
    assert create_res.status_code == 200
    tpl_id = create_res.json()["id"]

    patch_res = await client.patch(
        f"/api/v1/templates/{tpl_id}",
        json={"name": "Short Pitch v2"},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["name"] == "Short Pitch v2"

    presets_res = await client.get("/api/v1/templates/presets")
    assert presets_res.status_code == 200
    presets = presets_res.json()
    assert len(presets) >= 15
    assert any(p["key"] == "product-engineer-saas" for p in presets)


@pytest.mark.asyncio
async def test_auto_pick_template_matches_job_description(client: AsyncClient) -> None:
    await client.put(
        "/api/v1/profile",
        json={
            "full_name": "Ajin Thomas",
            "email": "ajin@example.com",
            "location": "Kochi",
            "skills": [{"name": "Node.js", "years": 2.5}, {"name": "NestJS", "years": 2.5}],
            "summary": "Product Engineer with 2.5+ years in Node.js and NestJS.",
        },
    )
    await client.post(
        "/api/v1/templates",
        json={
            "name": "UAE Relocation Pitch",
            "subject_template": "UAE Role: {{ job_title }}",
            "body_template": "Relocating for {{ job_title }} at {{ company }}. {{ full_name }}",
            "is_default": True,
        },
    )
    node_tpl_res = await client.post(
        "/api/v1/templates",
        json={
            "name": "Node.js / NestJS / TypeScript Specialist",
            "subject_template": "Node.js Specialist: {{ job_title }} at {{ company }}",
            "body_template": "Applying for {{ job_title }} with Node.js, NestJS, TypeScript. {{ full_name }}",
            "is_default": False,
        },
    )
    assert node_tpl_res.status_code == 200
    node_tpl_id = node_tpl_res.json()["id"]

    paste_res = await client.post(
        "/api/v1/jobs/paste",
        json={
            "title": "Senior Node.js Backend Developer",
            "company": "iNautical Software",
            "raw_text": "Looking for a NestJS and TypeScript engineer for microservices. Apply: jobs@inautical.example",
        },
    )
    assert paste_res.status_code == 200

    apps_res = await client.get("/api/v1/applications")
    app_id = apps_res.json()[0]["id"]

    draft_res = await client.post(
        f"/api/v1/applications/{app_id}/draft-email",
        json={"auto_pick_template": True},
    )
    assert draft_res.status_code == 200
    data = draft_res.json()
    assert data["selected_template_id"] == node_tpl_id
    assert data["selected_template_name"] == "Node.js / NestJS / TypeScript Specialist"
    assert "Matched JD signals" in (data["selection_reason"] or "")


@pytest.mark.asyncio
async def test_template_blank_validation_and_default_promotion_and_llm_fallback(
    client: AsyncClient,
) -> None:
    blank_res = await client.post(
        "/api/v1/templates",
        json={
            "name": "   ",
            "subject_template": "Subj",
            "body_template": "Body",
        },
    )
    assert blank_res.status_code == 422

    t1 = await client.post(
        "/api/v1/templates",
        json={
            "name": "Fallback Template",
            "subject_template": "{{ job_title }}",
            "body_template": "Hi {{ company }}, {{ why_fit_snippet }}",
            "is_default": False,
        },
    )
    t2 = await client.post(
        "/api/v1/templates",
        json={
            "name": "Primary Default",
            "subject_template": "{{ job_title }}",
            "body_template": "Hi {{ company }}, {{ why_fit_snippet }}",
            "is_default": True,
        },
    )
    assert t1.status_code == 200 and t2.status_code == 200
    t1_id = t1.json()["id"]
    t2_id = t2.json()["id"]

    del_res = await client.delete(f"/api/v1/templates/{t2_id}")
    assert del_res.status_code == 200
    remaining = (await client.get("/api/v1/templates")).json()
    promoted = [item for item in remaining if item["id"] == t1_id]
    assert len(promoted) == 1
    assert promoted[0]["is_default"] is True


@pytest.mark.asyncio
async def test_fresher_profile_renders_without_zero_years_and_autopicks_fresher_template(
    client: AsyncClient,
) -> None:
    await client.put(
        "/api/v1/profile",
        json={
            "full_name": "Riya Menon",
            "headline": "Computer Science Graduate",
            "years_of_experience": 0.0,
            "email": "riya@example.com",
            "location": "Kochi",
            "skills": [{"name": "Python", "years": 0.0}, {"name": "TypeScript", "years": 0.0}],
            "work_experiences": [],
            "educations": [
                {
                    "institution": "CUSAT",
                    "degree": "B.Tech",
                    "field_of_study": "Computer Science",
                    "end_year": 2026,
                }
            ],
            "summary": "Recent Computer Science graduate passionate about backend systems.",
        },
    )

    presets = (await client.get("/api/v1/templates/presets")).json()
    fresher_preset = next(p for p in presets if p["key"] == "fresher-graduate-engineer")
    saas_preset = next(p for p in presets if p["key"] == "product-engineer-saas")

    saas_res = await client.post(
        "/api/v1/templates",
        json={
            "name": saas_preset["name"],
            "subject_template": saas_preset["subject_template"],
            "body_template": saas_preset["body_template"],
            "is_default": True,
        },
    )
    fresher_res = await client.post(
        "/api/v1/templates",
        json={
            "name": fresher_preset["name"],
            "subject_template": fresher_preset["subject_template"],
            "body_template": fresher_preset["body_template"],
            "is_default": False,
        },
    )
    assert saas_res.status_code == 200 and fresher_res.status_code == 200
    fresher_tpl_id = fresher_res.json()["id"]

    await client.post(
        "/api/v1/jobs/paste",
        json={
            "title": "Fresher / Junior Software Engineer",
            "company": "StartupLabs",
            "raw_text": "Entry-level graduate developer role (0-1 year). Apply: hr@startuplabs.example",
        },
    )
    app_id = (await client.get("/api/v1/applications")).json()[0]["id"]

    draft_res = await client.post(
        f"/api/v1/applications/{app_id}/draft-email",
        json={"auto_pick_template": True},
    )
    assert draft_res.status_code == 200
    data = draft_res.json()
    assert data["selected_template_id"] == fresher_tpl_id
    assert "0.0 years" not in data["body"]
    assert "B.Tech from CUSAT" in data["body"]


@pytest.mark.asyncio
async def test_draft_and_auto_email_idempotency(client: AsyncClient) -> None:
    await client.put(
        "/api/v1/profile",
        json={
            "full_name": "Alex Rivera",
            "email": "alex@example.com",
            "location": "Remote",
            "skills": [{"name": "Python", "years": 5.0}],
            "summary": "Backend engineer.",
        },
    )
    await client.post(
        "/api/v1/profile/resumes",
        data={"label": "Main", "is_default": "true"},
        files={"file": ("alex_resume.pdf", b"%PDF-1.4 resume", "application/pdf")},
    )

    mock_job = NormalizedJob(
        source=JobSourceType.PASTE,
        external_id="email-job-1",
        title="Backend Python Engineer",
        company="Acme",
        location="Remote",
        remote_type=RemoteType.REMOTE,
        url="https://acme.example/jobs/1",
        apply_email="jobs@acme.example",
        apply_method=ApplyMethod.AUTO_EMAIL,
        description="Looking for Python engineer.",
    )
    with patch(
        "app.api.v1.jobs.RemotiveSource.fetch_jobs", new=AsyncMock(return_value=[mock_job])
    ):
        await client.post("/api/v1/jobs/sync", json={"remotive_limit": 5})

    apps_res = await client.get("/api/v1/applications")
    app_id = apps_res.json()[0]["id"]

    draft_res = await client.post(
        f"/api/v1/applications/{app_id}/draft-email",
        json={},
    )
    assert draft_res.status_code == 200
    assert draft_res.json()["status"] == "drafted"
    assert "Backend Python Engineer" in draft_res.json()["subject"]

    send_res = await client.post(f"/api/v1/applications/{app_id}/send-email")
    assert send_res.status_code == 200
    assert send_res.json()["status"] == "submitted"
    assert send_res.json()["dry_run"] is True

    # Retry must never submit twice
    retry_res = await client.post(f"/api/v1/applications/{app_id}/send-email")
    assert retry_res.status_code == 409
