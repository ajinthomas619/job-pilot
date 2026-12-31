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
        "jobs @ infopark",
        "job detail",
        "job details",
        "next",
        "previous",
        "prev",
        "first",
        "last",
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
            for kw in (
                "/job/",
                "/jobs/",
                "/job-details/",
                "/career/",
                "/careers/",
                "/opening/",
                "/position/",
                "companies-job",
            )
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
                "?page=",
                "#",
            )
        ):
            continue

        full_url = urljoin(base_url, href.strip())
        parsed_url = urlparse(full_url)
        if full_url in seen_urls or full_url.rstrip("/") == base_url.rstrip("/"):
            continue
        if parsed_url.path.strip("/").lower() in ("companies-job", "job-search"):
            continue
        if is_blocked_domain(full_url):
            continue

        raw_title = _clean_text(anchor_body).lstrip("-> ").strip()[:200]
        if raw_title.isdigit():
            continue
        parsed_path = parsed_url.path.strip("/").split("/")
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


def _extract_inertia_job_listing(detail_html: str) -> dict[str, object] | None:
    match = re.search(r'data-page=["\']([^"\']+)["\']', detail_html)
    if not match:
        return None
    try:
        payload = json.loads(html.unescape(match.group(1)))
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    props = payload.get("props")
    if not isinstance(props, dict):
        return None
    listing = props.get("jobListing")
    return listing if isinstance(listing, dict) else None


def _enrich_job_from_detail_html(job: NormalizedJob, detail_html: str) -> NormalizedJob:
    """Extract rich title, company, description, and direct apply email from a job detail page."""
    inertia_listing = _extract_inertia_job_listing(detail_html)
    if inertia_listing is not None:
        title = str(inertia_listing.get("job_title") or job.title).strip()
        company_obj = inertia_listing.get("company")
        company = (
            str(company_obj.get("company") or job.company).strip()
            if isinstance(company_obj, dict)
            else job.company
        )
        raw_contact = str(inertia_listing.get("contact_email") or "").strip()
        apply_email = (
            raw_contact
            if raw_contact
            and raw_contact.lower() not in _PORTAL_GENERIC_EMAILS
            and not raw_contact.lower().startswith(("noreply@", "no-reply@"))
            else job.apply_email
        )
        desc_parts = [
            str(inertia_listing.get("job_description_content") or "").strip()
            or _clean_text(str(inertia_listing.get("job_description") or "")),
            str(inertia_listing.get("preferred_skills_content") or "").strip()
            or _clean_text(str(inertia_listing.get("preferred_skills") or "")),
        ]
        description = "\n\n".join(part for part in desc_parts if part)[:3500] or job.description
        apply_method = resolve_apply_method(
            job_url=job.url,
            apply_url=job.apply_url,
            apply_email=apply_email,
        )
        return job.model_copy(
            update={
                "title": title[:300],
                "company": company[:200],
                "description": description,
                "apply_email": apply_email,
                "apply_method": apply_method,
            }
        )

    cleaned_body = _SCRIPT_STYLE_RE.sub(" ", _COMMENT_RE.sub(" ", detail_html))
    apply_box_match = re.search(
        r'<div[^>]+class=["\'][^"\']*apply-box[^"\']*["\'][^>]*>(.*?)</div>\s*</div>\s*</div>',
        cleaned_body,
        re.DOTALL | re.IGNORECASE,
    )
    job_desc_match = re.search(
        r'<div[^>]+class=["\'][^"\']*job-description[^"\']*["\'][^>]*>(.*?)</div>',
        cleaned_body,
        re.DOTALL | re.IGNORECASE,
    )
    if apply_box_match:
        main_text = _clean_text(apply_box_match.group(1))
    elif job_desc_match:
        main_text = _clean_text(job_desc_match.group(1))
    else:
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

    async def _fetch_technopark_api(self, max_pages: int = 5) -> list[NormalizedJob]:
        jobs: list[NormalizedJob] = []
        seen_ids: set[str] = set()
        async with httpx.AsyncClient(follow_redirects=True) as client:
            for page_num in range(1, max_pages + 1):
                resp = await client.get(
                    f"https://technopark.in/api/paginated-jobs?page={page_num}&search=&type=",
                    headers={"User-Agent": "Mozilla/5.0"},
                    timeout=20.0,
                )
                if resp.status_code != 200:
                    break
                data = resp.json()
                items = data.get("data", []) if isinstance(data, dict) else []
                if not items:
                    break
                for item in items:
                    job_id = str(item.get("id") or "").strip()
                    title = str(item.get("job_title") or "").strip()
                    if not job_id or not title or job_id in seen_ids:
                        continue
                    seen_ids.add(job_id)
                    company_obj = item.get("company")
                    company = (
                        str(company_obj.get("company") or "Technopark").strip()
                        if isinstance(company_obj, dict)
                        else "Technopark"
                    )
                    detail_url = f"https://technopark.in/job-details/{job_id}"
                    ext_id = hashlib.sha256(detail_url.encode()).hexdigest()[:24]
                    jobs.append(
                        NormalizedJob(
                            source=self.source_type,
                            external_id=ext_id,
                            title=title[:300],
                            company=company[:200],
                            location=self.default_country or "India",
                            remote_type=(
                                RemoteType.REMOTE
                                if "remote" in title.lower()
                                else RemoteType.UNKNOWN
                            ),
                            country=self.default_country,
                            url=detail_url,
                            apply_url=detail_url,
                            apply_method=resolve_apply_method(
                                job_url=detail_url, apply_url=detail_url
                            ),
                            description=title,
                            raw_metadata={"portal_url": self.url, "technopark_id": job_id},
                        )
                    )
                last_page = int(data.get("last_page") or page_num)
                if page_num >= last_page:
                    break
        return await self._enrich_details(jobs) if jobs else []

    async def _fetch_json_portal(self) -> list[NormalizedJob] | None:
        lower_url = self.url.lower()
        if "landing.jobs/api/v1/jobs" in lower_url:
            async with httpx.AsyncClient(follow_redirects=True) as client:
                resp = await client.get(
                    self.url, headers={"User-Agent": "Mozilla/5.0"}, timeout=20.0
                )
                resp.raise_for_status()
                items = resp.json()
            if not isinstance(items, list):
                return []
            jobs: list[NormalizedJob] = []
            for item in items[:30]:
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or "").strip()
                job_url = str(item.get("url") or "").strip()
                if not title or not job_url or is_blocked_domain(job_url):
                    continue
                raw_desc = " ".join(
                    str(item.get(k) or "")
                    for k in ("role_description", "main_requirements", "nice_to_have")
                )
                description = _clean_text(raw_desc) or title
                locations = item.get("locations") or []
                loc_str = (
                    ", ".join(str(loc.get("city") or loc.get("country") or "") for loc in locations if isinstance(loc, dict))
                    if isinstance(locations, list)
                    else ""
                ).strip(", ") or (self.default_country or "Europe")
                is_remote = bool(item.get("remote")) or "remote" in f"{title} {description}".lower()
                ext_id = hashlib.sha256(job_url.encode()).hexdigest()[:24]
                jobs.append(
                    NormalizedJob(
                        source=self.source_type,
                        external_id=ext_id,
                        title=title[:300],
                        company=str(item.get("company_name") or "Landing.jobs")[:200],
                        location=loc_str[:200],
                        remote_type=RemoteType.REMOTE if is_remote else RemoteType.UNKNOWN,
                        country=self.default_country or "Europe",
                        url=job_url,
                        apply_url=job_url,
                        apply_method=resolve_apply_method(job_url=job_url, apply_url=job_url),
                        description=description[:3500],
                        raw_metadata={"portal_url": self.url},
                    )
                )
            return jobs

        if "api.mycareersfuture.gov.sg" in lower_url:
            async with httpx.AsyncClient(follow_redirects=True) as client:
                resp = await client.get(
                    self.url, headers={"User-Agent": "Mozilla/5.0"}, timeout=20.0
                )
                resp.raise_for_status()
                payload = resp.json()
            results = payload.get("results", []) if isinstance(payload, dict) else []
            sg_jobs: list[NormalizedJob] = []
            for item in results[:30]:
                if not isinstance(item, dict):
                    continue
                uuid_val = str(item.get("uuid") or "").strip()
                title = str(item.get("title") or "").strip()
                if not uuid_val or not title:
                    continue
                meta = item.get("metadata")
                job_url = (
                    str(meta.get("jobPostUrl") or "")
                    if isinstance(meta, dict)
                    else ""
                ).strip() or f"https://www.mycareersfuture.gov.sg/job/{uuid_val}"
                if is_blocked_domain(job_url):
                    continue
                co = item.get("postedCompany")
                company = (
                    str(co.get("name") or "Singapore Employer")
                    if isinstance(co, dict)
                    else "Singapore Employer"
                )
                description = _clean_text(str(item.get("description") or "")) or title
                ext_id = hashlib.sha256(job_url.encode()).hexdigest()[:24]
                sg_jobs.append(
                    NormalizedJob(
                        source=self.source_type,
                        external_id=ext_id,
                        title=title[:300],
                        company=company[:200],
                        location="Singapore",
                        remote_type=(
                            RemoteType.REMOTE
                            if "remote" in f"{title} {description}".lower()
                            else RemoteType.UNKNOWN
                        ),
                        country="Singapore",
                        url=job_url,
                        apply_url=job_url,
                        apply_method=resolve_apply_method(job_url=job_url, apply_url=job_url),
                        description=description[:3500],
                        raw_metadata={"portal_url": self.url},
                    )
                )
            return sg_jobs

        return None

    async def _fetch_cyberpark_api(self) -> list[NormalizedJob]:
        api_url = "https://cyberparks.in/wp-json/wp/v2/job-listings?per_page=50"
        async with httpx.AsyncClient(follow_redirects=True) as client:
            resp = await client.get(
                api_url, headers={"User-Agent": "Mozilla/5.0"}, timeout=20.0
            )
            if resp.status_code != 200:
                return []
            items = resp.json()
        if not isinstance(items, list):
            return []

        jobs: list[NormalizedJob] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            title_obj = item.get("title")
            raw_title = (
                str(title_obj.get("rendered") or "")
                if isinstance(title_obj, dict)
                else str(title_obj or "")
            )
            title = _clean_text(raw_title)
            job_url = str(item.get("link") or "").strip()
            if not title or not job_url or is_blocked_domain(job_url):
                continue

            raw_meta = item.get("meta")
            meta = raw_meta if isinstance(raw_meta, dict) else {}
            company = str(meta.get("_company_name") or "Cyberpark Kozhikode").strip()
            location = str(meta.get("_job_location") or "Calicut, Kerala, India").strip()
            raw_app = str(meta.get("_application") or "").strip()
            content_obj = item.get("content")
            raw_content = (
                str(content_obj.get("rendered") or "")
                if isinstance(content_obj, dict)
                else ""
            )
            description = _clean_text(raw_content) or title

            apply_email: str | None = None
            apply_url: str = job_url
            if _EMAIL_RE.fullmatch(raw_app):
                apply_email = raw_app
            elif raw_app.startswith(("http://", "https://")) and not is_blocked_domain(raw_app):
                apply_url = raw_app
            else:
                found_emails = [
                    em
                    for em in _EMAIL_RE.findall(description)
                    if em.lower() not in _PORTAL_GENERIC_EMAILS
                ]
                apply_email = found_emails[0] if found_emails else None

            ext_id = hashlib.sha256(job_url.encode()).hexdigest()[:24]
            jobs.append(
                NormalizedJob(
                    source=self.source_type,
                    external_id=ext_id,
                    title=title[:300],
                    company=company[:200],
                    location=location[:200],
                    remote_type=(
                        RemoteType.REMOTE
                        if "remote" in f"{title} {description}".lower()
                        else RemoteType.UNKNOWN
                    ),
                    country=self.default_country or "India",
                    url=job_url,
                    apply_url=apply_url,
                    apply_email=apply_email,
                    apply_method=resolve_apply_method(
                        job_url=job_url, apply_url=apply_url, apply_email=apply_email
                    ),
                    description=description[:3500],
                    raw_metadata={"portal_url": self.url},
                )
            )
        return jobs

    async def fetch_jobs(self) -> list[NormalizedJob]:
        if is_blocked_domain(self.url):
            return []

        if self._client is None and "cyberparks.in" in self.url.lower():
            cp_jobs = await self._fetch_cyberpark_api()
            if cp_jobs:
                return cp_jobs

        if self._client is None:
            json_jobs = await self._fetch_json_portal()
            if json_jobs is not None:
                return json_jobs

        if self._client is None and "technopark.in" in self.url.lower():
            tp_jobs = await self._fetch_technopark_api()
            if tp_jobs:
                return tp_jobs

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
        semaphore = asyncio.Semaphore(8)

        async def _fetch_one(client: httpx.AsyncClient, job: NormalizedJob) -> NormalizedJob:
            if len(job.description) > 250 and job.apply_email:
                return job
            async with semaphore:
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
            enriched = await asyncio.gather(*(_fetch_one(client, job) for job in jobs))
        return list(enriched)
