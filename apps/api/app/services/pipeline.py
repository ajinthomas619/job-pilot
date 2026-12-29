import asyncio
from collections.abc import Callable
from datetime import UTC, datetime

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.apply.base import MailSender
from app.core.constants import (
    DEFAULT_COUNTRY_INDIA,
    DEFAULT_SEARCH_QUERY,
    ApplicationEvent,
    PreparedAnswerKey,
)
from app.core.security import decrypt_secret
from app.core.storage import FileStorage
from app.models.application import Application, ApplicationLog
from app.models.imap import ImapConfig
from app.models.job import JobPosting
from app.models.profile import Profile
from app.models.subscription import SourceSubscription
from app.models.template import EmailTemplate
from app.models.user import User
from app.schemas.common import ApplyMethod, JobSourceType, LogLevel, PipelineStatus
from app.schemas.subscription import PipelineRunResponse
from app.services.auto_apply import run_auto_apply
from app.services.ingestion import ingest_normalized_jobs
from app.services.matching import evaluate_job_match
from app.services.templates import (
    DEFAULT_BODY_TEMPLATE,
    DEFAULT_SUBJECT_TEMPLATE,
    render_application_email,
    select_best_template_for_job,
)
from app.sources.adzuna import AdzunaSource
from app.sources.arbeitnow import ArbeitnowSource
from app.sources.ashby import AshbySource
from app.sources.base import JobSource, NormalizedJob
from app.sources.freelancer import FreelancerSource
from app.sources.greenhouse import GreenhouseSource
from app.sources.himalayas import HimalayasSource
from app.sources.hn_hiring import HackerNewsHiringSource
from app.sources.imap_alerts import ImapAlertSource
from app.sources.jobicy import JobicySource
from app.sources.lever import LeverSource
from app.sources.portal import CareerPortalSource
from app.sources.remoteok import RemoteOkSource
from app.sources.remotive import RemotiveSource
from app.sources.working_nomads import WorkingNomadsSource

_PORTAL_SOURCE_TYPES: frozenset[JobSourceType] = frozenset(
    {
        JobSourceType.TECHNOPARK,
        JobSourceType.INFOPARK,
        JobSourceType.CYBERPARK,
        JobSourceType.PORTAL,
    }
)

_SOURCE_BUILDERS: dict[JobSourceType, Callable[[SourceSubscription], JobSource]] = {
    JobSourceType.GREENHOUSE: lambda sub: GreenhouseSource(board_token=sub.identifier),
    JobSourceType.LEVER: lambda sub: LeverSource(site=sub.identifier),
    JobSourceType.ASHBY: lambda sub: AshbySource(board_name=sub.identifier),
    JobSourceType.ADZUNA: lambda sub: AdzunaSource(
        country=sub.identifier, query=sub.query or DEFAULT_SEARCH_QUERY
    ),
    JobSourceType.REMOTIVE: lambda sub: RemotiveSource(search=sub.identifier, limit=25),
    JobSourceType.JOBICY: lambda sub: JobicySource(geo=sub.identifier, tag=sub.query, count=25),
    JobSourceType.ARBEITNOW: lambda _sub: ArbeitnowSource(limit=25),
    JobSourceType.REMOTEOK: lambda sub: RemoteOkSource(tag=sub.identifier, limit=25),
    JobSourceType.HIMALAYAS: lambda _sub: HimalayasSource(limit=25),
    JobSourceType.HN_HIRING: lambda _sub: HackerNewsHiringSource(limit=25),
    JobSourceType.WORKING_NOMADS: lambda _sub: WorkingNomadsSource(limit=25),
    JobSourceType.FREELANCER: lambda sub: FreelancerSource(query=sub.identifier, limit=20),
}


def _build_source_from_subscription(subscription: SourceSubscription) -> JobSource | None:
    src_type = JobSourceType(subscription.source_type)
    if src_type in _PORTAL_SOURCE_TYPES:
        return CareerPortalSource(
            url=subscription.identifier,
            source_type=src_type,
            default_country=subscription.query or DEFAULT_COUNTRY_INDIA,
        )
    builder = _SOURCE_BUILDERS.get(src_type)
    return builder(subscription) if builder is not None else None


async def _fetch_subscription(
    subscription: SourceSubscription,
) -> tuple[SourceSubscription, list[NormalizedJob] | Exception]:
    source = _build_source_from_subscription(subscription)
    if source is None:
        return subscription, []
    try:
        return subscription, await source.fetch_jobs()
    except Exception as exc:
        return subscription, exc


def _format_sync_error(exc: Exception) -> str:
    """Convert raw HTTP/network exceptions into concise, user-friendly sync messages."""
    if isinstance(exc, httpx.HTTPStatusError):
        return f"Source returned HTTP {exc.response.status_code} (temporarily unavailable or blocked)"
    if isinstance(exc, httpx.TimeoutException):
        return "Source timed out during sync"
    if isinstance(exc, httpx.HTTPError):
        return "Network error while contacting source"
    return str(exc).split("For more information check:")[0].strip()[:200]


async def run_full_user_pipeline(
    db: AsyncSession,
    user: User,
    profile: Profile,
    storage: FileStorage,
    sender: MailSender,
    min_match_score: float = 0.35,
    min_auto_apply_score: float = 0.7,
) -> PipelineRunResponse:
    """Autonomous pipeline: concurrent sync -> ingest -> match -> draft -> auto-apply."""
    subscriptions_result = await db.execute(
        select(SourceSubscription).where(
            SourceSubscription.user_id == user.id,
            SourceSubscription.enabled.is_(True),
        )
    )
    subscriptions = list(subscriptions_result.scalars().all())

    fetch_outcomes = await asyncio.gather(
        *(_fetch_subscription(sub) for sub in subscriptions)
    )

    discovered: list[NormalizedJob] = []
    synced_at = datetime.now(UTC)
    for subscription, outcome in fetch_outcomes:
        subscription.last_synced_at = synced_at
        if isinstance(outcome, Exception):
            subscription.last_error = _format_sync_error(outcome)
        else:
            subscription.last_job_count = len(outcome)
            subscription.last_error = None
            discovered.extend(outcome)

    imap_result = await db.execute(
        select(ImapConfig).where(ImapConfig.user_id == user.id, ImapConfig.enabled.is_(True))
    )
    for imap_cfg in imap_result.scalars().all():
        try:
            imap_src = ImapAlertSource(
                host=imap_cfg.host,
                port=imap_cfg.port,
                username=imap_cfg.username,
                password=decrypt_secret(imap_cfg.encrypted_password),
                folder=imap_cfg.folder,
            )
            discovered.extend(await imap_src.fetch_jobs())
        except Exception:
            continue

    await db.commit()

    _, new_jobs_count = await ingest_normalized_jobs(db, user.id, discovered)

    discovered_apps = await db.execute(
        select(Application, JobPosting)
        .join(JobPosting, Application.job_id == JobPosting.id)
        .where(
            Application.user_id == user.id,
            Application.status == PipelineStatus.DISCOVERED.value,
        )
    )
    matched_count = 0
    match_logs: list[ApplicationLog] = []
    for application, job in discovered_apps.all():
        evaluation = await evaluate_job_match(profile, job)
        application.filter_passed = evaluation.filter_passed
        application.filter_reasons = evaluation.filter_reasons
        application.match_score = evaluation.final_score
        application.llm_rank_score = evaluation.llm_rank_score
        application.llm_rank_reason = evaluation.llm_rank_reason
        if evaluation.filter_passed and evaluation.final_score >= min_match_score:
            application.status = PipelineStatus.MATCHED.value
            matched_count += 1
            match_logs.append(
                ApplicationLog(
                    user_id=user.id,
                    application_id=application.id,
                    level=LogLevel.INFO.value,
                    event=ApplicationEvent.AUTO_PIPELINE_MATCHED.value,
                    detail=f"Score={evaluation.final_score:.2f}",
                )
            )
    if match_logs:
        db.add_all(match_logs)
    await db.commit()

    user_templates = list(
        (
            await db.execute(
                select(EmailTemplate).where(EmailTemplate.user_id == user.id)
            )
        )
        .scalars()
        .all()
    )

    matched_email_apps = await db.execute(
        select(Application, JobPosting)
        .join(JobPosting, Application.job_id == JobPosting.id)
        .where(
            Application.user_id == user.id,
            Application.status == PipelineStatus.MATCHED.value,
            Application.apply_method == ApplyMethod.AUTO_EMAIL.value,
        )
    )
    drafted_count = 0
    for application, job in matched_email_apps.all():
        picked = select_best_template_for_job(user_templates, job)
        subj_tpl = picked.template.subject_template if picked else DEFAULT_SUBJECT_TEMPLATE
        body_tpl = picked.template.body_template if picked else DEFAULT_BODY_TEMPLATE
        rendered = await render_application_email(subj_tpl, body_tpl, profile, job)
        if rendered.missing_fields:
            application.status = PipelineStatus.NEEDS_INPUT.value
            application.missing_fields = rendered.missing_fields
        else:
            updated_answers = dict(application.prepared_answers)
            updated_answers[PreparedAnswerKey.EMAIL_SUBJECT.value] = rendered.subject
            updated_answers[PreparedAnswerKey.EMAIL_BODY.value] = rendered.body
            application.prepared_answers = updated_answers
            application.status = PipelineStatus.DRAFTED.value
            drafted_count += 1
    await db.commit()

    auto_submitted = 0
    queued_for_review = 0
    if user.auto_apply_enabled:
        _, auto_submitted, queued_for_review, _ = await run_auto_apply(
            db=db,
            user=user,
            profile=profile,
            min_score=min_auto_apply_score,
            storage=storage,
            sender=sender,
        )

    return PipelineRunResponse(
        discovered_count=len(discovered),
        new_jobs_count=new_jobs_count,
        matched_count=matched_count,
        drafted_count=drafted_count,
        auto_submitted_count=auto_submitted,
        queued_for_review_count=queued_for_review,
    )
