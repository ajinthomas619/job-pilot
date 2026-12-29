import hashlib
import html
import re
from typing import Any

import httpx

from app.core.constants import WORKING_NOMADS_API_URL
from app.schemas.common import JobSourceType, RemoteType
from app.services.safety import resolve_apply_method
from app.sources.base import NormalizedJob, fetch_json

_TAG_RE = re.compile(r"<[^>]+>")


class WorkingNomadsSource:
    """Public Working Nomads remote jobs JSON API."""

    source_type = JobSourceType.WORKING_NOMADS

    def __init__(self, limit: int = 25, client: httpx.AsyncClient | None = None) -> None:
        self.limit = limit
        self._client = client

    async def fetch_jobs(self) -> list[NormalizedJob]:
        payload: list[Any] = await fetch_json(WORKING_NOMADS_API_URL, client=self._client)
        if not isinstance(payload, list):
            return []

        jobs: list[NormalizedJob] = []
        for item in payload[: self.limit]:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title", "")).strip()
            company = str(item.get("company_name", "Unknown")).strip()
            job_url = str(item.get("url", "")).strip()
            if not title or not job_url:
                continue
            location = str(item.get("location", "Worldwide")).strip() or "Worldwide"
            raw_desc = str(item.get("description", ""))
            description = _TAG_RE.sub(" ", html.unescape(raw_desc)).strip()
            ext_id = hashlib.sha256(job_url.encode()).hexdigest()[:24]

            jobs.append(
                NormalizedJob(
                    source=JobSourceType.WORKING_NOMADS,
                    external_id=ext_id,
                    title=title,
                    company=company,
                    location=location,
                    remote_type=RemoteType.REMOTE,
                    country=location[:100],
                    url=job_url,
                    apply_url=job_url,
                    apply_method=resolve_apply_method(job_url=job_url, apply_url=job_url),
                    description=description,
                    raw_metadata={"category": item.get("category_name", "")},
                )
            )
        return jobs
