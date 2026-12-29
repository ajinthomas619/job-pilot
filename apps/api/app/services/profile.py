from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.profile import Profile
from app.models.user import User

DEFAULT_USER_ID = "00000000-0000-0000-0000-000000000001"
DEFAULT_USER_EMAIL = "owner@jobpilot.local"


async def get_or_create_default_user_and_profile(db: AsyncSession) -> tuple[User, Profile]:
    user_res = await db.execute(select(User).where(User.id == DEFAULT_USER_ID))
    user = user_res.scalar_one_or_none()
    if user is None:
        user = User(id=DEFAULT_USER_ID, email=DEFAULT_USER_EMAIL)
        db.add(user)
        await db.flush()

    prof_res = await db.execute(select(Profile).where(Profile.user_id == user.id))
    profile = prof_res.scalar_one_or_none()
    if profile is None:
        profile = Profile(user_id=user.id, email=user.email)
        db.add(profile)
        await db.flush()

    await db.commit()
    await db.refresh(user)
    await db.refresh(profile)
    return user, profile
