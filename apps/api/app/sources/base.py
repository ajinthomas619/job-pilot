from typing import Any, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import ApplyMethod, JobSourceType, RemoteType


class NormalizedJob(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: JobSourceType
    external_id: str
    title: str
    company: str
    location: str = "Remote"
    remote_type: RemoteType = RemoteType.UNKNOWN
    country: str | None = None
    url: str
    apply_url: str | None = None
    apply_email: str | None = None
    apply_method: ApplyMethod = ApplyMethod.MANUAL
    description: str = ""
    salary_min: int | None = None
    salary_max: int | None = None
    salary_currency: str | None = None
    raw_metadata: dict[str, Any] = Field(default_factory=dict)


class JobSource(Protocol):
    source_type: JobSourceType

    async def fetch_jobs(self) -> list[NormalizedJob]: ...


async def fetch_json(
    url: str,
    params: dict[str, str | int] | None = None,
    client: httpx.AsyncClient | None = None,
) -> Any:
    """Shared async JSON fetcher for JobSource adapters."""
    if client is not None:
        response = await client.get(url, params=params, timeout=20.0)
        response.raise_for_status()
        return response.json()

    async with httpx.AsyncClient() as owned_client:
        response = await owned_client.get(url, params=params, timeout=20.0)
        response.raise_for_status()
        return response.json()
