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


class JobicySource:
    """Global & regional remote jobs API (APAC, EMEA, Australia, NZ, Africa, Gulf, India)."""

    source_type = JobSourceType.JOBICY

    def __init__(
        self,
        geo: str | None = None,
        tag: str | None = None,
        count: int = 20,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.geo = geo.strip().lower() if geo else None
        self.tag = tag.strip().lower() if tag else None
        self.count = count
        self._client = client

    async def fetch_jobs(self) -> list[NormalizedJob]:
        params: dict[str, str | int] = {"count": self.count}
        if self.geo and self.geo != "global":
            params["geo"] = self.geo
        if self.tag:
            params["tag"] = self.tag

        payload: dict[str, Any] = await fetch_json(
            "https://jobicy.com/api/v2/remote-jobs",
            params=params,
            client=self._client,
        )
        raw_jobs = payload.get("jobs", [])
        if not isinstance(raw_jobs, list):
            return []

        jobs: list[NormalizedJob] = []
        for item in raw_jobs[: self.count]:
            if not isinstance(item, dict):
                continue
            ext_id = str(item.get("id", "")).strip()
            title = html.unescape(str(item.get("jobTitle", "")).strip())
            company = html.unescape(str(item.get("companyName", "Unknown")).strip())
            job_url = str(item.get("url", "")).strip()
            if not ext_id or not title or not job_url:
                continue
            location = str(item.get("jobGeo", "Worldwide")).strip() or "Worldwide"
            description = _strip_html(str(item.get("jobDescription", "")))
            jobs.append(
                NormalizedJob(
                    source=JobSourceType.JOBICY,
                    external_id=ext_id,
                    title=title,
                    company=company,
                    location=location,
                    remote_type=RemoteType.REMOTE,
                    country=location,
                    url=job_url,
                    apply_url=job_url,
                    apply_method=resolve_apply_method(job_url=job_url, apply_url=job_url),
                    description=description,
                    raw_metadata={"geo": self.geo or "global"},
                )
            )
        return jobs
