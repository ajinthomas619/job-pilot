import html
import re
from typing import Any

import httpx

from app.core.constants import HIMALAYAS_API_URL
from app.schemas.common import JobSourceType, RemoteType
from app.services.safety import resolve_apply_method
from app.sources.base import NormalizedJob, fetch_json

_TAG_RE = re.compile(r"<[^>]+>")


class HimalayasSource:
    """Public Himalayas remote jobs JSON API."""

    source_type = JobSourceType.HIMALAYAS

    def __init__(self, limit: int = 25, client: httpx.AsyncClient | None = None) -> None:
        self.limit = limit
        self._client = client

    async def fetch_jobs(self) -> list[NormalizedJob]:
        payload: dict[str, Any] = await fetch_json(
            HIMALAYAS_API_URL,
            params={"limit": self.limit},
            client=self._client,
        )
        raw_jobs = payload.get("jobs", [])
        if not isinstance(raw_jobs, list):
            return []

        jobs: list[NormalizedJob] = []
        for item in raw_jobs[: self.limit]:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title", "")).strip()
            company = str(item.get("companyName", "Unknown")).strip()
            job_url = str(item.get("applicationLink") or item.get("guid") or "").strip()
            ext_id = str(item.get("guid") or job_url).strip()
            if not ext_id or not title or not job_url:
                continue
            locs = item.get("locationRestrictions")
            location = (
                ", ".join(str(x) for x in locs)
                if isinstance(locs, list) and locs
                else "Worldwide"
            )
            raw_desc = str(item.get("description", ""))
            description = _TAG_RE.sub(" ", html.unescape(raw_desc)).strip()
            jobs.append(
                NormalizedJob(
                    source=JobSourceType.HIMALAYAS,
                    external_id=ext_id[:200],
                    title=title,
                    company=company,
                    location=location[:200],
                    remote_type=RemoteType.REMOTE,
                    country=location[:100],
                    url=job_url,
                    apply_url=job_url,
                    apply_method=resolve_apply_method(job_url=job_url, apply_url=job_url),
                    description=description,
                    raw_metadata={"seniority": item.get("seniority", [])},
                )
            )
        return jobs
