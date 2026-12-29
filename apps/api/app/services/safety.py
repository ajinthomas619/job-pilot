from urllib.parse import urlparse

from app.schemas.common import ApplyMethod

BLOCKED_SCRAPE_DOMAINS: tuple[str, ...] = (
    "linkedin.com",
    "naukri.com",
    "naukrigulf.com",
    "indeed.com",
    "wellfound.com",
    "angel.co",
)

SCAM_PHRASES: tuple[str, ...] = (
    "wire transfer",
    "western union",
    "registration fee",
    "training fee",
    "pay a fee",
    "upfront payment",
    "telegram only",
    "whatsapp only",
    "send bank details",
    "cryptocurrency payment required",
)


def _extract_host(url: str | None) -> str:
    if not url:
        return ""
    parsed = urlparse(url.strip())
    return (parsed.hostname or "").lower()


def is_blocked_domain(url: str | None) -> bool:
    host = _extract_host(url)
    if not host:
        return False
    return any(host == domain or host.endswith(f".{domain}") for domain in BLOCKED_SCRAPE_DOMAINS)


def resolve_apply_method(
    job_url: str,
    apply_url: str | None = None,
    apply_email: str | None = None,
) -> ApplyMethod:
    """Choose the apply method while enforcing the blocked-domain safety rule."""
    if apply_email:
        return ApplyMethod.AUTO_EMAIL

    target_url = apply_url or job_url
    if is_blocked_domain(target_url):
        return ApplyMethod.MANUAL

    host = _extract_host(target_url)
    if "docs.google.com" in host and "/forms" in target_url:
        return ApplyMethod.GOOGLE_FORM

    if (
        "greenhouse.io" in host
        or "lever.co" in host
        or "ashbyhq.com" in host
        or "myworkdayjobs.com" in host
    ):
        return ApplyMethod.CAREER_FORM

    if apply_url and not is_blocked_domain(apply_url):
        return ApplyMethod.CAREER_FORM

    return ApplyMethod.MANUAL


def detect_scam_flags(title: str, company: str, description: str) -> list[str]:
    """Return scam indicator flags found in untrusted job text."""
    combined = f"{title}\n{company}\n{description}".lower()
    flags: list[str] = []
    for phrase in SCAM_PHRASES:
        if phrase in combined:
            flags.append(f"suspicious_phrase:{phrase}")
    return flags
