from email.message import EmailMessage
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from httpx import AsyncClient

from app.core.config import get_settings
from app.schemas.common import ApplyMethod, JobSourceType
from app.sources.adzuna import AdzunaSource
from app.sources.ashby import AshbySource
from app.sources.imap_alerts import parse_alert_email
from app.sources.lever import LeverSource


@pytest.mark.asyncio
async def test_lever_and_ashby_and_adzuna_sources() -> None:
    def lever_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {
                    "id": "lv-1",
                    "text": "Platform Engineer",
                    "hostedUrl": "https://jobs.lever.co/acme/lv-1",
                    "applyUrl": "https://jobs.lever.co/acme/lv-1/apply",
                    "workplaceType": "remote",
                    "categories": {"location": "Europe"},
                    "descriptionPlain": "Kubernetes and Python",
                }
            ],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(lever_handler)) as client:
        lever_jobs = await LeverSource("acme", client=client).fetch_jobs()
    assert len(lever_jobs) == 1
    assert lever_jobs[0].source == JobSourceType.LEVER
    assert lever_jobs[0].apply_method == ApplyMethod.CAREER_FORM

    def ashby_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "id": "ab-1",
                        "title": "ML Engineer",
                        "jobUrl": "https://jobs.ashbyhq.com/acme/ab-1",
                        "applyUrl": "https://jobs.ashbyhq.com/acme/ab-1/application",
                        "location": "San Francisco / Remote",
                        "isRemote": True,
                        "descriptionPlain": "PyTorch",
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(ashby_handler)) as client:
        ashby_jobs = await AshbySource("acme", client=client).fetch_jobs()
    assert len(ashby_jobs) == 1
    assert ashby_jobs[0].source == JobSourceType.ASHBY

    def adzuna_handler(request: httpx.Request) -> httpx.Response:
        assert "/jobs/de/search/" in str(request.url)
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": "az-1",
                        "title": "Backend Engineer",
                        "redirect_url": "https://example.de/jobs/1",
                        "company": {"display_name": "BerlinTech"},
                        "location": {"display_name": "Berlin, Germany"},
                        "description": "Python FastAPI",
                        "salary_min": 80000,
                        "salary_max": 100000,
                    }
                ]
            },
        )

    settings = get_settings()
    with (
        patch.object(settings, "adzuna_app_id", "test-id"),
        patch.object(settings, "adzuna_app_key", "test-key"),
    ):
        async with httpx.AsyncClient(transport=httpx.MockTransport(adzuna_handler)) as client:
            adzuna_jobs = await AdzunaSource(country="de", query="python", client=client).fetch_jobs()
    assert len(adzuna_jobs) == 1
    assert adzuna_jobs[0].country == "DE"


@pytest.mark.asyncio
async def test_paste_job_enforces_blocklist_and_extracts_email(client: AsyncClient) -> None:
    res_manual = await client.post(
        "/api/v1/jobs/paste",
        json={
            "url": "https://www.linkedin.com/jobs/view/999",
            "raw_text": "Senior Engineer at LinkedIn posting without direct email.",
        },
    )
    assert res_manual.status_code == 200
    assert res_manual.json()["apply_method"] == "manual"

    res_email = await client.post(
        "/api/v1/jobs/paste",
        json={
            "url": "https://www.indeed.com/viewjob?jk=123",
            "raw_text": "Apply directly to careers@globalco.example for Backend Role.",
        },
    )
    assert res_email.status_code == 200
    assert res_email.json()["apply_method"] == "auto_email"
    assert res_email.json()["apply_email"] == "careers@globalco.example"


@pytest.mark.asyncio
async def test_imap_alert_parsing_and_encrypted_config(client: AsyncClient) -> None:
    msg = EmailMessage()
    msg["Subject"] = "Job Alert: Staff Python Engineer"
    msg["From"] = "alerts@company.example"
    msg.set_content("Apply via Google Form: https://docs.google.com/forms/d/e/abc/viewform")
    parsed = parse_alert_email(msg.as_bytes())
    assert parsed.source == JobSourceType.IMAP
    assert parsed.apply_method == ApplyMethod.GOOGLE_FORM

    cfg_res = await client.post(
        "/api/v1/jobs/imap",
        json={
            "host": "imap.example.com",
            "port": 993,
            "username": "user@example.com",
            "password": "super-secret-app-password",
            "folder": "INBOX",
        },
    )
    assert cfg_res.status_code == 200
    assert "password" not in cfg_res.json()
    assert "encrypted_password" not in cfg_res.json()

    with patch(
        "app.api.v1.jobs.ImapAlertSource.fetch_jobs", new=AsyncMock(return_value=[parsed])
    ):
        sync_res = await client.post("/api/v1/jobs/imap/sync")
    assert sync_res.status_code == 200
    assert sync_res.json()["new_jobs_count"] == 1
