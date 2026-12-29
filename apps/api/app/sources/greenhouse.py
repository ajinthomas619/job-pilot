import html
import re
from typing import Any

import httpx

from app.schemas.common import JobSourceType, RemoteType
from app.services.safety import resolve_apply_method
from app.sources.base import NormalizedJob, fetch_json

_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html(raw: str) -> str:
    unescaped = html.unescape(raw)
    return _TAG_RE.sub(" ", unescaped).strip()


def _infer_remote_type(location: str) -> RemoteType:
    lower = location.lower()
    if "remote" in lower:
        return RemoteType.REMOTE
    if "hybrid" in lower:
        return RemoteType.HYBRID
    if location.strip():
        return RemoteType.ONSITE
    return RemoteType.UNKNOWN


class GreenhouseSource:
    source_type = JobSourceType.GREENHOUSE

    def __init__(self, board_token: str, client: httpx.AsyncClient | None = None) -> None:
        self.board_token = board_token.strip()
        self._client = client

    async def fetch_jobs(self) -> list[NormalizedJob]:
        url = f"https://boards-api.greenhouse.io/v1/boards/{self.board_token}/jobs?content=true"
        payload: dict[str, Any] = await fetch_json(url, client=self._client)

        jobs: list[NormalizedJob] = []
        raw_jobs = payload.get("jobs", [])
        if not isinstance(raw_jobs, list):
            return jobs

        for item in raw_jobs:
            if not isinstance(item, dict):
                continue
            ext_id = str(item.get("id", ""))
            title = str(item.get("title", "")).strip()
            job_url = str(item.get("absolute_url", "")).strip()
            if not ext_id or not title or not job_url:
                continue
            loc_obj = item.get("location")
            location = (
                str(loc_obj.get("name", "Remote"))
                if isinstance(loc_obj, dict)
                else "Remote"
            )
            description = _strip_html(str(item.get("content", "")))
            apply_method = resolve_apply_method(job_url=job_url, apply_url=job_url)

            jobs.append(
                NormalizedJob(
                    source=JobSourceType.GREENHOUSE,
                    external_id=f"{self.board_token}:{ext_id}",
                    title=title,
                    company=self.board_token,
                    location=location,
                    remote_type=_infer_remote_type(location),
                    url=job_url,
                    apply_url=job_url,
                    apply_method=apply_method,
                    description=description,
                    raw_metadata={"board_token": self.board_token},
                )
            )
        return jobs
