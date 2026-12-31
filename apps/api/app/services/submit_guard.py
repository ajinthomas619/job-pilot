"""Submit-attempt guard shared by form runner, CAPTCHA orchestrator, and API.

Invariant: once a form submit click is claimed, ``submit_attempted`` stays True in
committed storage until either (a) the application is confirmed/marked submitted, or
(b) a human explicitly resolves it as not submitted via the resolution endpoint.
No failure, timeout, cancel, expiry, disconnect, or crash may clear this flag.
"""

import asyncio
from contextlib import suppress
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import CursorResult, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.constants import ApplicationEvent, PreparedAnswerKey
from app.models.application import Application, ApplicationLog
from app.schemas.common import LogLevel, PipelineStatus

if TYPE_CHECKING:
    from app.apply.form_runner import FormExecutionResult

POST_SUBMIT_VERIFICATION_MARKER = "post_submit_verification_required"


def is_application_submitted(application: Application) -> bool:
    return (
        application.status == PipelineStatus.SUBMITTED.value
        or application.submitted_at is not None
    )


def has_unresolved_submit_attempt(application: Application) -> bool:
    return bool(application.submit_attempted) and not is_application_submitted(application)


def submit_blocked_detail(application: Application) -> str:
    attempted_at = (
        application.submit_attempted_at.isoformat()
        if application.submit_attempted_at is not None
        else "an earlier run"
    )
    return (
        f"Submit was already attempted ({attempted_at}) and was not confirmed. "
        "Rerunning is blocked to prevent a duplicate submission. Check the employer "
        "portal/email, then use 'Mark Applied' if submitted or 'Confirm Not Submitted' "
        "to allow a fresh retry."
    )


async def claim_submit_attempt(
    db: AsyncSession,
    application: Application,
    event_prefix: str,
) -> bool:
    """Atomically claim the single submit attempt and commit BEFORE clicking.

    Only one concurrent runner can transition submit_attempted False -> True on a
    non-submitted application. On success the row is immediately marked
    needs_verification so even a hard process kill before/around the click leaves
    reruns blocked in durable storage.
    """
    # End any prior read transaction so the conditional UPDATE starts cleanly.
    await db.commit()
    now = datetime.now(UTC)
    res = await db.execute(
        update(Application)
        .where(
            Application.id == application.id,
            Application.submitted_at.is_(None),
            Application.status != PipelineStatus.SUBMITTED.value,
            Application.submit_attempted.is_(False),
        )
        .values(
            submit_attempted=True,
            submit_attempted_at=now,
            status=PipelineStatus.NEEDS_VERIFICATION.value,
            missing_fields=[POST_SUBMIT_VERIFICATION_MARKER],
            updated_at=now,
        )
    )
    if isinstance(res, CursorResult) and res.rowcount == 1:
        db.add(
            ApplicationLog(
                user_id=application.user_id,
                application_id=application.id,
                level=LogLevel.INFO.value,
                event=ApplicationEvent.SUBMIT_ATTEMPTED.value,
                detail=f"Submit attempt claimed before click ({event_prefix})",
            )
        )
        await db.commit()
        await db.refresh(application)
        return True

    # Claim lost: never click, never overwrite the winner's state.
    await db.rollback()
    await db.refresh(application)
    return False


def blocked_or_submitted_result(
    application: Application,
    *,
    dry_run: bool,
    event_prefix: str = "",
) -> "FormExecutionResult":
    """Build a FormExecutionResult for an application that must not be clicked again."""
    from app.apply.form_runner import FormExecutionResult

    if is_application_submitted(application):
        return FormExecutionResult(
            status=PipelineStatus.SUBMITTED,
            dry_run=dry_run,
            filled_fields=[],
            missing_fields=[],
            message="Already submitted (idempotency guard)",
        )
    return FormExecutionResult(
        status=PipelineStatus.NEEDS_VERIFICATION,
        dry_run=dry_run,
        filled_fields=[],
        missing_fields=[POST_SUBMIT_VERIFICATION_MARKER],
        message=submit_blocked_detail(application)
        + (f" ({event_prefix})" if event_prefix else ""),
    )


async def persist_needs_verification(
    db: AsyncSession,
    application_id: str,
    reason_code: str | None = None,
    *,
    mark_attempt_if_missing: bool = False,
    log_context: str = "",
) -> bool:
    """Mark an application needs_verification iff not confirmed submitted.

    Uses an atomic conditional UPDATE (no row-lock waits) so a concurrent commit
    that marks the application submitted can never be overwritten. Never clears
    submit_attempted. Returns True iff submit_attempted is (or must be) in force.
    """
    cur = (
        await db.execute(
            select(
                Application.status,
                Application.submitted_at,
                Application.submit_attempted,
                Application.submit_attempted_at,
                Application.missing_fields,
                Application.prepared_answers,
                Application.user_id,
            ).where(Application.id == application_id)
        )
    ).one_or_none()
    if cur is None:
        await db.commit()
        return False

    (
        cur_status,
        cur_submitted_at,
        cur_attempted,
        cur_attempted_at,
        cur_missing,
        cur_answers,
        user_id,
    ) = cur
    if cur_status == PipelineStatus.SUBMITTED.value or cur_submitted_at is not None:
        await db.commit()
        return False

    must_flag_attempt = bool(cur_attempted) or mark_attempt_if_missing
    if not must_flag_attempt:
        await db.commit()
        return False

    now = datetime.now(UTC)
    outcome = (cur_answers or {}).get(PreparedAnswerKey.SUBMIT_ATTEMPT_OUTCOME.value)
    changed = (
        cur_status != PipelineStatus.NEEDS_VERIFICATION.value
        or list(cur_missing or []) != [POST_SUBMIT_VERIFICATION_MARKER]
        or (reason_code is not None and outcome != reason_code)
    )

    values: dict[str, Any] = {
        "submit_attempted": True,
        "submit_attempted_at": cur_attempted_at or now,
        "status": PipelineStatus.NEEDS_VERIFICATION.value,
        "missing_fields": [POST_SUBMIT_VERIFICATION_MARKER],
        "updated_at": now,
    }
    if reason_code is not None:
        values["prepared_answers"] = {
            **(cur_answers or {}),
            PreparedAnswerKey.SUBMIT_ATTEMPT_OUTCOME.value: reason_code[:100],
        }

    res = await db.execute(
        update(Application)
        .where(
            Application.id == application_id,
            Application.submitted_at.is_(None),
            Application.status != PipelineStatus.SUBMITTED.value,
        )
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    if not isinstance(res, CursorResult) or res.rowcount != 1:
        # Lost race to a concurrent 'submitted' commit: do not log a stale warning.
        await db.rollback()
        return False

    if changed:
        db.add(
            ApplicationLog(
                user_id=user_id,
                application_id=application_id,
                level=LogLevel.WARNING.value,
                event=ApplicationEvent.SUBMIT_VERIFICATION_REQUIRED.value,
                detail=(
                    f"Submit unconfirmed ({(reason_code or 'unverified')[:100]})"
                    + (f" {log_context}" if log_context else "")
                    + " — reruns blocked until human verification"
                )[:950],
            )
        )
    await db.commit()
    return True


async def persist_needs_verification_shielded(
    db: AsyncSession,
    application_id: str,
    reason_code: str,
    *,
    mark_attempt_if_missing: bool = False,
    timeout_seconds: float = 5.0,
) -> None:
    """Persist the guard even while the surrounding coroutine is being cancelled.

    Uses a brand-new AsyncSession bound to the same engine (never touching the
    caller's possibly-aborted session) inside a shielded child task so repeated
    CancelledError delivery cannot interrupt the commit mid-flight.
    """
    bind = db.bind
    if bind is None:
        return
    factory = async_sessionmaker(bind, class_=AsyncSession, expire_on_commit=False)

    async def _work() -> None:
        async with factory() as fresh_db:
            await persist_needs_verification(
                fresh_db,
                application_id,
                reason_code,
                mark_attempt_if_missing=mark_attempt_if_missing,
            )

    task = asyncio.create_task(_work())
    deadline = asyncio.get_running_loop().time() + timeout_seconds
    while not task.done():
        if asyncio.get_running_loop().time() >= deadline:
            task.cancel()
            break
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            continue
        except Exception:  # noqa: BLE001 - best-effort guard persistence
            break
    if task.done() and not task.cancelled():
        with suppress(Exception):
            task.exception()
