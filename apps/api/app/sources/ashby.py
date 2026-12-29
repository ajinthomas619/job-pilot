from typing import Any

import httpx

from app.schemas.common import JobSourceType, RemoteType
from app.services.safety import resolve_apply_method
from app.sources.base import NormalizedJob, fetch_json


class AshbySource:
    source_type = JobSourceType.ASHBY

    def __init__(self, board_name: str, client: httpx.AsyncClient | None = None) -> None:
        self.board_name = board_name.strip()
        self._client = client

    async def fetch_jobs(self) -> list[NormalizedJob]:
        url = f"https://api.ashbyhq.com/posting-api/job-board/{self.board_name}"
        payload: dict[str, Any] = await fetch_json(url, client=self._client)

        jobs: list[NormalizedJob] = []
        raw_jobs = payload.get("jobs", [])
        if not isinstance(raw_jobs, list):
            return jobs

        for item in raw_jobs:
            if not isinstance(item, dict):
                continue
            ext_id = str(item.get("id", "")).strip()
            title = str(item.get("title", "")).strip()
            job_url = str(item.get("jobUrl", "")).strip()
            if not ext_id or not title or not job_url:
                continue
            location = str(item.get("location", "Remote")).strip()
            is_remote = bool(item.get("isRemote", False)) or "remote" in location.lower()
            apply_url = str(item.get("applyUrl", "")).strip() or job_url
            description = str(item.get("descriptionPlain", "")).strip()

            jobs.append(
                NormalizedJob(
                    source=JobSourceType.ASHBY,
                    external_id=f"{self.board_name}:{ext_id}",
                    title=title,
                    company=self.board_name,
                    location=location or "Remote",
                    remote_type=RemoteType.REMOTE if is_remote else RemoteType.ONSITE,
                    url=job_url,
                    apply_url=apply_url,
                    apply_method=resolve_apply_method(job_url=job_url, apply_url=apply_url),
                    description=description,
                    raw_metadata={"board_name": self.board_name},
                )
            )
        return jobs
