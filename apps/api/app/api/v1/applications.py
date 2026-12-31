from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.apply.auto_email import execute_auto_email, get_mail_sender
from app.apply.base import MailSender
from app.apply.career_form import execute_career_form
from app.apply.google_form import execute_google_form
from app.apply.manual import prepare_manual_application
from app.core.auth import Permission, require_permission
from app.core.config import get_settings
from app.core.constants import ApplicationEvent, PreparedAnswerKey
from app.core.db import get_db
from app.core.storage import S3Storage, get_storage
from app.models.application import Application, ApplicationLog
from app.models.automation import AutomationSession
from app.models.job import JobPosting
from app.models.profile import Profile, ScreeningAnswer
from app.models.template import EmailTemplate
from app.models.user import User
from app.schemas.application import (
    ApplicationLogRead,
    ApplicationRead,
    ApplicationUpdate,
    DashboardSummary,
    FormFillResponse,
    PreparedAnswerItem,
    RunMatchingRequest,
    RunMatchingResponse,
    SubmitAttemptResolutionRequest,
)
from app.schemas.auth import AutoApplyRequest, AutoApplyResponse
from app.schemas.automation import ACTIVE_SESSION_STATES
from app.schemas.common import (
    ApplicationSortBy,
    ApplyMethod,
    JobSourceType,
    LogLevel,
    PipelineStatus,
    RemoteType,
    RoleCategory,
    RoleDomain,
    SubmitAttemptResolution,
)
from app.schemas.job import JobPostingRead
from app.schemas.template import DraftEmailRequest, DraftEmailResponse, SendEmailResponse
from app.services.auto_apply import run_auto_apply
from app.services.dashboard import get_user_dashboard_summary
from app.services.matching import evaluate_job_match
from app.services.submit_guard import (
    has_unresolved_submit_attempt,
    submit_blocked_detail,
)
from app.services.templates import (
    DEFAULT_BODY_TEMPLATE,
    DEFAULT_SUBJECT_TEMPLATE,
    render_application_email,
    select_best_template_for_job,
)

router = APIRouter(tags=["applications"])


def _to_application_read(app_row: Application, job: JobPosting | None) -> ApplicationRead:
    return ApplicationRead(
        id=app_row.id,
        user_id=app_row.user_id,
        job_id=app_row.job_id,
        resume_version_id=app_row.resume_version_id,
        status=PipelineStatus(app_row.status),
        apply_method=ApplyMethod(app_row.apply_method),
        match_score=app_row.match_score,
        filter_passed=app_row.filter_passed,
        filter_reasons=list(app_row.filter_reasons),
        llm_rank_score=app_row.llm_rank_score,
        llm_rank_reason=app_row.llm_rank_reason,
        prepared_answers=[
            PreparedAnswerItem(key=k, value=v) for k, v in app_row.prepared_answers.items()
        ],
        missing_fields=list(app_row.missing_fields),
        idempotency_key=app_row.idempotency_key,
        submit_attempted=bool(app_row.submit_attempted),
        submit_attempted_at=app_row.submit_attempted_at,
        submitted_at=app_row.submitted_at,
        follow_up_at=app_row.follow_up_at,
        notes=app_row.notes,
        created_at=app_row.created_at,
        updated_at=app_row.updated_at,
        job=JobPostingRead.model_validate(job) if job is not None else None,
    )


@router.get("/applications", response_model=list[ApplicationRead])
async def list_applications(
    status: PipelineStatus | None = None,
    apply_method: ApplyMethod | None = None,
    remote_type: RemoteType | None = None,
    role_domain: RoleDomain | None = None,
    role_category: RoleCategory | None = None,
    source: JobSourceType | None = None,
    min_score: float | None = Query(default=None, ge=0.0, le=1.0),
    passed_only: bool = False,
    search: str | None = None,
    sort_by: ApplicationSortBy = ApplicationSortBy.SCORE_DESC,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=500),
    current: tuple[User, Profile] = Depends(require_permission(Permission.APPLICATIONS_READ)),
    db: AsyncSession = Depends(get_db),
) -> list[ApplicationRead]:
    user, _ = current
    order_clauses = {
        ApplicationSortBy.SCORE_DESC: (
            Application.match_score.desc().nulls_last(),
            Application.updated_at.desc(),
        ),
        ApplicationSortBy.SCORE_ASC: (
            Application.match_score.asc().nulls_last(),
            Application.updated_at.desc(),
        ),
        ApplicationSortBy.UPDATED_DESC: (Application.updated_at.desc(),),
    }[sort_by]

    stmt = (
        select(Application, JobPosting)
        .join(JobPosting, Application.job_id == JobPosting.id)
        .where(Application.user_id == user.id)
        .order_by(*order_clauses)
        .offset(offset)
        .limit(limit)
    )
    if status is not None:
        stmt = stmt.where(Application.status == status.value)
    if apply_method is not None:
        stmt = stmt.where(Application.apply_method == apply_method.value)
    if remote_type is not None:
        stmt = stmt.where(JobPosting.remote_type == remote_type.value)
    if role_domain is not None:
        stmt = stmt.where(JobPosting.role_domain == role_domain.value)
    if role_category is not None:
        stmt = stmt.where(JobPosting.role_category == role_category.value)
    if source is not None:
        stmt = stmt.where(JobPosting.source == source.value)
    if min_score is not None:
        stmt = stmt.where(Application.match_score >= min_score)
    if passed_only:
        stmt = stmt.where(Application.filter_passed.is_(True))
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                JobPosting.title.ilike(pattern),
                JobPosting.company.ilike(pattern),
                JobPosting.location.ilike(pattern),
            )
        )
    res = await db.execute(stmt)
    return [_to_application_read(app_row, job) for app_row, job in res.all()]


@router.post("/applications/match", response_model=RunMatchingResponse)
async def run_matching(
    payload: RunMatchingRequest,
    current: tuple[User, Profile] = Depends(require_permission(Permission.PIPELINE_RUN)),
    db: AsyncSession = Depends(get_db),
) -> RunMatchingResponse:
    user, profile = current
    res = await db.execute(
        select(Application, JobPosting)
        .join(JobPosting, Application.job_id == JobPosting.id)
        .where(
            Application.user_id == user.id,
            Application.status.in_(
                [PipelineStatus.DISCOVERED.value, PipelineStatus.MATCHED.value]
            ),
        )
    )
    rows = res.all()
    evaluated = 0
    matched = 0
    filtered_out = 0

    for app_row, job in rows:
        evaluated += 1
        result = await evaluate_job_match(profile, job)
        app_row.filter_passed = result.filter_passed
        app_row.filter_reasons = result.filter_reasons
        app_row.match_score = result.final_score
        app_row.llm_rank_score = result.llm_rank_score
        app_row.llm_rank_reason = result.llm_rank_reason

        if not result.filter_passed:
            app_row.status = PipelineStatus.DISCOVERED.value
            filtered_out += 1
            db.add(
                ApplicationLog(
                    user_id=user.id,
                    application_id=app_row.id,
                    level=LogLevel.INFO.value,
                    event=ApplicationEvent.HARD_FILTER_FAILED.value,
                    detail=", ".join(result.filter_reasons),
                )
            )
            continue

        if result.final_score >= payload.min_score:
            app_row.status = PipelineStatus.MATCHED.value
            matched += 1
            db.add(
                ApplicationLog(
                    user_id=user.id,
                    application_id=app_row.id,
                    level=LogLevel.INFO.value,
                    event=ApplicationEvent.JOB_MATCHED.value,
                    detail=f"Score={result.final_score:.2f} ({result.llm_rank_reason})",
                )
            )
        elif app_row.status == PipelineStatus.MATCHED.value:
            app_row.status = PipelineStatus.DISCOVERED.value

    await db.commit()
    return RunMatchingResponse(
        evaluated_count=evaluated,
        matched_count=matched,
        filtered_out_count=filtered_out,
    )


@router.patch("/applications/{application_id}", response_model=ApplicationRead)
async def update_application(
    application_id: str,
    payload: ApplicationUpdate,
    current: tuple[User, Profile] = Depends(require_permission(Permission.APPLICATIONS_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> ApplicationRead:
    user, _ = current
    res = await db.execute(
        select(Application, JobPosting)
        .join(JobPosting, Application.job_id == JobPosting.id)
        .where(Application.id == application_id, Application.user_id == user.id)
    )
    row = res.first()
    if row is None:
        raise HTTPException(status_code=404, detail="Application not found")
    app_row, job = row

    if payload.status is not None:
        if (
            app_row.status == PipelineStatus.SUBMITTED.value
            and payload.status == PipelineStatus.SUBMITTED
        ):
            raise HTTPException(status_code=409, detail="Application already submitted")
        if (
            has_unresolved_submit_attempt(app_row)
            and payload.status
            not in (PipelineStatus.SUBMITTED, PipelineStatus.NEEDS_VERIFICATION)
        ):
            raise HTTPException(
                status_code=409,
                detail=(
                    "Submit attempt is unresolved. Resolve it via "
                    f"POST /api/v1/applications/{app_row.id}/submit-attempt-resolution "
                    "(resolution='submitted' or 'not_submitted') before changing status."
                ),
            )
        had_submit_attempt = bool(app_row.submit_attempted)
        app_row.status = payload.status.value
        if payload.status == PipelineStatus.SUBMITTED and app_row.submitted_at is None:
            app_row.submitted_at = datetime.now(UTC)
            app_row.follow_up_at = app_row.follow_up_at or (
                datetime.now(UTC) + timedelta(days=7)
            )
            app_row.missing_fields = []
            app_row.prepared_answers = {
                **app_row.prepared_answers,
                PreparedAnswerKey.SUBMISSION_MODE.value: "manual_user_marked",
            }
        detail_msg = (
            "Manually marked as submitted by user"
            if payload.status == PipelineStatus.SUBMITTED
            else f"Status updated to {payload.status.value}"
        )
        db.add(
            ApplicationLog(
                user_id=user.id,
                application_id=app_row.id,
                level=LogLevel.INFO.value,
                event=ApplicationEvent.STATUS_CHANGED.value,
                detail=detail_msg,
            )
        )
        if had_submit_attempt and payload.status == PipelineStatus.SUBMITTED:
            db.add(
                ApplicationLog(
                    user_id=user.id,
                    application_id=app_row.id,
                    level=LogLevel.INFO.value,
                    event=ApplicationEvent.SUBMIT_ATTEMPT_RESOLVED.value,
                    detail="Submit attempt resolved as submitted by user via status update",
                )
            )

    if payload.notes is not None:
        app_row.notes = payload.notes
    if payload.follow_up_at is not None:
        app_row.follow_up_at = payload.follow_up_at

    await db.commit()
    await db.refresh(app_row)
    return _to_application_read(app_row, job)


@router.get("/applications/{application_id}/logs", response_model=list[ApplicationLogRead])
async def get_application_logs(
    application_id: str,
    current: tuple[User, Profile] = Depends(require_permission(Permission.APPLICATIONS_READ)),
    db: AsyncSession = Depends(get_db),
) -> list[ApplicationLogRead]:
    user, _ = current
    res = await db.execute(
        select(ApplicationLog)
        .where(
            ApplicationLog.application_id == application_id,
            ApplicationLog.user_id == user.id,
        )
        .order_by(ApplicationLog.created_at.desc())
    )
    return [ApplicationLogRead.model_validate(item) for item in res.scalars().all()]


@router.get("/dashboard/summary", response_model=DashboardSummary)
async def get_dashboard_summary(
    current: tuple[User, Profile] = Depends(require_permission(Permission.APPLICATIONS_READ)),
    db: AsyncSession = Depends(get_db),
) -> DashboardSummary:
    user, _ = current
    return await get_user_dashboard_summary(db, user.id)


@router.post("/applications/{application_id}/draft-email", response_model=DraftEmailResponse)
async def draft_application_email(
    application_id: str,
    payload: DraftEmailRequest,
    current: tuple[User, Profile] = Depends(require_permission(Permission.APPLICATIONS_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> DraftEmailResponse:
    user, profile = current
    res = await db.execute(
        select(Application, JobPosting)
        .join(JobPosting, Application.job_id == JobPosting.id)
        .where(Application.id == application_id, Application.user_id == user.id)
    )
    row = res.first()
    if row is None:
        raise HTTPException(status_code=404, detail="Application not found")
    app_row, job = row

    if has_unresolved_submit_attempt(app_row):
        raise HTTPException(status_code=409, detail=submit_blocked_detail(app_row))

    subj_tpl = DEFAULT_SUBJECT_TEMPLATE
    body_tpl = DEFAULT_BODY_TEMPLATE
    selected_template_id: str | None = None
    selected_template_name: str | None = None
    selection_reason: str | None = None

    if payload.template_id:
        tpl_res = await db.execute(
            select(EmailTemplate).where(
                EmailTemplate.id == payload.template_id, EmailTemplate.user_id == user.id
            )
        )
        tpl = tpl_res.scalar_one_or_none()
        if tpl is None:
            raise HTTPException(status_code=404, detail="Template not found")
        subj_tpl = tpl.subject_template
        body_tpl = tpl.body_template
        selected_template_id = tpl.id
        selected_template_name = tpl.name
        selection_reason = "Manually selected"
    elif payload.auto_pick_template:
        all_tpl_res = await db.execute(
            select(EmailTemplate).where(EmailTemplate.user_id == user.id)
        )
        user_templates = list(all_tpl_res.scalars().all())
        picked = select_best_template_for_job(user_templates, job)
        if picked is not None:
            subj_tpl = picked.template.subject_template
            body_tpl = picked.template.body_template
            selected_template_id = picked.template.id
            selected_template_name = picked.template.name
            selection_reason = picked.reason
    else:
        default_res = await db.execute(
            select(EmailTemplate).where(
                EmailTemplate.user_id == user.id, EmailTemplate.is_default.is_(True)
            )
        )
        default_tpl = default_res.scalar_one_or_none()
        if default_tpl is not None:
            subj_tpl = default_tpl.subject_template
            body_tpl = default_tpl.body_template
            selected_template_id = default_tpl.id
            selected_template_name = default_tpl.name
            selection_reason = "Default template"

    rendered = await render_application_email(subj_tpl, body_tpl, profile, job)
    if rendered.missing_fields:
        app_row.status = PipelineStatus.NEEDS_INPUT.value
        app_row.missing_fields = rendered.missing_fields
        db.add(
            ApplicationLog(
                user_id=user.id,
                application_id=app_row.id,
                level=LogLevel.WARNING.value,
                event=ApplicationEvent.EMAIL_DRAFT_NEEDS_INPUT.value,
                detail=f"Missing facts: {', '.join(rendered.missing_fields)}",
            )
        )
        await db.commit()
        return DraftEmailResponse(
            application_id=app_row.id,
            subject="",
            body="",
            status=app_row.status,
            missing_fields=rendered.missing_fields,
            selected_template_id=selected_template_id,
            selected_template_name=selected_template_name,
            selection_reason=selection_reason,
        )

    updated_answers = dict(app_row.prepared_answers)
    updated_answers[PreparedAnswerKey.EMAIL_SUBJECT.value] = rendered.subject
    updated_answers[PreparedAnswerKey.EMAIL_BODY.value] = rendered.body
    app_row.prepared_answers = updated_answers
    app_row.missing_fields = []
    if app_row.status in (PipelineStatus.DISCOVERED.value, PipelineStatus.MATCHED.value):
        app_row.status = PipelineStatus.DRAFTED.value
    db.add(
        ApplicationLog(
            user_id=user.id,
            application_id=app_row.id,
            level=LogLevel.INFO.value,
            event=ApplicationEvent.EMAIL_DRAFTED.value,
            detail=(
                f"Drafted email using {selected_template_name or 'built-in template'}"
                + (f" ({selection_reason})" if selection_reason else "")
            ),
        )
    )
    await db.commit()
    return DraftEmailResponse(
        application_id=app_row.id,
        subject=rendered.subject,
        body=rendered.body,
        status=app_row.status,
        missing_fields=[],
        selected_template_id=selected_template_id,
        selected_template_name=selected_template_name,
        selection_reason=selection_reason,
    )


@router.post("/applications/{application_id}/send-email", response_model=SendEmailResponse)
async def send_application_email(
    application_id: str,
    current: tuple[User, Profile] = Depends(require_permission(Permission.APPLICATIONS_WRITE)),
    db: AsyncSession = Depends(get_db),
    storage: S3Storage = Depends(get_storage),
    sender: MailSender = Depends(get_mail_sender),
) -> SendEmailResponse:
    user, _ = current
    res = await db.execute(
        select(Application, JobPosting)
        .join(JobPosting, Application.job_id == JobPosting.id)
        .where(Application.id == application_id, Application.user_id == user.id)
    )
    row = res.first()
    if row is None:
        raise HTTPException(status_code=404, detail="Application not found")
    app_row, job = row

    sent, msg = await execute_auto_email(db, app_row, job, storage, sender)
    if not sent and "Already submitted" in msg:
        raise HTTPException(status_code=409, detail=msg)
    if not sent:
        raise HTTPException(status_code=400, detail=msg)

    return SendEmailResponse(
        application_id=app_row.id,
        status=app_row.status,
        recipient=job.apply_email or "",
        dry_run=get_settings().dev_mode,
        message=msg,
    )


@router.post("/applications/{application_id}/run-form", response_model=FormFillResponse)
async def run_application_form(
    application_id: str,
    current: tuple[User, Profile] = Depends(require_permission(Permission.APPLICATIONS_WRITE)),
    db: AsyncSession = Depends(get_db),
    storage: S3Storage = Depends(get_storage),
) -> FormFillResponse:
    user, profile = current
    res = await db.execute(
        select(Application, JobPosting)
        .join(JobPosting, Application.job_id == JobPosting.id)
        .where(Application.id == application_id, Application.user_id == user.id)
    )
    row = res.first()
    if row is None:
        raise HTTPException(status_code=404, detail="Application not found")
    app_row, job = row

    if app_row.status == PipelineStatus.SUBMITTED.value or app_row.submitted_at is not None:
        raise HTTPException(status_code=409, detail="Application already submitted")

    if (
        ApplyMethod(app_row.apply_method) != ApplyMethod.MANUAL
        and has_unresolved_submit_attempt(app_row)
    ):
        detail_msg = submit_blocked_detail(app_row)
        active_sid = await db.scalar(
            select(AutomationSession.id)
            .where(
                AutomationSession.application_id == app_row.id,
                AutomationSession.user_id == user.id,
                AutomationSession.state.in_([s.value for s in ACTIVE_SESSION_STATES]),
            )
            .limit(1)
        )
        if active_sid is not None:
            detail_msg += (
                f" Active CAPTCHA session {active_sid} also exists — finish or cancel it "
                "in the CAPTCHA console."
            )
        raise HTTPException(status_code=409, detail=detail_msg)

    ans_res = await db.execute(
        select(ScreeningAnswer).where(ScreeningAnswer.user_id == user.id)
    )
    screening_answers = list(ans_res.scalars().all())

    method = ApplyMethod(app_row.apply_method)
    if method == ApplyMethod.GOOGLE_FORM:
        result = await execute_google_form(
            db, app_row, job, profile, screening_answers, storage
        )
    elif method == ApplyMethod.CAREER_FORM:
        result = await execute_career_form(db, app_row, job, profile, screening_answers, storage)
    elif method == ApplyMethod.MANUAL:
        result = await prepare_manual_application(db, app_row, profile, screening_answers)
    else:
        raise HTTPException(
            status_code=400, detail="Use /draft-email and /send-email for auto_email"
        )

    return FormFillResponse(
        application_id=app_row.id,
        status=result.status,
        dry_run=result.dry_run,
        filled_fields=result.filled_fields,
        missing_fields=result.missing_fields,
        message=result.message,
        captcha_session_id=result.captcha_session_id,
    )


@router.post(
    "/applications/{application_id}/submit-attempt-resolution",
    response_model=ApplicationRead,
)
async def resolve_submit_attempt(
    application_id: str,
    payload: SubmitAttemptResolutionRequest,
    current: tuple[User, Profile] = Depends(require_permission(Permission.APPLICATIONS_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> ApplicationRead:
    """Explicit human resolution of an unverified submit attempt.

    - resolution='submitted': human confirmed with the employer; mark submitted.
    - resolution='not_submitted': human checked and confirmed no submission arrived;
      clear submit_attempted atomically so exactly one future retry is permitted.
    """
    user, _ = current
    app_row = (
        await db.execute(
            select(Application)
            .where(Application.id == application_id, Application.user_id == user.id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if app_row is None:
        raise HTTPException(status_code=404, detail="Application not found")

    now = datetime.now(UTC)
    already_submitted = (
        app_row.status == PipelineStatus.SUBMITTED.value or app_row.submitted_at is not None
    )

    if payload.resolution == SubmitAttemptResolution.SUBMITTED:
        if already_submitted:
            await db.commit()
            job = await db.get(JobPosting, app_row.job_id)
            return _to_application_read(app_row, job)
        was_attempted = bool(app_row.submit_attempted)
        app_row.status = PipelineStatus.SUBMITTED.value
        app_row.submitted_at = now
        app_row.follow_up_at = app_row.follow_up_at or (now + timedelta(days=7))
        app_row.missing_fields = []
        app_row.prepared_answers = {
            **app_row.prepared_answers,
            PreparedAnswerKey.SUBMISSION_MODE.value: "manual_user_marked",
        }
        db.add(
            ApplicationLog(
                user_id=user.id,
                application_id=app_row.id,
                level=LogLevel.INFO.value,
                event=ApplicationEvent.SUBMIT_ATTEMPT_RESOLVED.value,
                detail="Submit attempt resolved by user: confirmed submitted on employer side",
            )
        )
        if was_attempted:
            db.add(
                ApplicationLog(
                    user_id=user.id,
                    application_id=app_row.id,
                    level=LogLevel.INFO.value,
                    event=ApplicationEvent.STATUS_CHANGED.value,
                    detail="Status updated to submitted (submit attempt resolved)",
                )
            )
        await db.commit()
        await db.refresh(app_row)
        job = await db.get(JobPosting, app_row.job_id)
        return _to_application_read(app_row, job)

    # resolution == NOT_SUBMITTED
    if already_submitted:
        raise HTTPException(
            status_code=409,
            detail="Application is already marked submitted; cannot clear submit attempt",
        )
    if not app_row.submit_attempted:
        # Idempotent: already clear.
        await db.commit()
        job = await db.get(JobPosting, app_row.job_id)
        return _to_application_read(app_row, job)

    resuming_sid = await db.scalar(
        select(AutomationSession.id)
        .where(
            AutomationSession.application_id == app_row.id,
            AutomationSession.user_id == user.id,
            AutomationSession.state == "resuming",
        )
        .limit(1)
    )
    if resuming_sid is not None:
        raise HTTPException(
            status_code=409,
            detail=(
                f"A CAPTCHA session ({resuming_sid}) is actively resuming. Wait for it "
                "to finish or cancel it before allowing a retry."
            ),
        )

    cleaned_answers = dict(app_row.prepared_answers or {})
    cleaned_answers.pop(PreparedAnswerKey.SUBMIT_ATTEMPT_OUTCOME.value, None)
    app_row.submit_attempted = False
    app_row.submit_attempted_at = None
    app_row.status = (
        PipelineStatus.MATCHED.value
        if app_row.filter_passed
        else PipelineStatus.DISCOVERED.value
    )
    app_row.missing_fields = []
    app_row.prepared_answers = cleaned_answers
    app_row.updated_at = now
    db.add(
        ApplicationLog(
            user_id=user.id,
            application_id=app_row.id,
            level=LogLevel.INFO.value,
            event=ApplicationEvent.SUBMIT_ATTEMPT_RESOLVED.value,
            detail=(
                "Submit attempt resolved by user: confirmed NOT submitted; "
                "submit_attempted cleared, retry allowed"
            ),
        )
    )
    await db.commit()
    await db.refresh(app_row)
    job = await db.get(JobPosting, app_row.job_id)
    return _to_application_read(app_row, job)


@router.post("/applications/auto-apply", response_model=AutoApplyResponse)
async def trigger_auto_apply(
    payload: AutoApplyRequest,
    current: tuple[User, Profile] = Depends(require_permission(Permission.PIPELINE_RUN)),
    db: AsyncSession = Depends(get_db),
    storage: S3Storage = Depends(get_storage),
    sender: MailSender = Depends(get_mail_sender),
) -> AutoApplyResponse:
    user, profile = current
    checked, submitted, queued_for_review, skipped_reasons = await run_auto_apply(
        db=db,
        user=user,
        profile=profile,
        min_score=payload.min_score,
        storage=storage,
        sender=sender,
    )
    return AutoApplyResponse(
        checked_count=checked,
        submitted_count=submitted,
        queued_for_review_count=queued_for_review,
        skipped_reasons=skipped_reasons,
    )


@router.get("/applications/{application_id}/proof")
async def get_application_proof(
    application_id: str,
    current: tuple[User, Profile] = Depends(require_permission(Permission.APPLICATIONS_READ)),
    db: AsyncSession = Depends(get_db),
    storage: S3Storage = Depends(get_storage),
) -> Response:
    user, _ = current
    app_row = (
        await db.execute(
            select(Application).where(
                Application.id == application_id, Application.user_id == user.id
            )
        )
    ).scalar_one_or_none()
    if app_row is None:
        raise HTTPException(status_code=404, detail="Application not found")

    proof_key = app_row.prepared_answers.get(PreparedAnswerKey.SUBMISSION_PROOF_KEY.value)
    if not proof_key:
        raise HTTPException(status_code=404, detail="No submission proof screenshot available")

    data = await storage.get_bytes(proof_key)
    return Response(content=data, media_type="image/png")
