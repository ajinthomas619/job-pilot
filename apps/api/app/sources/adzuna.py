from typing import Any

import httpx

from app.core.config import get_settings
from app.schemas.common import JobSourceType, RemoteType
from app.services.safety import resolve_apply_method
from app.sources.base import NormalizedJob, fetch_json


class AdzunaSource:
    source_type = JobSourceType.ADZUNA

    def __init__(
        self,
        country: str = "us",
        query: str = "software engineer",
        results_per_page: int = 20,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.country = country.strip().lower()
        self.query = query.strip()
        self.results_per_page = results_per_page
        self._client = client

    async def fetch_jobs(self) -> list[NormalizedJob]:
        settings = get_settings()
        if not settings.adzuna_app_id or not settings.adzuna_app_key:
            return []

        url = f"https://api.adzuna.com/v1/api/jobs/{self.country}/search/1"
        params: dict[str, str | int] = {
            "app_id": settings.adzuna_app_id,
            "app_key": settings.adzuna_app_key,
            "what": self.query,
            "results_per_page": self.results_per_page,
        }
        payload: dict[str, Any] = await fetch_json(url, params=params, client=self._client)

        jobs: list[NormalizedJob] = []
        results = payload.get("results", [])
        if not isinstance(results, list):
            return jobs

        for item in results:
            if not isinstance(item, dict):
                continue
            ext_id = str(item.get("id", "")).strip()
            title = str(item.get("title", "")).strip()
            job_url = str(item.get("redirect_url", "")).strip()
            if not ext_id or not title or not job_url:
                continue
            comp_obj = item.get("company")
            company = (
                str(comp_obj.get("display_name", "Unknown"))
                if isinstance(comp_obj, dict)
                else "Unknown"
            )
            loc_obj = item.get("location")
            location = (
                str(loc_obj.get("display_name", self.country.upper()))
                if isinstance(loc_obj, dict)
                else self.country.upper()
            )
            description = str(item.get("description", "")).strip()
            sal_min = item.get("salary_min")
            sal_max = item.get("salary_max")

            jobs.append(
                NormalizedJob(
                    source=JobSourceType.ADZUNA,
                    external_id=f"{self.country}:{ext_id}",
                    title=title,
                    company=company,
                    location=location,
                    remote_type=RemoteType.REMOTE
                    if "remote" in f"{title} {location}".lower()
                    else RemoteType.UNKNOWN,
                    country=self.country.upper(),
                    url=job_url,
                    apply_url=job_url,
                    apply_method=resolve_apply_method(job_url=job_url, apply_url=job_url),
                    description=description,
                    salary_min=int(sal_min) if isinstance(sal_min, (int, float)) else None,
                    salary_max=int(sal_max) if isinstance(sal_max, (int, float)) else None,
                    raw_metadata={"country": self.country},
                )
            )
        return jobs
