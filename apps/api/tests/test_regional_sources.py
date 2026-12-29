import httpx
import pytest
from httpx import AsyncClient

from app.schemas.common import ApplyMethod, JobSourceType
from app.sources.arbeitnow import ArbeitnowSource
from app.sources.freelancer import FreelancerSource
from app.sources.hn_hiring import HackerNewsHiringSource
from app.sources.jobicy import JobicySource
from app.sources.portal import parse_portal_html
from app.sources.working_nomads import WorkingNomadsSource


@pytest.mark.asyncio
async def test_default_subscriptions_seeded_for_every_profile(client: AsyncClient) -> None:
    res = await client.get("/api/v1/subscriptions")
    assert res.status_code == 200
    subs = res.json()
    identifiers = {item["identifier"] for item in subs}
    assert "https://technopark.in/job-search" in identifiers
    assert "https://infopark.in/companies-job" in identifiers
    assert "https://cyberparks.in/careers/" in identifiers


@pytest.mark.asyncio
async def test_jobicy_and_arbeitnow_sources() -> None:
    def jobicy_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "id": 101,
                        "jobTitle": "Senior Go Engineer",
                        "companyName": "GulfTech",
                        "url": "https://jobicy.com/jobs/101",
                        "jobGeo": "UAE",
                        "jobDescription": "<p>Distributed systems</p>",
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(jobicy_handler)) as hc:
        jobs = await JobicySource(geo="uae", client=hc).fetch_jobs()
    assert len(jobs) == 1
    assert jobs[0].source == JobSourceType.JOBICY
    assert jobs[0].country == "UAE"

    def arbeitnow_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "slug": "backend-1",
                        "title": "Backend Engineer",
                        "company_name": "KiwiTech",
                        "url": "https://www.arbeitnow.com/jobs/backend-1",
                        "location": "Auckland, New Zealand",
                        "remote": True,
                        "description": "<p>Python</p>",
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(arbeitnow_handler)) as hc:
        a_jobs = await ArbeitnowSource(client=hc).fetch_jobs()
    assert len(a_jobs) == 1
    assert a_jobs[0].source == JobSourceType.ARBEITNOW


def test_portal_html_parser_jsonld_and_links() -> None:
    html_doc = """
    <html><head>
      <script type="application/ld+json">
      {
        "@type": "JobPosting",
        "title": "Python Developer",
        "hiringOrganization": {"name": "TechnoparkCo"},
        "url": "https://technopark.in/job/python-dev",
        "description": "Send CV to careers@technoparkco.example"
      }
      </script>
    </head><body></body></html>
    """
    jobs = parse_portal_html(
        html_doc,
        base_url="https://technopark.in/job-search",
        source_type=JobSourceType.TECHNOPARK,
        default_country="India",
    )
    assert len(jobs) == 1
    assert jobs[0].apply_method == ApplyMethod.AUTO_EMAIL
    assert jobs[0].apply_email == "careers@technoparkco.example"

    # Fallback anchor extraction
    anchor_html = '<a href="/companies-job/infopark-kochi-python">Senior Python Engineer</a>'
    a_jobs = parse_portal_html(
        anchor_html,
        base_url="https://infopark.in/companies-job",
        source_type=JobSourceType.INFOPARK,
        default_country="India",
    )
    assert len(a_jobs) == 1
    assert a_jobs[0].url == "https://infopark.in/companies-job/infopark-kochi-python"

    # RSS 2.0 feed extraction
    rss_doc = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Staff Python Engineer</title>
        <link>https://weworkremotely.com/remote-jobs/staff-python</link>
        <description>Apply via jobs@wwrco.example</description>
      </item>
    </channel></rss>"""
    rss_jobs = parse_portal_html(
        rss_doc,
        base_url="https://weworkremotely.com/categories/remote-programming-jobs.rss",
        source_type=JobSourceType.PORTAL,
        default_country="Worldwide",
    )
    assert len(rss_jobs) == 1
    assert rss_jobs[0].apply_method == ApplyMethod.AUTO_EMAIL
    assert rss_jobs[0].apply_email == "jobs@wwrco.example"


@pytest.mark.asyncio
async def test_hn_hiring_and_working_nomads_sources() -> None:
    def hn_handler(request: httpx.Request) -> httpx.Response:
        if "search_by_date" in str(request.url):
            return httpx.Response(200, json={"hits": [{"objectID": "999"}]})
        return httpx.Response(
            200,
            json={
                "children": [
                    {
                        "id": 12345,
                        "text": "YC Startup | Backend Engineer | Remote | Apply: founders@ycstartup.example",
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(hn_handler)) as hc:
        hn_jobs = await HackerNewsHiringSource(client=hc).fetch_jobs()
    assert len(hn_jobs) == 1
    assert hn_jobs[0].source == JobSourceType.HN_HIRING
    assert hn_jobs[0].apply_method == ApplyMethod.AUTO_EMAIL
    assert hn_jobs[0].apply_email == "founders@ycstartup.example"

    def wn_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {
                    "title": "Python Engineer",
                    "company_name": "NomadCo",
                    "url": "https://workingnomads.com/jobs/1",
                    "location": "Anywhere",
                    "description": "<p>FastAPI</p>",
                }
            ],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(wn_handler)) as hc:
        wn_jobs = await WorkingNomadsSource(client=hc).fetch_jobs()
    assert len(wn_jobs) == 1
    assert wn_jobs[0].source == JobSourceType.WORKING_NOMADS


@pytest.mark.asyncio
async def test_freelancer_source() -> None:
    def fl_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "result": {
                    "projects": [
                        {
                            "id": 777,
                            "title": "Build FastAPI Microservice",
                            "seo_url": "python/build-fastapi-microservice",
                            "preview_description": "Need Python developer",
                            "budget": {"minimum": 500, "maximum": 1500},
                            "currency": {"code": "USD"},
                        }
                    ]
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(fl_handler)) as hc:
        fl_jobs = await FreelancerSource(query="python", client=hc).fetch_jobs()
    assert len(fl_jobs) == 1
    assert fl_jobs[0].source == JobSourceType.FREELANCER
    assert fl_jobs[0].salary_min == 500
    assert fl_jobs[0].apply_method == ApplyMethod.MANUAL
