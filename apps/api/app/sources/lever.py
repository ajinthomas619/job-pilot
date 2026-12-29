from typing import Any

import httpx

from app.schemas.common import JobSourceType, RemoteType
from app.services.safety import resolve_apply_method
from app.sources.base import NormalizedJob, fetch_json


class LeverSource:
    source_type = JobSourceType.LEVER

    def __init__(self, site: str, client: httpx.AsyncClient | None = None) -> None:
        self.site = site.strip()
        self._client = client

    async def fetch_jobs(self) -> list[NormalizedJob]:
        url = f"https://api.lever.co/v0/postings/{self.site}?mode=json"
        payload: list[Any] = await fetch_json(url, client=self._client)

        jobs: list[NormalizedJob] = []
        if not isinstance(payload, list):
            return jobs

        for item in payload:
            if not isinstance(item, dict):
                continue
            ext_id = str(item.get("id", "")).strip()
            title = str(item.get("text", "")).strip()
            job_url = str(item.get("hostedUrl", "")).strip()
            if not ext_id or not title or not job_url:
                continue
            cats = item.get("categories")
            location = (
                str(cats.get("location", "Remote")) if isinstance(cats, dict) else "Remote"
            )
            workplace = str(item.get("workplaceType", "")).lower()
            remote_type = (
                RemoteType.REMOTE
                if "remote" in workplace or "remote" in location.lower()
                else RemoteType.HYBRID
                if "hybrid" in workplace
                else RemoteType.ONSITE
            )
            apply_url = str(item.get("applyUrl", "")).strip() or job_url
            description = str(item.get("descriptionPlain", "")).strip()

            jobs.append(
                NormalizedJob(
                    source=JobSourceType.LEVER,
                    external_id=f"{self.site}:{ext_id}",
                    title=title,
                    company=self.site,
                    location=location,
                    remote_type=remote_type,
                    url=job_url,
                    apply_url=apply_url,
                    apply_method=resolve_apply_method(job_url=job_url, apply_url=apply_url),
                    description=description,
                    raw_metadata={"site": self.site},
                )
            )
        return jobs
