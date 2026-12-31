import asyncio

from sqlalchemy import select

from app.apply.auto_email import get_mail_sender
from app.core.celery_app import celery_app
from app.core.config import get_settings
from app.core.db import async_session_factory
from app.core.storage import get_storage
from app.models.profile import Profile
from app.models.user import User
from app.services.captcha_runtime import get_captcha_runtime
from app.services.pipeline import run_full_user_pipeline


@celery_app.task(name="app.workers.tasks.run_autonomous_pipelines")  # type: ignore[untyped-decorator]
def run_autonomous_pipelines() -> int:
    """Periodic Celery Beat task that runs the full pipeline for every user."""

    async def _run() -> int:
        storage = get_storage()
        sender = get_mail_sender()
        processed = 0
        async with async_session_factory() as db:
            users_result = await db.execute(select(User, Profile).join(Profile, Profile.user_id == User.id))
            for user, profile in users_result.all():
                await run_full_user_pipeline(db, user, profile, storage, sender)
                processed += 1
        # Keep the event loop alive (bounded) for any local CAPTCHA handoff browsers so a
        # human can still complete verification instead of loop teardown killing them.
        settings = get_settings()
        await get_captcha_runtime().wait_for_local_sessions(
            settings.captcha_verification_timeout_seconds + 30.0
        )
        return processed

    return asyncio.run(_run())
