import asyncio
import hashlib
import html
import json
import re
import xml.etree.ElementTree as ET
from urllib.parse import urljoin, urlparse

import httpx
from playwright.async_api import async_playwright

from app.schemas.common import JobSourceType, RemoteType
from app.services.safety import is_blocked_domain, resolve_apply_method
from app.sources.base import NormalizedJob

_JSONLD_RE = re.compile(
    r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
    re.DOTALL | re.IGNORECASE,
)
_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
_ANCHOR_RE = re.compile(
    r"<a[^>]+href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>",
    re.DOTALL | re.IGNORECASE,
)
_TAG_RE = re.compile(r"<[^>]+>")
_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_SCRIPT_STYLE_RE = re.compile(r"<(script|style|nav|header|footer)\b[^>]*>.*?</\1>", re.DOTALL | re.IGNORECASE)
_GENERIC_ANCHOR_TITLES = frozenset(
    {
        "jobs",
        "careers",
        "job search",
        "view all",
        "apply now",
        "apply",
        "view details",
        "read more",
        "learn more",
        "more details",
        "careers @ park centre",
    }
)
_PORTAL_GENERIC_EMAILS = ("info@infopark.in", "info@technopark.org", "info@cyberparks.in")


def _clean_text(raw: str) -> str:
    return re.sub(r"\s+", " ", _TAG_RE.sub(" ", html.unescape(raw))).strip()


def _slug_to_title(slug: str) -> str:
    cleaned = re.sub(r"[-_]+", " ", slug.strip("/")).strip()
    return cleaned.title() if cleaned else ""


def _parse_jsonld_jobs(
    raw_html: str,
    base_url: str,
    source_type: JobSourceType,
    default_country: str | None,
) -> list[NormalizedJob]:
    jobs: list[NormalizedJob] = []
    for match in _JSONLD_RE.findall(raw_html):
        try:
            data = json.loads(match.strip())
        except json.JSONDecodeError:
            continue
        items = data if isinstance(data, list) else [data]
        for entry in items:
            if not isinstance(entry, dict) or entry.get("@type") != "JobPosting":
                continue
            title = str(entry.get("title", "")).strip()
            if not title:
                continue
            org = entry.get("hiringOrganization")
            company = str(org.get("name", "Unknown")) if isinstance(org, dict) else "Unknown"
            job_url = urljoin(base_url, str(entry.get("url", base_url)))
            if is_blocked_domain(job_url):
                continue
            description = _clean_text(str(entry.get("description", "")))
            emails = _EMAIL_RE.findall(description)
            apply_email = emails[0] if emails else None
            ext_id = hashlib.sha256(f"{job_url}:{title}:{company}".encode()).hexdigest()[:24]
            jobs.append(
                NormalizedJob(
                    source=source_type,
                    external_id=ext_id,
                    title=title,
                    company=company,
                    location=default_country or "Unspecified",
                    remote_type=(
                        RemoteType.REMOTE
                        if "remote" in f"{title} {description}".lower()
                        else RemoteType.UNKNOWN
                    ),
                    country=default_country,
                    url=job_url,
                    apply_url=job_url,
                    apply_email=apply_email,
                    apply_method=resolve_apply_method(
                        job_url=job_url, apply_url=job_url, apply_email=apply_email
                    ),
                    description=description,
                    raw_metadata={"portal_url": base_url},
                )
            )
    return jobs


def parse_portal_rss(
    raw_xml: str,
    base_url: str,
    source_type: JobSourceType = JobSourceType.PORTAL,
    default_country: str | None = None,
) -> list[NormalizedJob]:
    """Parse RSS 2.0 job feeds (e.g. WeWorkRemotely, Python.org, Jobspresso)."""
    try:
        root = ET.fromstring(raw_xml)
    except ET.ParseError:
        return []

    jobs: list[NormalizedJob] = []
    for item in root.findall(".//item")[:30]:
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        raw_desc = item.findtext("description") or ""
        if not title or not link or is_blocked_domain(link):
            continue
        description = _clean_text(raw_desc)
        emails = _EMAIL_RE.findall(description)
        apply_email = emails[0] if emails else None
        ext_id = hashlib.sha256(link.encode()).hexdigest()[:24]
        jobs.append(
            NormalizedJob(
                source=source_type,
                external_id=ext_id,
                title=title[:300],
                company=base_url.split("//")[-1].split("/")[0],
                location=default_country or "Worldwide",
                remote_type=(
                    RemoteType.REMOTE
                    if "remote" in f"{title} {description}".lower()
                    else RemoteType.UNKNOWN
                ),
                country=default_country,
                url=link,
                apply_url=link,
                apply_email=apply_email,
                apply_method=resolve_apply_method(
                    job_url=link, apply_url=link, apply_email=apply_email
                ),
                description=description,
                raw_metadata={"rss_url": base_url},
            )
        )
    return jobs


def parse_portal_html(
    raw_html: str,
    base_url: str,
    source_type: JobSourceType = JobSourceType.PORTAL,
    default_country: str | None = None,
) -> list[NormalizedJob]:
    """Extract jobs from RSS, static HTML, or Playwright-rendered portal HTML safely."""
    if is_blocked_domain(base_url):
        return []

    stripped = raw_html.lstrip()
    if stripped.startswith("<?xml") or stripped.startswith("<rss"):
        return parse_portal_rss(raw_html, base_url, source_type, default_country)

    jsonld_jobs = _parse_jsonld_jobs(raw_html, base_url, source_type, default_country)
    if jsonld_jobs:
        return jsonld_jobs

    cleaned_html = _COMMENT_RE.sub(" ", raw_html)
    jobs: list[NormalizedJob] = []
    seen_urls: set[str] = set()
    base_host = urlparse(base_url).netloc.lower()

    for href, anchor_body in _ANCHOR_RE.findall(cleaned_html):
        lower_href = href.lower()
        is_infopark_detail = "/jobs/" in lower_href or "/company-jobs/details/" in lower_href
        is_generic_job_link = any(
            kw in lower_href
            for kw in ("/job/", "/jobs/", "/career/", "/careers/", "/opening/", "/position/", "companies-job")
        )
        if not is_infopark_detail and not is_generic_job_link:
            continue
        if any(
            skip in lower_href
            for skip in (
                "/companies-job/infopark-kochi-phase-",
                "/companies-job/infopark-thrissur",
                "/companies-job/infopark-cherthala",
                "/companies-job/i-by-infopark-",
                "/about/",
                "/contact",
                "#",
            )
        ):
            continue

        full_url = urljoin(base_url, href.strip())
        if full_url in seen_urls or full_url.rstrip("/") == base_url.rstrip("/"):
            continue
        if is_blocked_domain(full_url):
            continue

        raw_title = _clean_text(anchor_body).lstrip("-> ").strip()[:200]
        parsed_path = urlparse(full_url).path.strip("/").split("/")
        company = base_host
        title = raw_title

        # Infopark URL format: /jobs/<company-slug>/<job-title-slug>
        if len(parsed_path) >= 3 and parsed_path[0] == "jobs":
            company = _slug_to_title(parsed_path[1])[:200] or base_host
            if not title or title.lower() in _GENERIC_ANCHOR_TITLES:
                title = _slug_to_title(parsed_path[2])[:200]

        if len(title) < 4 or title.lower() in _GENERIC_ANCHOR_TITLES:
            continue

        seen_urls.add(full_url)
        ext_id = hashlib.sha256(full_url.encode()).hexdigest()[:24]
        jobs.append(
            NormalizedJob(
                source=source_type,
                external_id=ext_id,
                title=title,
                company=company,
                location=default_country or "Unspecified",
                remote_type=RemoteType.REMOTE if "remote" in title.lower() else RemoteType.UNKNOWN,
                country=default_country,
                url=full_url,
                apply_url=full_url,
                apply_method=resolve_apply_method(job_url=full_url, apply_url=full_url),
                description=title,
                raw_metadata={"portal_url": base_url},
            )
        )
        if len(jobs) >= 30:
            break
    return jobs


def _enrich_job_from_detail_html(job: NormalizedJob, detail_html: str) -> NormalizedJob:
    """Extract rich title, company, description, and direct apply email from a job detail page."""
    cleaned_body = _SCRIPT_STYLE_RE.sub(" ", _COMMENT_RE.sub(" ", detail_html))
    main_text = _clean_text(cleaned_body)

    h_matches = re.findall(r"<h[12][^>]*>(.*?)</h[12]>", detail_html, re.DOTALL | re.IGNORECASE)
    better_title = job.title
    for h_raw in h_matches:
        candidate = _clean_text(h_raw)
        if (
            4 <= len(candidate) <= 180
            and "-->" not in candidate
            and candidate.lower() not in _GENERIC_ANCHOR_TITLES
        ):
            better_title = candidate
            break

    company = job.company
    comp_match = re.search(r"Company\s*[:\-]\s*([A-Za-z0-9 &.,()'-]{2,120})", main_text)
    if comp_match:
        company = comp_match.group(1).strip()

    emails = [
        em
        for em in _EMAIL_RE.findall(detail_html)
        if em.lower() not in _PORTAL_GENERIC_EMAILS
        and not em.lower().startswith(("noreply@", "no-reply@"))
    ]
    apply_email = emails[0] if emails else job.apply_email
    description = main_text[:3500] if len(main_text) > len(job.description) else job.description
    apply_method = resolve_apply_method(
        job_url=job.url,
        apply_url=job.apply_url,
        apply_email=apply_email,
    )
    return job.model_copy(
        update={
            "title": better_title[:300],
            "company": company[:200],
            "description": description,
            "apply_email": apply_email,
            "apply_method": apply_method,
        }
    )


class CareerPortalSource:
    """Scrapes Technopark, Infopark, Cyberpark, and regional career portals."""

    def __init__(
        self,
        url: str,
        source_type: JobSourceType = JobSourceType.PORTAL,
        default_country: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.url = url.strip()
        self.source_type = source_type
        self.default_country = default_country
        self._client = client

    async def fetch_jobs(self) -> list[NormalizedJob]:
        if is_blocked_domain(self.url):
            return []

        raw_html = ""
        if self._client is not None:
            resp = await self._client.get(
                self.url, headers={"User-Agent": "Mozilla/5.0"}, timeout=20.0
            )
            resp.raise_for_status()
            raw_html = resp.text
        else:
            async with httpx.AsyncClient(follow_redirects=True) as client:
                resp = await client.get(
                    self.url, headers={"User-Agent": "Mozilla/5.0"}, timeout=20.0
                )
                resp.raise_for_status()
                raw_html = resp.text

        parsed = parse_portal_html(
            raw_html,
            base_url=self.url,
            source_type=self.source_type,
            default_country=self.default_country,
        )
        if parsed and self._client is not None:
            return parsed
        if parsed:
            return await self._enrich_details(parsed)

        # Fallback to Playwright for JS-rendered portals (e.g. Technopark Inertia / Cyberpark AJAX)
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.goto(self.url, wait_until="networkidle", timeout=25000)
                rendered_html = await page.content()
                pw_parsed = parse_portal_html(
                    rendered_html,
                    base_url=self.url,
                    source_type=self.source_type,
                    default_country=self.default_country,
                )
                return await self._enrich_details(pw_parsed) if pw_parsed else []
            finally:
                await browser.close()

    async def _enrich_details(self, jobs: list[NormalizedJob]) -> list[NormalizedJob]:
        async def _fetch_one(client: httpx.AsyncClient, job: NormalizedJob) -> NormalizedJob:
            if len(job.description) > 250 and job.apply_email:
                return job
            try:
                resp = await client.get(
                    job.url, headers={"User-Agent": "Mozilla/5.0"}, timeout=12.0
                )
                if resp.status_code == 200:
                    return _enrich_job_from_detail_html(job, resp.text)
            except httpx.HTTPError:
                pass
            return job

        async with httpx.AsyncClient(follow_redirects=True) as client:
            head = await asyncio.gather(*(_fetch_one(client, job) for job in jobs[:15]))
        return list(head) + jobs[15:]
