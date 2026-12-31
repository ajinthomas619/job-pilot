from datetime import UTC, datetime

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.application import Application
from app.models.job import JobPosting
from app.schemas.application import DashboardSummary
from app.schemas.common import PipelineStatus


async def get_user_dashboard_summary(db: AsyncSession, user_id: str) -> DashboardSummary:
    """Compute dashboard KPIs using a single aggregate query on applications."""
    now = datetime.now(UTC)
    total_jobs = (
        await db.scalar(select(func.count(JobPosting.id)).where(JobPosting.user_id == user_id))
    ) or 0

    agg_result = await db.execute(
        select(
            func.count(
                case(
                    (
                        Application.status.in_(
                            [
                                PipelineStatus.MATCHED.value,
                                PipelineStatus.DRAFTED.value,
                                PipelineStatus.QUEUED.value,
                            ]
                        ),
                        1,
                    )
                )
            ),
            func.count(case((Application.status == PipelineStatus.NEEDS_INPUT.value, 1))),
            func.count(
                case((Application.status == PipelineStatus.NEEDS_VERIFICATION.value, 1))
            ),
            func.count(case((Application.status == PipelineStatus.SUBMITTED.value, 1))),
            func.count(case((Application.status == PipelineStatus.FAILED.value, 1))),
            func.count(
                case(
                    (
                        (Application.follow_up_at.is_not(None)) & (Application.follow_up_at <= now),
                        1,
                    )
                )
            ),
        ).where(Application.user_id == user_id)
    )
    review_queue, needs_input, needs_verification, submitted, failed, follow_ups_due = (
        agg_result.one()
    )

    return DashboardSummary(
        total_jobs=int(total_jobs),
        review_queue_count=int(review_queue or 0),
        needs_input_count=int(needs_input or 0),
        needs_verification_count=int(needs_verification or 0),
        submitted_count=int(submitted or 0),
        failed_count=int(failed or 0),
        follow_ups_due_count=int(follow_ups_due or 0),
    )
