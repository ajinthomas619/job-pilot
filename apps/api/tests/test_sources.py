import httpx
import pytest

from app.schemas.common import ApplyMethod, JobSourceType, RemoteType
from app.sources.greenhouse import GreenhouseSource
from app.sources.remotive import RemotiveSource


@pytest.mark.asyncio
async def test_greenhouse_source_parses_jobs() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "boards-api.greenhouse.io" in str(request.url)
        return httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "id": 42,
                        "title": "Senior Python Engineer",
                        "absolute_url": "https://boards.greenhouse.io/acme/jobs/42",
                        "location": {"name": "Remote - Global"},
                        "content": "<p>Python, FastAPI, PostgreSQL</p>",
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        jobs = await GreenhouseSource("acme", client=client).fetch_jobs()

    assert len(jobs) == 1
    assert jobs[0].source == JobSourceType.GREENHOUSE
    assert jobs[0].external_id == "acme:42"
    assert jobs[0].remote_type == RemoteType.REMOTE
    assert jobs[0].apply_method == ApplyMethod.CAREER_FORM


@pytest.mark.asyncio
async def test_remotive_source_parses_global_jobs() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "remotive.com/api/remote-jobs" in str(request.url)
        return httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "id": 99,
                        "title": "Full Stack Engineer",
                        "company_name": "GlobalCo",
                        "url": "https://remotive.com/remote-jobs/software-dev/full-stack-99",
                        "candidate_required_location": "Worldwide",
                        "description": "<p>TypeScript and Python</p>",
                        "category": "Software Development",
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        jobs = await RemotiveSource(search="python", limit=10, client=client).fetch_jobs()

    assert len(jobs) == 1
    assert jobs[0].source == JobSourceType.REMOTIVE
    assert jobs[0].country == "Worldwide"
    assert jobs[0].remote_type == RemoteType.REMOTE
