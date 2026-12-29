from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient

from app.schemas.common import ApplyMethod, JobSourceType, RemoteType
from app.sources.base import NormalizedJob


@pytest.mark.asyncio
async def test_profile_crud_and_resume_upload(client: AsyncClient) -> None:
    res = await client.get("/api/v1/profile")
    assert res.status_code == 200
    assert res.json()["salary_currency"] == "USD"

    update_res = await client.put(
        "/api/v1/profile",
        json={
            "full_name": "Alex Rivera",
            "headline": "Product Engineer · Node.js & FastAPI",
            "years_of_experience": 3.5,
            "avatar_data_url": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
            "email": "alex@example.com",
            "phone": "+1-555-0100",
            "location": "Berlin, Germany",
            "target_regions": ["EU", "US", "Remote"],
            "remote_only": False,
            "relocation_ok": True,
            "github_url": "https://github.com/alex",
            "linkedin_url": "https://linkedin.com/in/alex",
            "portfolio_url": "https://alex.dev",
            "notice_period_days": 30,
            "expected_salary_min": 120000,
            "expected_salary_max": 160000,
            "salary_currency": "EUR",
            "work_authorizations": [{"country": "Germany", "status": "Citizen"}],
            "skills": [{"name": "Python", "years": 5.0}, {"name": "FastAPI", "years": 3.0}],
            "summary": "Backend engineer specializing in Python and FastAPI.",
        },
    )
    assert update_res.status_code == 200
    assert update_res.json()["full_name"] == "Alex Rivera"
    assert update_res.json()["salary_currency"] == "EUR"

    upload_res = await client.post(
        "/api/v1/profile/resumes",
        data={"label": "Backend v1", "is_default": "true"},
        files={"file": ("resume.txt", b"Python FastAPI PostgreSQL", "text/plain")},
    )
    assert upload_res.status_code == 200
    resume_id = upload_res.json()["id"]
    assert upload_res.json()["is_default"] is True

    patch_resume = await client.patch(
        f"/api/v1/profile/resumes/{resume_id}",
        json={"label": "Backend v2"},
    )
    assert patch_resume.status_code == 200
    assert patch_resume.json()["label"] == "Backend v2"

    cert_res = await client.post(
        "/api/v1/profile/certificates",
        json={"name": "AWS SAA", "issuer": "Amazon", "issued_year": 2025},
    )
    assert cert_res.status_code == 200
    cert_id = cert_res.json()["id"]
    patch_cert = await client.patch(
        f"/api/v1/profile/certificates/{cert_id}",
        json={"name": "AWS Solutions Architect"},
    )
    assert patch_cert.status_code == 200
    assert patch_cert.json()["name"] == "AWS Solutions Architect"

    ans_res = await client.post(
        "/api/v1/profile/screening-answers",
        json={
            "question_key": "work_auth_eu",
            "question_label": "Are you authorized to work in the EU?",
            "answer_text": "Yes, EU citizen.",
        },
    )
    assert ans_res.status_code == 200
    ans_id = ans_res.json()["id"]
    patch_ans = await client.patch(
        f"/api/v1/profile/screening-answers/{ans_id}",
        json={"answer_text": "Yes, EU Blue Card."},
    )
    assert patch_ans.status_code == 200
    assert patch_ans.json()["answer_text"] == "Yes, EU Blue Card."

    assert (await client.delete(f"/api/v1/profile/resumes/{resume_id}")).status_code == 200
    assert (await client.delete(f"/api/v1/profile/certificates/{cert_id}")).status_code == 200
    assert (await client.delete(f"/api/v1/profile/screening-answers/{ans_id}")).status_code == 200
    assert (await client.delete("/api/v1/profile")).status_code == 200


@pytest.mark.asyncio
async def test_sync_match_and_dashboard_flow(client: AsyncClient) -> None:
    await client.put(
        "/api/v1/profile",
        json={
            "full_name": "Alex Rivera",
            "headline": "Product Engineer · Node.js & FastAPI",
            "years_of_experience": 3.5,
            "avatar_data_url": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
            "email": "alex@example.com",
            "skills": [{"name": "Python", "years": 5.0}],
            "summary": "Python FastAPI engineer",
            "remote_only": True,
        },
    )

    mock_jobs = [
        NormalizedJob(
            source=JobSourceType.REMOTIVE,
            external_id="rem-1",
            title="Python FastAPI Engineer",
            company="RemoteCorp",
            location="Worldwide",
            remote_type=RemoteType.REMOTE,
            country="Worldwide",
            url="https://remotive.com/jobs/1",
            apply_url="https://remotive.com/jobs/1",
            apply_method=ApplyMethod.CAREER_FORM,
            description="We need a Python FastAPI engineer.",
        ),
        NormalizedJob(
            source=JobSourceType.REMOTIVE,
            external_id="rem-2",
            title="Onsite Sales",
            company="LocalCo",
            location="New York",
            remote_type=RemoteType.ONSITE,
            url="https://remotive.com/jobs/2",
            apply_url="https://remotive.com/jobs/2",
            apply_method=ApplyMethod.MANUAL,
            description="Onsite sales role.",
        ),
    ]

    with patch("app.api.v1.jobs.RemotiveSource.fetch_jobs", new=AsyncMock(return_value=mock_jobs)):
        sync_res = await client.post(
            "/api/v1/jobs/sync",
            json={"greenhouse_boards": [], "remotive_search": "python", "remotive_limit": 10},
        )
    assert sync_res.status_code == 200
    assert sync_res.json()["new_jobs_count"] == 2

    match_res = await client.post("/api/v1/applications/match", json={"min_score": 0.2})
    assert match_res.status_code == 200
    assert match_res.json()["evaluated_count"] == 2
    assert match_res.json()["matched_count"] == 1
    assert match_res.json()["filtered_out_count"] == 1

    summary_res = await client.get("/api/v1/dashboard/summary")
    assert summary_res.status_code == 200
    assert summary_res.json()["total_jobs"] == 2
    assert summary_res.json()["review_queue_count"] == 1


@pytest.mark.asyncio
async def test_resume_upload_autofills_candidate_profile(client: AsyncClient) -> None:
    resume_text = (
        "Ajin Thomas\n"
        "Product Engineer - Node.js & NestJS\n"
        "Location: Kochi, India\n"
        "ajin.thomas@example.com | +91 98765 43210\n"
        "https://github.com/ajinthomas https://linkedin.com/in/ajinthomas\n\n"
        "Summary:\n"
        "Product Engineer with over 2.5 years of experience architecting scalable SaaS platforms "
        "using Node.js, NestJS, TypeScript, React, Vue, PostgreSQL, and MongoDB.\n\n"
        "EXPERIENCE\n"
        "Product Engineer | Carestack | Jan 2023 - Present\n"
        "Built event-driven microservices and migrated legacy systems.\n"
        "Software Engineer | Logezy Limited | Jun 2021 - Dec 2022\n\n"
        "EDUCATION\n"
        "B.Tech Computer Science, Cochin University 2021\n"
    ).encode("utf-8")

    upload_res = await client.post(
        "/api/v1/profile/resumes",
        data={"label": "Ajin Main", "is_default": "true"},
        files={"file": ("ajin_resume.txt", resume_text, "text/plain")},
    )
    assert upload_res.status_code == 200

    profile_res = await client.get("/api/v1/profile")
    assert profile_res.status_code == 200
    profile = profile_res.json()
    assert profile["full_name"] == "Ajin Thomas"
    assert profile["headline"] == "Product Engineer - Node.js & NestJS"
    assert profile["years_of_experience"] == 2.5
    assert profile["email"] == "ajin.thomas@example.com"
    assert profile["location"] == "Kochi, India"
    assert profile["github_url"] == "https://github.com/ajinthomas"
    assert profile["linkedin_url"] == "https://linkedin.com/in/ajinthomas"
    skill_names = {s["name"] for s in profile["skills"]}
    assert {"Node.js", "NestJS", "TypeScript", "PostgreSQL", "MongoDB"}.issubset(skill_names)
    assert "scalable SaaS platforms" in profile["summary"]
    assert len(profile["work_experiences"]) >= 2
    assert profile["work_experiences"][0]["company"] == "Carestack"
    assert len(profile["educations"]) >= 1
    assert "B.Tech" in profile["educations"][0]["degree"]


@pytest.mark.asyncio
async def test_multiline_pdf_experience_and_education_extraction(client: AsyncClient) -> None:
    multiline_resume = (
        "AJIN THOMAS\n"
        "Product Engineer\n"
        "EXPERIENCE\n"
        "Product Engineer( September 2025 - March 2026)\n"
        "Carestack\n"
        "Logezy Limited\n"
        "Full Stack Developer( August 2024 –September 2025)\n"
        "INIT Electronics PVT Ltd\n"
        "Branch Manager(jan-2019-feb-2022)\n"
        "B.Tech in Electronics & Communication\n"
        "College Of Engineering Kallooppara (CUSAT)\n"
        "(2014 – 2018)\n"
        "EDUCATION\n"
    ).encode("utf-8")

    upload_res = await client.post(
        "/api/v1/profile/resumes",
        data={"label": "Multiline PDF", "is_default": "true"},
        files={"file": ("multiline.txt", multiline_resume, "text/plain")},
    )
    assert upload_res.status_code == 200
    profile = (await client.get("/api/v1/profile")).json()
    companies = {item["company"] for item in profile["work_experiences"]}
    assert {"Carestack", "Logezy Limited", "INIT Electronics PVT Ltd"}.issubset(companies)
    assert len(profile["educations"]) >= 1
    assert "College Of Engineering Kallooppara" in profile["educations"][0]["institution"]


@pytest.mark.asyncio
async def test_irrelevant_jobs_score_low_and_do_not_match(client: AsyncClient) -> None:
    await client.put(
        "/api/v1/profile",
        json={
            "full_name": "Ajin Thomas",
            "headline": "Product Engineer",
            "email": "ajin@example.com",
            "skills": [
                {"name": "Node.js", "years": 2.5},
                {"name": "NestJS", "years": 2.5},
                {"name": "TypeScript", "years": 2.5},
                {"name": "PostgreSQL", "years": 2.5},
            ],
            "summary": "Product Engineer building scalable Node.js and NestJS microservices.",
        },
    )

    mock_jobs = [
        NormalizedJob(
            source=JobSourceType.REMOTIVE,
            external_id="rel-node-1",
            title="Senior Node.js Backend Developer",
            company="iNautical Software",
            location="Remote",
            remote_type=RemoteType.REMOTE,
            url="https://example.com/jobs/1",
            apply_url="https://example.com/jobs/1",
            apply_method=ApplyMethod.CAREER_FORM,
            description="Looking for a Node.js, NestJS, TypeScript, and PostgreSQL developer.",
        ),
        NormalizedJob(
            source=JobSourceType.REMOTIVE,
            external_id="irrel-mkt-1",
            title="Marketing Director, APAC",
            company="BrandCo",
            location="Remote",
            remote_type=RemoteType.REMOTE,
            url="https://example.com/jobs/2",
            apply_url="https://example.com/jobs/2",
            apply_method=ApplyMethod.CAREER_FORM,
            description="Lead brand campaigns, paid acquisition, PR, and field marketing.",
        ),
        NormalizedJob(
            source=JobSourceType.REMOTIVE,
            external_id="irrel-office-1",
            title="Remote Office Assistant",
            company="AdminCo",
            location="Remote",
            remote_type=RemoteType.REMOTE,
            url="https://example.com/jobs/3",
            apply_url="https://example.com/jobs/3",
            apply_method=ApplyMethod.CAREER_FORM,
            description="Manage calendar scheduling, travel bookings, and office invoices.",
        ),
    ]

    with patch("app.api.v1.jobs.RemotiveSource.fetch_jobs", new=AsyncMock(return_value=mock_jobs)):
        await client.post(
            "/api/v1/jobs/sync",
            json={"greenhouse_boards": [], "remotive_search": "all", "remotive_limit": 10},
        )

    match_res = await client.post("/api/v1/applications/match", json={"min_score": 0.35})
    assert match_res.status_code == 200
    assert match_res.json()["matched_count"] == 1

    apps = (await client.get("/api/v1/applications")).json()
    matched_titles = [a["job"]["title"] for a in apps if a["status"] == "matched"]
    assert matched_titles == ["Senior Node.js Backend Developer"]


@pytest.mark.asyncio
async def test_experience_gate_blocks_senior_roles_for_junior_engineers(client: AsyncClient) -> None:
    await client.put(
        "/api/v1/profile",
        json={
            "full_name": "Junior Dev",
            "headline": "Backend Developer",
            "years_of_experience": 1.5,
            "email": "junior@example.com",
            "skills": [{"name": "Node.js", "years": 1.5}, {"name": "TypeScript", "years": 1.5}],
            "summary": "Backend Developer with 1.5 years in Node.js and TypeScript.",
        },
    )

    mock_jobs = [
        NormalizedJob(
            source=JobSourceType.REMOTIVE,
            external_id="exp-mid-1",
            title="Node.js Backend Developer (1-3 years)",
            company="MidCo",
            location="Remote",
            remote_type=RemoteType.REMOTE,
            url="https://example.com/jobs/mid",
            apply_url="https://example.com/jobs/mid",
            apply_method=ApplyMethod.CAREER_FORM,
            description="Looking for a Node.js and TypeScript developer with 1-3 years experience.",
        ),
        NormalizedJob(
            source=JobSourceType.REMOTIVE,
            external_id="exp-prin-1",
            title="Principal Node.js Architect",
            company="BigCo",
            location="Remote",
            remote_type=RemoteType.REMOTE,
            url="https://example.com/jobs/prin",
            apply_url="https://example.com/jobs/prin",
            apply_method=ApplyMethod.CAREER_FORM,
            description="Requires 7+ years of experience with Node.js and TypeScript architecture.",
        ),
    ]

    with patch("app.api.v1.jobs.RemotiveSource.fetch_jobs", new=AsyncMock(return_value=mock_jobs)):
        await client.post(
            "/api/v1/jobs/sync",
            json={"greenhouse_boards": [], "remotive_search": "node", "remotive_limit": 10},
        )

    match_res = await client.post("/api/v1/applications/match", json={"min_score": 0.35})
    assert match_res.status_code == 200
    assert match_res.json()["matched_count"] == 1
    assert match_res.json()["filtered_out_count"] == 1

    apps = (await client.get("/api/v1/applications")).json()
    by_title = {a["job"]["title"]: a for a in apps}
    assert by_title["Node.js Backend Developer (1-3 years)"]["status"] == "matched"
    assert by_title["Principal Node.js Architect"]["filter_passed"] is False
    assert "experience_below_requirement" in by_title["Principal Node.js Architect"]["filter_reasons"]
