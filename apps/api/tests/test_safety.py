from app.schemas.common import ApplyMethod
from app.services.safety import detect_scam_flags, is_blocked_domain, resolve_apply_method


def test_blocked_domains_force_manual() -> None:
    for url in [
        "https://www.linkedin.com/jobs/view/123",
        "https://www.naukri.com/job-listings-123",
        "https://www.naukrigulf.com/jobs-123",
        "https://www.indeed.com/viewjob?jk=abc",
        "https://wellfound.com/jobs/123",
    ]:
        assert is_blocked_domain(url) is True
        assert resolve_apply_method(job_url=url, apply_url=url) == ApplyMethod.MANUAL


def test_blocked_domain_with_direct_email_allows_auto_email() -> None:
    method = resolve_apply_method(
        job_url="https://www.linkedin.com/jobs/view/123",
        apply_email="hiring@example.com",
    )
    assert method == ApplyMethod.AUTO_EMAIL


def test_allowed_career_and_google_forms() -> None:
    assert (
        resolve_apply_method(
            job_url="https://boards.greenhouse.io/acme/jobs/1",
            apply_url="https://boards.greenhouse.io/acme/jobs/1",
        )
        == ApplyMethod.CAREER_FORM
    )
    assert (
        resolve_apply_method(
            job_url="https://example.com/job",
            apply_url="https://docs.google.com/forms/d/e/1FAIpQL/viewform",
        )
        == ApplyMethod.GOOGLE_FORM
    )


def test_scam_detection() -> None:
    flags = detect_scam_flags(
        title="Remote Assistant",
        company="FastCash",
        description="Please send a registration fee via wire transfer to start.",
    )
    assert "suspicious_phrase:registration fee" in flags
    assert "suspicious_phrase:wire transfer" in flags
