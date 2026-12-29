from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.apply.auto_email import get_mail_sender
from app.apply.base import MailSender
from app.core.auth import Permission, require_permission
from app.core.db import get_db
from app.core.storage import S3Storage, get_storage
from app.models.profile import Profile
from app.models.subscription import SourceSubscription
from app.models.user import User
from app.schemas.common import MessageResponse
from app.schemas.subscription import (
    PipelineRunResponse,
    SourceSubscriptionCreate,
    SourceSubscriptionRead,
)
from app.services.pipeline import run_full_user_pipeline
from app.services.subscriptions import ensure_default_subscriptions

router = APIRouter(tags=["automation"])


@router.get("/subscriptions", response_model=list[SourceSubscriptionRead])
async def list_subscriptions(
    current: tuple[User, Profile] = Depends(require_permission(Permission.JOBS_READ)),
    db: AsyncSession = Depends(get_db),
) -> list[SourceSubscriptionRead]:
    user, _ = current
    await ensure_default_subscriptions(db, user.id)
    result = await db.execute(
        select(SourceSubscription)
        .where(SourceSubscription.user_id == user.id)
        .order_by(SourceSubscription.created_at.desc())
    )
    return [SourceSubscriptionRead.model_validate(item) for item in result.scalars().all()]


@router.post("/subscriptions", response_model=SourceSubscriptionRead)
async def create_subscription(
    payload: SourceSubscriptionCreate,
    current: tuple[User, Profile] = Depends(require_permission(Permission.JOBS_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> SourceSubscriptionRead:
    user, _ = current
    subscription = SourceSubscription(
        user_id=user.id,
        source_type=payload.source_type.value,
        identifier=payload.identifier.strip(),
        query=payload.query.strip() if payload.query else None,
        enabled=payload.enabled,
    )
    db.add(subscription)
    await db.commit()
    await db.refresh(subscription)
    return SourceSubscriptionRead.model_validate(subscription)


@router.patch("/subscriptions/{subscription_id}/toggle", response_model=SourceSubscriptionRead)
async def toggle_subscription(
    subscription_id: str,
    current: tuple[User, Profile] = Depends(require_permission(Permission.JOBS_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> SourceSubscriptionRead:
    user, _ = current
    subscription = (
        await db.execute(
            select(SourceSubscription).where(
                SourceSubscription.id == subscription_id,
                SourceSubscription.user_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if subscription is None:
        raise HTTPException(status_code=404, detail="Subscription not found")
    subscription.enabled = not subscription.enabled
    await db.commit()
    await db.refresh(subscription)
    return SourceSubscriptionRead.model_validate(subscription)


@router.delete("/subscriptions/{subscription_id}", response_model=MessageResponse)
async def delete_subscription(
    subscription_id: str,
    current: tuple[User, Profile] = Depends(require_permission(Permission.JOBS_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    user, _ = current
    subscription = (
        await db.execute(
            select(SourceSubscription).where(
                SourceSubscription.id == subscription_id,
                SourceSubscription.user_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if subscription is None:
        raise HTTPException(status_code=404, detail="Subscription not found")
    await db.delete(subscription)
    await db.commit()
    return MessageResponse(message="Subscription deleted")


@router.post("/pipeline/run", response_model=PipelineRunResponse)
async def run_pipeline_now(
    current: tuple[User, Profile] = Depends(require_permission(Permission.PIPELINE_RUN)),
    db: AsyncSession = Depends(get_db),
    storage: S3Storage = Depends(get_storage),
    sender: MailSender = Depends(get_mail_sender),
) -> PipelineRunResponse:
    user, profile = current
    return await run_full_user_pipeline(db, user, profile, storage, sender)
