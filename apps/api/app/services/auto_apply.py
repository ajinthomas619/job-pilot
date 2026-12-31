from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.apply.auto_email import execute_auto_email
from app.apply.base import MailSender
from app.apply.career_form import execute_career_form
from app.apply.google_form import execute_google_form
from app.core.constants import ApplicationEvent, AutoApplyReason
from app.core.storage import FileStorage
from app.models.application import Application, ApplicationLog
from app.models.job import JobPosting
from app.models.profile import Profile, ScreeningAnswer
from app.models.user import User
from app.schemas.common import ApplyMethod, LogLevel, PipelineStatus


@dataclass(frozen=True)
class AutoApplyGateDecision:
    allowed: bool
    reason: str


@dataclass
class AutoApplyContext:
    """Preloaded per-user state to evaluate auto-apply gates without N+1 queries."""

    daily_submissions: int
    submitted_urls: set[str]
    submitted_company_titles: set[tuple[str, str]]


async def _load_auto_apply_context(db: AsyncSession, user_id: str) -> AutoApplyContext:
    since = datetime.now(UTC) - timedelta(hours=24)
    submitted_rows = await db.execute(
        select(Application.submitted_at, JobPosting.url, JobPosting.company, JobPosting.title)
        .join(JobPosting, Application.job_id == JobPosting.id)
        .where(
            Application.user_id == user_id,
            Application.status == PipelineStatus.SUBMITTED.value,
        )
    )
    daily_count = 0
    submitted_urls: set[str] = set()
    submitted_company_titles: set[tuple[str, str]] = set()
    for submitted_at, url, company, title in submitted_rows.all():
        submitted_urls.add(url)
        submitted_company_titles.add((company, title))
        if submitted_at is not None:
            aware_ts = (
                submitted_at.replace(tzinfo=UTC) if submitted_at.tzinfo is None else submitted_at
            )
            if aware_ts >= since:
                daily_count += 1
    return AutoApplyContext(
        daily_submissions=daily_count,
        submitted_urls=submitted_urls,
        submitted_company_titles=submitted_company_titles,
    )


async def count_daily_submissions(db: AsyncSession, user_id: str) -> int:
    since = datetime.now(UTC) - timedelta(hours=24)
    count = await db.scalar(
        select(func.count(Application.id)).where(
            Application.user_id == user_id,
            Application.status == PipelineStatus.SUBMITTED.value,
            Application.submitted_at.is_not(None),
            Application.submitted_at >= since,
        )
    )
    return int(count or 0)


def evaluate_auto_apply_gate(
    user: User,
    application: Application,
    job: JobPosting,
    min_score: float,
    context: AutoApplyContext,
) -> AutoApplyGateDecision:
    if not user.auto_apply_enabled:
        return AutoApplyGateDecision(False, AutoApplyReason.AUTO_APPLY_DISABLED.value)
    if application.status == PipelineStatus.SUBMITTED.value or application.submitted_at is not None:
        return AutoApplyGateDecision(False, AutoApplyReason.ALREADY_SUBMITTED.value)
    if application.submit_attempted:
        return AutoApplyGateDecision(False, AutoApplyReason.SUBMIT_ATTEMPT_UNVERIFIED.value)
    if ApplyMethod(application.apply_method) == ApplyMethod.MANUAL:
        return AutoApplyGateDecision(False, AutoApplyReason.MANUAL_METHOD_REQUIRES_USER.value)
    if job.scam_flags:
        return AutoApplyGateDecision(False, f"scam_flags:{','.join(job.scam_flags)}")
    if user.auto_apply_role_domains and job.role_domain not in user.auto_apply_role_domains:
        return AutoApplyGateDecision(False, AutoApplyReason.ROLE_DOMAIN_EXCLUDED.value)
    if (
        user.auto_apply_role_categories
        and job.role_category not in user.auto_apply_role_categories
    ):
        return AutoApplyGateDecision(False, AutoApplyReason.ROLE_CATEGORY_EXCLUDED.value)
    if not application.filter_passed or (application.match_score or 0.0) < min_score:
        return AutoApplyGateDecision(False, AutoApplyReason.MATCH_SCORE_BELOW_THRESHOLD.value)
    if application.missing_fields:
        return AutoApplyGateDecision(False, AutoApplyReason.MISSING_REQUIRED_FIELDS.value)
    if (
        job.url in context.submitted_urls
        or (job.company, job.title) in context.submitted_company_titles
    ):
        return AutoApplyGateDecision(False, AutoApplyReason.DUPLICATE_APPLICATION.value)
    if context.daily_submissions >= user.daily_apply_limit:
        return AutoApplyGateDecision(False, AutoApplyReason.DAILY_LIMIT_REACHED.value)
    return AutoApplyGateDecision(True, AutoApplyReason.ALL_GATES_PASSED.value)


async def run_auto_apply(
    db: AsyncSession,
    user: User,
    profile: Profile,
    min_score: float,
    storage: FileStorage,
    sender: MailSender,
) -> tuple[int, int, int, list[str]]:
    candidates_result = await db.execute(
        select(Application, JobPosting)
        .join(JobPosting, Application.job_id == JobPosting.id)
        .where(
            Application.user_id == user.id,
            Application.status.in_(
                [
                    PipelineStatus.MATCHED.value,
                    PipelineStatus.DRAFTED.value,
                    PipelineStatus.QUEUED.value,
                    PipelineStatus.NEEDS_VERIFICATION.value,
                ]
            ),
        )
    )
    candidates = candidates_result.all()
    if not candidates:
        return 0, 0, 0, []

    context = await _load_auto_apply_context(db, user.id)
    answers_result = await db.execute(
        select(ScreeningAnswer).where(ScreeningAnswer.user_id == user.id)
    )
    screening_answers = list(answers_result.scalars().all())

    checked = 0
    submitted = 0
    queued_for_review = 0
    skipped_reasons: list[str] = []
    skip_logs: list[ApplicationLog] = []

    for application, job in candidates:
        checked += 1
        decision = evaluate_auto_apply_gate(user, application, job, min_score, context)
        if not decision.allowed:
            queued_for_review += 1
            skipped_reasons.append(f"{job.title}: {decision.reason}")
            skip_logs.append(
                ApplicationLog(
                    user_id=user.id,
                    application_id=application.id,
                    level=LogLevel.INFO.value,
                    event=ApplicationEvent.AUTO_APPLY_QUEUED_FOR_REVIEW.value,
                    detail=decision.reason,
                )
            )
            continue

        method = ApplyMethod(application.apply_method)
        did_submit = False
        if method == ApplyMethod.AUTO_EMAIL:
            did_submit, _ = await execute_auto_email(db, application, job, storage, sender)
        elif method == ApplyMethod.GOOGLE_FORM:
            form_result = await execute_google_form(
                db, application, job, profile, screening_answers, storage
            )
            did_submit = form_result.status == PipelineStatus.SUBMITTED
        elif method == ApplyMethod.CAREER_FORM:
            form_result = await execute_career_form(
                db, application, job, profile, screening_answers, storage
            )
            did_submit = form_result.status == PipelineStatus.SUBMITTED

        if did_submit:
            submitted += 1
            context.daily_submissions += 1
            context.submitted_urls.add(job.url)
            context.submitted_company_titles.add((job.company, job.title))
        else:
            queued_for_review += 1

    if skip_logs:
        db.add_all(skip_logs)
        await db.commit()

    return checked, submitted, queued_for_review, skipped_reasons
