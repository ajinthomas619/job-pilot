from typing import Any

import httpx

from app.core.constants import FREELANCER_API_URL
from app.schemas.common import ApplyMethod, JobSourceType, RemoteType
from app.sources.base import NormalizedJob, fetch_json


class FreelancerSource:
    """Public Freelancer.com active projects API (free, no auth required for active search)."""

    source_type = JobSourceType.FREELANCER

    def __init__(
        self,
        query: str | None = None,
        limit: int = 20,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.query = query.strip() if query else None
        self.limit = limit
        self._client = client

    async def fetch_jobs(self) -> list[NormalizedJob]:
        params: dict[str, str | int] = {"limit": self.limit, "compact": "true"}
        if self.query and self.query != "global":
            params["query"] = self.query

        payload: dict[str, Any] = await fetch_json(
            FREELANCER_API_URL, params=params, client=self._client
        )
        result = payload.get("result", {})
        projects = result.get("projects", []) if isinstance(result, dict) else []
        if not isinstance(projects, list):
            return []

        jobs: list[NormalizedJob] = []
        for item in projects[: self.limit]:
            if not isinstance(item, dict):
                continue
            ext_id = str(item.get("id", "")).strip()
            title = str(item.get("title", "")).strip()
            seo_url = str(item.get("seo_url", "")).strip()
            if not ext_id or not title:
                continue
            job_url = (
                f"https://www.freelancer.com/projects/{seo_url}"
                if seo_url
                else f"https://www.freelancer.com/projects/{ext_id}"
            )
            description = str(item.get("preview_description", "")).strip()
            budget = item.get("budget")
            sal_min = budget.get("minimum") if isinstance(budget, dict) else None
            sal_max = budget.get("maximum") if isinstance(budget, dict) else None
            currency_obj = item.get("currency")
            currency = (
                str(currency_obj.get("code", "USD"))
                if isinstance(currency_obj, dict)
                else "USD"
            )

            jobs.append(
                NormalizedJob(
                    source=JobSourceType.FREELANCER,
                    external_id=ext_id,
                    title=title,
                    company="Freelancer.com Client",
                    location="Worldwide (Remote)",
                    remote_type=RemoteType.REMOTE,
                    country="Worldwide",
                    url=job_url,
                    apply_url=job_url,
                    apply_method=ApplyMethod.MANUAL,
                    description=description,
                    salary_min=int(sal_min) if isinstance(sal_min, (int, float)) else None,
                    salary_max=int(sal_max) if isinstance(sal_max, (int, float)) else None,
                    salary_currency=currency,
                    raw_metadata={"type": item.get("type", "")},
                )
            )
        return jobs
