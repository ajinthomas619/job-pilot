from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Permission, require_permission
from app.core.db import get_db
from app.core.security import decrypt_secret, encrypt_secret
from app.models.imap import ImapConfig
from app.models.job import JobPosting
from app.models.profile import Profile
from app.models.user import User
from app.schemas.common import JobSourceType, MessageResponse, RoleCategory, RoleDomain
from app.schemas.job import (
    ImapConfigCreate,
    ImapConfigRead,
    JobPostingRead,
    PasteJobRequest,
    SyncSourcesRequest,
    SyncSourcesResponse,
)
from app.services.classification import classify_job_role
from app.services.ingestion import ingest_normalized_jobs
from app.sources.adzuna import AdzunaSource
from app.sources.ashby import AshbySource
from app.sources.base import JobSource, NormalizedJob
from app.sources.greenhouse import GreenhouseSource
from app.sources.imap_alerts import ImapAlertSource
from app.sources.lever import LeverSource
from app.sources.paste import parse_pasted_job
from app.sources.remotive import RemotiveSource

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("", response_model=list[JobPostingRead])
async def list_jobs(
    role_domain: RoleDomain | None = None,
    role_category: RoleCategory | None = None,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=500),
    current: tuple[User, Profile] = Depends(require_permission(Permission.JOBS_READ)),
    db: AsyncSession = Depends(get_db),
) -> list[JobPostingRead]:
    user, _ = current
    stmt = (
        select(JobPosting)
        .where(JobPosting.user_id == user.id)
        .order_by(JobPosting.created_at.desc())
        .offset(offset)
        .limit(limit)
    )
    if role_domain is not None:
        stmt = stmt.where(JobPosting.role_domain == role_domain.value)
    if role_category is not None:
        stmt = stmt.where(JobPosting.role_category == role_category.value)
    res = await db.execute(stmt)
    return [JobPostingRead.model_validate(j) for j in res.scalars().all()]


@router.post("/reclassify", response_model=MessageResponse)
async def reclassify_jobs(
    current: tuple[User, Profile] = Depends(require_permission(Permission.JOBS_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    """Recompute role_domain and role_category for all existing jobs of the current user."""
    user, _ = current
    res = await db.execute(select(JobPosting).where(JobPosting.user_id == user.id))
    jobs = list(res.scalars().all())
    for job in jobs:
        classified = classify_job_role(job.title, job.description)
        job.role_domain = classified.domain.value
        job.role_category = classified.category.value
    await db.commit()
    return MessageResponse(message=f"Classified {len(jobs)} jobs.")


@router.post("/sync", response_model=SyncSourcesResponse)
async def sync_sources(
    payload: SyncSourcesRequest,
    current: tuple[User, Profile] = Depends(require_permission(Permission.JOBS_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> SyncSourcesResponse:
    user, _ = current

    sources: list[JobSource] = []
    for board in payload.greenhouse_boards:
        if board.strip():
            sources.append(GreenhouseSource(board_token=board.strip()))
    for site in payload.lever_sites:
        if site.strip():
            sources.append(LeverSource(site=site.strip()))
    for ashby_board in payload.ashby_boards:
        if ashby_board.strip():
            sources.append(AshbySource(board_name=ashby_board.strip()))
    if payload.adzuna_country:
        sources.append(
            AdzunaSource(
                country=payload.adzuna_country,
                query=payload.adzuna_query or "software engineer",
            )
        )
    sources.append(RemotiveSource(search=payload.remotive_search, limit=payload.remotive_limit))

    discovered: list[NormalizedJob] = []
    synced_types: list[JobSourceType] = []
    for src in sources:
        fetched = await src.fetch_jobs()
        discovered.extend(fetched)
        if src.source_type not in synced_types:
            synced_types.append(src.source_type)

    _, new_count = await ingest_normalized_jobs(db, user.id, discovered)
    return SyncSourcesResponse(
        discovered_count=len(discovered),
        new_jobs_count=new_count,
        sources_synced=synced_types,
    )


@router.post("/paste", response_model=JobPostingRead)
async def paste_job(
    payload: PasteJobRequest,
    current: tuple[User, Profile] = Depends(require_permission(Permission.JOBS_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> JobPostingRead:
    if not payload.raw_text.strip() and not (payload.url and payload.url.strip()):
        raise HTTPException(status_code=422, detail="Provide raw_text or url")

    user, _ = current
    normalized = parse_pasted_job(
        raw_text=payload.raw_text,
        url=payload.url,
        title=payload.title,
        company=payload.company,
    )
    persisted, _ = await ingest_normalized_jobs(db, user.id, [normalized])
    await db.refresh(persisted[0])
    return JobPostingRead.model_validate(persisted[0])


@router.get("/imap", response_model=list[ImapConfigRead])
async def list_imap_configs(
    current: tuple[User, Profile] = Depends(require_permission(Permission.JOBS_READ)),
    db: AsyncSession = Depends(get_db),
) -> list[ImapConfigRead]:
    user, _ = current
    res = await db.execute(
        select(ImapConfig)
        .where(ImapConfig.user_id == user.id)
        .order_by(ImapConfig.created_at.desc())
    )
    return [ImapConfigRead.model_validate(c) for c in res.scalars().all()]


@router.post("/imap", response_model=ImapConfigRead)
async def create_imap_config(
    payload: ImapConfigCreate,
    current: tuple[User, Profile] = Depends(require_permission(Permission.JOBS_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> ImapConfigRead:
    user, _ = current
    cfg = ImapConfig(
        user_id=user.id,
        host=payload.host,
        port=payload.port,
        username=payload.username,
        encrypted_password=encrypt_secret(payload.password),
        folder=payload.folder,
        enabled=True,
    )
    db.add(cfg)
    await db.commit()
    await db.refresh(cfg)
    return ImapConfigRead.model_validate(cfg)


@router.post("/imap/sync", response_model=SyncSourcesResponse)
async def sync_imap_alerts(
    current: tuple[User, Profile] = Depends(require_permission(Permission.JOBS_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> SyncSourcesResponse:
    user, _ = current
    res = await db.execute(
        select(ImapConfig).where(ImapConfig.user_id == user.id, ImapConfig.enabled.is_(True))
    )
    configs = list(res.scalars().all())
    discovered: list[NormalizedJob] = []
    for cfg in configs:
        src = ImapAlertSource(
            host=cfg.host,
            port=cfg.port,
            username=cfg.username,
            password=decrypt_secret(cfg.encrypted_password),
            folder=cfg.folder,
        )
        discovered.extend(await src.fetch_jobs())

    _, new_count = await ingest_normalized_jobs(db, user.id, discovered)
    return SyncSourcesResponse(
        discovered_count=len(discovered),
        new_jobs_count=new_count,
        sources_synced=[JobSourceType.IMAP] if configs else [],
    )
