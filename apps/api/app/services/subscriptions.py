from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import (
    CUTSHORT_URL,
    CYBERPARK_URL,
    DEFAULT_COUNTRY_INDIA,
    GULFJOBS_URL,
    HASJOB_RSS_URL,
    INFOPARK_CHERTHALA_URL,
    INFOPARK_PHASE1_URL,
    INFOPARK_PHASE2_URL,
    INFOPARK_THRISSUR_URL,
    INFOPARK_URL,
    JOBSPRESSO_RSS_URL,
    LANDING_JOBS_URL,
    MYCAREERSFUTURE_URL,
    PYTHON_ORG_RSS_URL,
    TECHNOPARK_URL,
    WEWORKREMOTELY_RSS_URL,
    WORKATSTARTUP_URL,
)
from app.models.subscription import SourceSubscription
from app.schemas.common import JobSourceType

DEFAULT_PROFILE_SUBSCRIPTIONS: tuple[tuple[JobSourceType, str, str | None], ...] = (
    # India IT Parks & Startup Boards
    (JobSourceType.TECHNOPARK, TECHNOPARK_URL, DEFAULT_COUNTRY_INDIA),
    (JobSourceType.INFOPARK, INFOPARK_URL, DEFAULT_COUNTRY_INDIA),
    (JobSourceType.INFOPARK, INFOPARK_PHASE1_URL, DEFAULT_COUNTRY_INDIA),
    (JobSourceType.INFOPARK, INFOPARK_PHASE2_URL, DEFAULT_COUNTRY_INDIA),
    (JobSourceType.INFOPARK, INFOPARK_THRISSUR_URL, DEFAULT_COUNTRY_INDIA),
    (JobSourceType.INFOPARK, INFOPARK_CHERTHALA_URL, DEFAULT_COUNTRY_INDIA),
    (JobSourceType.CYBERPARK, CYBERPARK_URL, DEFAULT_COUNTRY_INDIA),
    (JobSourceType.PORTAL, CUTSHORT_URL, DEFAULT_COUNTRY_INDIA),
    (JobSourceType.PORTAL, HASJOB_RSS_URL, DEFAULT_COUNTRY_INDIA),
    (JobSourceType.GREENHOUSE, "druva", None),
    (JobSourceType.GREENHOUSE, "rubrik", None),
    (JobSourceType.GREENHOUSE, "groww", None),
    (JobSourceType.LEVER, "cred", None),
    (JobSourceType.LEVER, "meesho", None),
    (JobSourceType.LEVER, "paytm", None),
    # Y Combinator & Startup Ecosystems
    (JobSourceType.HN_HIRING, "whoishiring", None),
    (JobSourceType.PORTAL, WORKATSTARTUP_URL, "Worldwide"),
    # Global & Regional Feeds (APAC, UAE/Gulf, UK, Europe, Canada, AU, NZ, Africa, Remote)
    (JobSourceType.REMOTEOK, "global", None),
    (JobSourceType.HIMALAYAS, "global", None),
    (JobSourceType.WORKING_NOMADS, "global", None),
    (JobSourceType.FREELANCER, "software", None),
    (JobSourceType.REMOTIVE, "software", None),
    (JobSourceType.ARBEITNOW, "global", None),
    (JobSourceType.JOBICY, "global", None),
    (JobSourceType.JOBICY, "uae", None),
    (JobSourceType.JOBICY, "apac", None),
    (JobSourceType.JOBICY, "emea", None),
    (JobSourceType.JOBICY, "europe", None),
    (JobSourceType.JOBICY, "uk", None),
    (JobSourceType.JOBICY, "canada", None),
    (JobSourceType.JOBICY, "australia", None),
    (JobSourceType.JOBICY, "new-zealand", None),
    (JobSourceType.JOBICY, "africa", None),
    # Gulf / UAE, Singapore, Europe & Verified No-Login Portals
    (JobSourceType.PORTAL, GULFJOBS_URL, "UAE"),
    (JobSourceType.PORTAL, MYCAREERSFUTURE_URL, "Singapore"),
    (JobSourceType.PORTAL, LANDING_JOBS_URL, "Europe"),
    (JobSourceType.GREENHOUSE, "careem", None),
    (JobSourceType.GREENHOUSE, "deliveroo", None),
    (JobSourceType.GREENHOUSE, "gitlab", None),
    (JobSourceType.GREENHOUSE, "canonical", None),
    (JobSourceType.GREENHOUSE, "stripe", None),
    (JobSourceType.GREENHOUSE, "cloudflare", None),
    (JobSourceType.GREENHOUSE, "monzo", None),
    (JobSourceType.LEVER, "palantir", None),
    (JobSourceType.ASHBY, "linear", None),
    (JobSourceType.ASHBY, "notion", None),
    (JobSourceType.ASHBY, "supabase", None),
    # Verified RSS Job Feeds
    (JobSourceType.PORTAL, WEWORKREMOTELY_RSS_URL, "Worldwide"),
    (JobSourceType.PORTAL, PYTHON_ORG_RSS_URL, "Worldwide"),
    (JobSourceType.PORTAL, JOBSPRESSO_RSS_URL, "Worldwide"),
)


async def ensure_default_subscriptions(db: AsyncSession, user_id: str) -> None:
    """Ensure every user profile has Technopark, Infopark, Cyberpark, YC, and regional/global feeds."""
    keys = [(src.value, identifier) for src, identifier, _ in DEFAULT_PROFILE_SUBSCRIPTIONS]
    existing_result = await db.execute(
        select(SourceSubscription.source_type, SourceSubscription.identifier).where(
            SourceSubscription.user_id == user_id,
            tuple_(SourceSubscription.source_type, SourceSubscription.identifier).in_(keys),
        )
    )
    existing_keys = {(row[0], row[1]) for row in existing_result.all()}

    to_add = [
        SourceSubscription(
            user_id=user_id,
            source_type=src.value,
            identifier=identifier,
            query=query,
            enabled=True,
        )
        for src, identifier, query in DEFAULT_PROFILE_SUBSCRIPTIONS
        if (src.value, identifier) not in existing_keys
    ]
    if to_add:
        db.add_all(to_add)
        await db.commit()
