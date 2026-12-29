import html
import re
from typing import Any

import httpx

from app.schemas.common import JobSourceType, RemoteType
from app.services.safety import resolve_apply_method
from app.sources.base import NormalizedJob, fetch_json

_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html(raw: str) -> str:
    return _TAG_RE.sub(" ", html.unescape(raw)).strip()


class RemotiveSource:
    source_type = JobSourceType.REMOTIVE

    def __init__(
        self,
        search: str | None = None,
        limit: int = 20,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.search = search
        self.limit = limit
        self._client = client

    async def fetch_jobs(self) -> list[NormalizedJob]:
        params: dict[str, str | int] = {"limit": self.limit}
        if self.search:
            params["search"] = self.search

        url = "https://remotive.com/api/remote-jobs"
        payload: dict[str, Any] = await fetch_json(url, params=params, client=self._client)

        jobs: list[NormalizedJob] = []
        raw_jobs = payload.get("jobs", [])
        if not isinstance(raw_jobs, list):
            return jobs

        for item in raw_jobs[: self.limit]:
            if not isinstance(item, dict):
                continue
            ext_id = str(item.get("id", ""))
            title = str(item.get("title", "")).strip()
            company = str(item.get("company_name", "")).strip() or "Unknown"
            job_url = str(item.get("url", "")).strip()
            if not ext_id or not title or not job_url:
                continue

            location = str(item.get("candidate_required_location", "Worldwide")).strip()
            description = _strip_html(str(item.get("description", "")))
            apply_method = resolve_apply_method(job_url=job_url, apply_url=job_url)

            jobs.append(
                NormalizedJob(
                    source=JobSourceType.REMOTIVE,
                    external_id=ext_id,
                    title=title,
                    company=company,
                    location=location or "Worldwide",
                    remote_type=RemoteType.REMOTE,
                    country=location or None,
                    url=job_url,
                    apply_url=job_url,
                    apply_method=apply_method,
                    description=description,
                    raw_metadata={"category": item.get("category", "")},
                )
            )
        return jobs
