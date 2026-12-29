import html
import re
from typing import Any

import httpx

from app.schemas.common import JobSourceType, RemoteType
from app.services.safety import resolve_apply_method
from app.sources.base import NormalizedJob, fetch_json

_TAG_RE = re.compile(r"<[^>]+>")


class ArbeitnowSource:
    """Public global/remote job board JSON API."""

    source_type = JobSourceType.ARBEITNOW

    def __init__(self, limit: int = 25, client: httpx.AsyncClient | None = None) -> None:
        self.limit = limit
        self._client = client

    async def fetch_jobs(self) -> list[NormalizedJob]:
        payload: dict[str, Any] = await fetch_json(
            "https://www.arbeitnow.com/api/job-board-api",
            client=self._client,
        )
        raw_jobs = payload.get("data", [])
        if not isinstance(raw_jobs, list):
            return []

        jobs: list[NormalizedJob] = []
        for item in raw_jobs[: self.limit]:
            if not isinstance(item, dict):
                continue
            slug = str(item.get("slug", "")).strip()
            title = str(item.get("title", "")).strip()
            company = str(item.get("company_name", "Unknown")).strip()
            job_url = str(item.get("url", "")).strip()
            if not slug or not title or not job_url:
                continue
            location = str(item.get("location", "Remote")).strip() or "Remote"
            is_remote = bool(item.get("remote", False)) or "remote" in location.lower()
            raw_desc = str(item.get("description", ""))
            description = _TAG_RE.sub(" ", html.unescape(raw_desc)).strip()
            jobs.append(
                NormalizedJob(
                    source=JobSourceType.ARBEITNOW,
                    external_id=slug,
                    title=title,
                    company=company,
                    location=location,
                    remote_type=RemoteType.REMOTE if is_remote else RemoteType.ONSITE,
                    url=job_url,
                    apply_url=job_url,
                    apply_method=resolve_apply_method(job_url=job_url, apply_url=job_url),
                    description=description,
                    raw_metadata={"tags": item.get("tags", [])},
                )
            )
        return jobs
