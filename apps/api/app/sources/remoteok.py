import html
import re
from typing import Any

import httpx

from app.core.constants import REMOTEOK_API_URL
from app.schemas.common import JobSourceType, RemoteType
from app.services.safety import resolve_apply_method
from app.sources.base import NormalizedJob, fetch_json

_TAG_RE = re.compile(r"<[^>]+>")


class RemoteOkSource:
    """Public Remote OK JSON feed."""

    source_type = JobSourceType.REMOTEOK

    def __init__(
        self,
        tag: str | None = None,
        limit: int = 25,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.tag = tag.strip().lower() if tag else None
        self.limit = limit
        self._client = client

    async def fetch_jobs(self) -> list[NormalizedJob]:
        params: dict[str, str | int] | None = (
            {"tag": self.tag} if self.tag and self.tag != "global" else None
        )
        payload: list[Any] = await fetch_json(
            REMOTEOK_API_URL, params=params, client=self._client
        )
        if not isinstance(payload, list):
            return []

        jobs: list[NormalizedJob] = []
        for item in payload:
            if not isinstance(item, dict) or not item.get("position"):
                continue
            ext_id = str(item.get("id", "")).strip()
            title = str(item.get("position", "")).strip()
            company = str(item.get("company", "Unknown")).strip()
            job_url = str(item.get("url", "")).strip()
            if not ext_id or not title or not job_url:
                continue
            apply_url = str(item.get("apply_url", "")).strip() or job_url
            location = str(item.get("location", "Worldwide")).strip() or "Worldwide"
            raw_desc = str(item.get("description", ""))
            description = _TAG_RE.sub(" ", html.unescape(raw_desc)).strip()
            sal_min = item.get("salary_min")
            sal_max = item.get("salary_max")

            jobs.append(
                NormalizedJob(
                    source=JobSourceType.REMOTEOK,
                    external_id=ext_id,
                    title=title,
                    company=company,
                    location=location,
                    remote_type=RemoteType.REMOTE,
                    country=location,
                    url=job_url,
                    apply_url=apply_url,
                    apply_method=resolve_apply_method(job_url=job_url, apply_url=apply_url),
                    description=description,
                    salary_min=int(sal_min) if isinstance(sal_min, int) and sal_min > 0 else None,
                    salary_max=int(sal_max) if isinstance(sal_max, int) and sal_max > 0 else None,
                    raw_metadata={"tags": item.get("tags", [])},
                )
            )
            if len(jobs) >= self.limit:
                break
        return jobs
