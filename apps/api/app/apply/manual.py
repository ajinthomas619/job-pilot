from sqlalchemy.ext.asyncio import AsyncSession

from app.apply.form_mapper import build_fact_map
from app.apply.form_runner import FormExecutionResult
from app.core.config import get_settings
from app.core.constants import ApplicationEvent
from app.models.application import Application, ApplicationLog
from app.models.profile import Profile, ScreeningAnswer
from app.schemas.common import LogLevel, PipelineStatus


async def prepare_manual_application(
    db: AsyncSession,
    application: Application,
    profile: Profile,
    screening_answers: list[ScreeningAnswer],
) -> FormExecutionResult:
    """Prepare profile facts and screening answers for manual user submission."""
    facts = build_fact_map(profile, screening_answers)
    updated = dict(application.prepared_answers)
    updated.update(facts)
    application.prepared_answers = updated
    if application.status in (PipelineStatus.DISCOVERED.value, PipelineStatus.MATCHED.value):
        application.status = PipelineStatus.DRAFTED.value

    db.add(
        ApplicationLog(
            user_id=application.user_id,
            application_id=application.id,
            level=LogLevel.INFO.value,
            event=ApplicationEvent.MANUAL_ANSWERS_PREPARED.value,
            detail=f"Prepared {len(facts)} profile facts for manual application",
        )
    )
    await db.commit()
    return FormExecutionResult(
        status=PipelineStatus(application.status),
        dry_run=get_settings().dry_run,
        filled_fields=sorted(facts.keys()),
        missing_fields=[],
        message=f"Prepared {len(facts)} answers for manual submission",
    )
