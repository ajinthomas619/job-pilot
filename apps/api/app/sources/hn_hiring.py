import html
import re
from typing import Any

import httpx

from app.core.constants import HN_ALGOLIA_ITEM_URL, HN_ALGOLIA_SEARCH_URL
from app.schemas.common import JobSourceType, RemoteType
from app.services.safety import is_blocked_domain, resolve_apply_method
from app.sources.base import NormalizedJob, fetch_json

_TAG_RE = re.compile(r"<[^>]+>")
_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
_URL_RE = re.compile(r"https?://[^\s<>\"')]+")


class HackerNewsHiringSource:
    """Y Combinator Hacker News 'Ask HN: Who is hiring?' via Algolia API."""

    source_type = JobSourceType.HN_HIRING

    def __init__(self, limit: int = 25, client: httpx.AsyncClient | None = None) -> None:
        self.limit = limit
        self._client = client

    async def fetch_jobs(self) -> list[NormalizedJob]:
        search_payload: dict[str, Any] = await fetch_json(
            HN_ALGOLIA_SEARCH_URL, client=self._client
        )
        hits = search_payload.get("hits", [])
        if not isinstance(hits, list) or not hits:
            return []
        story_id = hits[0].get("objectID")
        if not story_id:
            return []

        thread_payload: dict[str, Any] = await fetch_json(
            f"{HN_ALGOLIA_ITEM_URL}/{story_id}", client=self._client
        )
        children = thread_payload.get("children", [])
        if not isinstance(children, list):
            return []

        jobs: list[NormalizedJob] = []
        for comment in children:
            if not isinstance(comment, dict):
                continue
            raw_text = str(comment.get("text") or "")
            if not raw_text:
                continue
            clean = _TAG_RE.sub(" ", html.unescape(raw_text)).strip()
            if len(clean) < 40:
                continue

            comment_id = str(comment.get("id", "")).strip()
            header_line = clean.splitlines()[0][:180]
            parts = [p.strip() for p in header_line.split("|") if p.strip()]
            company = parts[0][:120] if parts else "YC / HN Startup"
            title = parts[1][:200] if len(parts) > 1 else header_line[:120]
            location = parts[2][:120] if len(parts) > 2 else "Global / Remote"

            emails = _EMAIL_RE.findall(clean)
            apply_email = emails[0] if emails else None
            urls = [u for u in _URL_RE.findall(clean) if not is_blocked_domain(u)]
            hn_url = f"https://news.ycombinator.com/item?id={comment_id}"
            apply_url = urls[0] if urls else hn_url

            jobs.append(
                NormalizedJob(
                    source=JobSourceType.HN_HIRING,
                    external_id=comment_id,
                    title=title,
                    company=company,
                    location=location,
                    remote_type=(
                        RemoteType.REMOTE if "remote" in clean.lower() else RemoteType.UNKNOWN
                    ),
                    url=hn_url,
                    apply_url=apply_url,
                    apply_email=apply_email,
                    apply_method=resolve_apply_method(
                        job_url=hn_url, apply_url=apply_url, apply_email=apply_email
                    ),
                    description=clean,
                    raw_metadata={"hn_story_id": str(story_id)},
                )
            )
            if len(jobs) >= self.limit:
                break
        return jobs
