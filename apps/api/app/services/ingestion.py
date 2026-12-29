import uuid

from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import ApplicationEvent
from app.models.application import Application, ApplicationLog
from app.models.job import JobPosting
from app.schemas.common import LogLevel, PipelineStatus
from app.services.classification import classify_job_role
from app.services.matching import compute_embedding
from app.services.safety import detect_scam_flags
from app.sources.base import NormalizedJob


async def ingest_normalized_jobs(
    db: AsyncSession,
    user_id: str,
    discovered: list[NormalizedJob],
) -> tuple[list[JobPosting], int]:
    """Bulk-deduplicate, scam-check, embed, and persist discovered jobs without N+1 queries."""
    if not discovered:
        return [], 0

    lookup_keys = [(item.source.value, item.external_id) for item in discovered]
    existing_result = await db.execute(
        select(JobPosting).where(
            JobPosting.user_id == user_id,
            tuple_(JobPosting.source, JobPosting.external_id).in_(lookup_keys),
        )
    )
    existing_by_key: dict[tuple[str, str], JobPosting] = {
        (job.source, job.external_id): job for job in existing_result.scalars().all()
    }

    persisted: list[JobPosting] = []
    new_jobs: list[JobPosting] = []
    new_applications: list[Application] = []
    new_logs: list[ApplicationLog] = []
    seen_in_batch: set[tuple[str, str]] = set()

    for item in discovered:
        key = (item.source.value, item.external_id)
        if key in existing_by_key:
            persisted.append(existing_by_key[key])
            continue
        if key in seen_in_batch:
            continue
        seen_in_batch.add(key)

        job_id = str(uuid.uuid4())
        application_id = str(uuid.uuid4())
        scam_flags = detect_scam_flags(item.title, item.company, item.description)
        classification = classify_job_role(item.title, item.description)
        embedding = await compute_embedding(f"{item.title}\n{item.company}\n{item.description}")

        job = JobPosting(
            id=job_id,
            user_id=user_id,
            source=item.source.value[:50],
            external_id=item.external_id[:255],
            title=item.title[:300],
            company=item.company[:200],
            location=item.location[:200],
            remote_type=item.remote_type.value[:50],
            role_domain=classification.domain.value,
            role_category=classification.category.value,
            country=item.country[:100] if item.country else None,
            url=item.url[:1000],
            apply_url=item.apply_url[:1000] if item.apply_url else None,
            apply_email=item.apply_email[:320] if item.apply_email else None,
            apply_method=item.apply_method.value[:50],
            description=item.description,
            salary_min=item.salary_min,
            salary_max=item.salary_max,
            salary_currency=item.salary_currency[:10] if item.salary_currency else None,
            raw_metadata=item.raw_metadata,
            embedding=embedding,
            scam_flags=scam_flags,
        )
        application = Application(
            id=application_id,
            user_id=user_id,
            job_id=job_id,
            status=PipelineStatus.DISCOVERED.value,
            apply_method=item.apply_method.value,
        )
        log = ApplicationLog(
            user_id=user_id,
            application_id=application_id,
            level=LogLevel.INFO.value,
            event=ApplicationEvent.JOB_DISCOVERED.value,
            detail=f"Discovered from {item.source.value}: {item.title} @ {item.company}",
        )
        new_jobs.append(job)
        new_applications.append(application)
        new_logs.append(log)
        persisted.append(job)

    if new_jobs:
        db.add_all(new_jobs)
        await db.flush()
        db.add_all(new_applications)
        await db.flush()
        db.add_all(new_logs)
        await db.commit()

    return persisted, len(new_jobs)
