import hashlib
import re

from app.schemas.common import JobSourceType, RemoteType
from app.services.safety import is_blocked_domain, resolve_apply_method
from app.sources.base import NormalizedJob

_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
_URL_RE = re.compile(r"https?://[^\s<>\"')]+")


def parse_pasted_job(
    raw_text: str,
    url: str | None = None,
    title: str | None = None,
    company: str | None = None,
    source: JobSourceType = JobSourceType.PASTE,
) -> NormalizedJob:
    """Parse untrusted pasted text or link into a typed NormalizedJob."""
    clean_text = raw_text.strip()
    found_emails = _EMAIL_RE.findall(clean_text)
    found_urls = _URL_RE.findall(clean_text)

    apply_email = found_emails[0] if found_emails else None

    non_blocked_urls = [u for u in found_urls if not is_blocked_domain(u)]
    raw_url = (url or "").strip() or (found_urls[0] if found_urls else "")
    digest = hashlib.sha256(f"{raw_url}\n{clean_text[:500]}".encode()).hexdigest()[:24]
    primary_url = raw_url or f"https://manual.local/paste/{digest}"
    apply_url: str | None = None
    if non_blocked_urls:
        apply_url = non_blocked_urls[0]
    elif url and not is_blocked_domain(url):
        apply_url = url.strip()

    lines = [line.strip() for line in clean_text.splitlines() if line.strip()]
    inferred_title = (title or "").strip() or (lines[0][:120] if lines else "Pasted Job Opportunity")
    inferred_company = (company or "").strip() or "Unknown Company"

    remote_type = (
        RemoteType.REMOTE if "remote" in clean_text.lower() else RemoteType.UNKNOWN
    )

    apply_method = resolve_apply_method(
        job_url=primary_url,
        apply_url=apply_url,
        apply_email=apply_email,
    )

    return NormalizedJob(
        source=source,
        external_id=digest,
        title=inferred_title,
        company=inferred_company,
        location="Remote" if remote_type == RemoteType.REMOTE else "Unspecified",
        remote_type=remote_type,
        url=primary_url,
        apply_url=apply_url,
        apply_email=apply_email,
        apply_method=apply_method,
        description=clean_text,
        raw_metadata={"pasted": True},
    )
