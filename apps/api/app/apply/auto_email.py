import asyncio
import logging
import smtplib
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.apply.base import EmailAttachment, MailSender, OutgoingEmail
from app.core.config import get_settings
from app.core.constants import ApplicationEvent, PreparedAnswerKey
from app.core.storage import FileStorage
from app.models.application import Application, ApplicationLog
from app.models.job import JobPosting
from app.models.profile import ResumeVersion
from app.schemas.common import LogLevel, PipelineStatus
from app.services.gmail_oauth import send_via_gmail_api

logger = logging.getLogger(__name__)


class ConsoleMailSender:
    """Development mail sender that logs instead of sending real emails."""

    def __init__(self) -> None:
        self.sent_messages: list[OutgoingEmail] = []

    async def send(self, message: OutgoingEmail) -> None:
        self.sent_messages.append(message)
        logger.info(
            "DEV CONSOLE EMAIL to=%s subject=%s attachments=%d",
            message.to_email,
            message.subject,
            len(message.attachments),
        )


class SmtpMailSender:
    async def send(self, message: OutgoingEmail) -> None:
        settings = get_settings()

        def _send_sync() -> None:
            msg = EmailMessage()
            msg["From"] = message.from_email
            msg["To"] = message.to_email
            msg["Subject"] = message.subject
            msg.set_content(message.body)
            for att in message.attachments:
                maintype, _, subtype = att.content_type.partition("/")
                msg.add_attachment(
                    att.data,
                    maintype=maintype or "application",
                    subtype=subtype or "octet-stream",
                    filename=att.filename,
                )

            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as server:
                if settings.smtp_use_tls:
                    server.starttls()
                if settings.smtp_user and settings.smtp_password:
                    server.login(settings.smtp_user, settings.smtp_password)
                server.send_message(msg)

        await asyncio.to_thread(_send_sync)


def get_mail_sender() -> MailSender:
    settings = get_settings()
    if settings.mail_backend == "smtp" and not settings.dev_mode:
        return SmtpMailSender()
    return ConsoleMailSender()


async def execute_auto_email(
    db: AsyncSession,
    application: Application,
    job: JobPosting,
    storage: FileStorage,
    sender: MailSender,
) -> tuple[bool, str]:
    """Send an application email idempotently. Never submits twice."""
    if application.status == PipelineStatus.SUBMITTED.value or application.submitted_at is not None:
        return False, "Already submitted (idempotency guard)"

    if not job.apply_email:
        application.status = PipelineStatus.NEEDS_INPUT.value
        application.missing_fields = sorted({*application.missing_fields, "apply_email"})
        db.add(
            ApplicationLog(
                user_id=application.user_id,
                application_id=application.id,
                level=LogLevel.WARNING.value,
                event=ApplicationEvent.MISSING_APPLY_EMAIL.value,
                detail="No recipient email address on job posting",
            )
        )
        await db.commit()
        return False, "Missing recipient email address"

    subject = application.prepared_answers.get(PreparedAnswerKey.EMAIL_SUBJECT.value, "").strip()
    body = application.prepared_answers.get(PreparedAnswerKey.EMAIL_BODY.value, "").strip()
    if not subject or not body:
        application.status = PipelineStatus.NEEDS_INPUT.value
        application.missing_fields = sorted({*application.missing_fields, "email_draft"})
        await db.commit()
        return False, "Email draft not prepared"

    attachments: list[EmailAttachment] = []
    resume_stmt = select(ResumeVersion).where(ResumeVersion.user_id == application.user_id)
    if application.resume_version_id:
        resume_stmt = resume_stmt.where(ResumeVersion.id == application.resume_version_id)
    else:
        resume_stmt = resume_stmt.where(ResumeVersion.is_default.is_(True))

    resume = (await db.execute(resume_stmt)).scalar_one_or_none()
    if resume is not None:
        data = await storage.get_bytes(resume.file_key)
        attachments.append(
            EmailAttachment(
                filename=resume.file_name,
                content_type=resume.content_type,
                data=data,
            )
        )

    settings = get_settings()
    outgoing = OutgoingEmail(
        to_email=job.apply_email,
        from_email=settings.smtp_from_email,
        subject=subject,
        body=body,
        attachments=attachments,
    )

    oauth_sender_email: str | None = None
    if not settings.dev_mode:
        try:
            oauth_sender_email = await send_via_gmail_api(db, application.user_id, outgoing)
        except (ValueError, httpx.HTTPError) as exc:
            detail = f"Gmail OAuth send failed: {exc}"
            if isinstance(exc, httpx.HTTPStatusError):
                detail = f"Gmail OAuth send failed ({exc.response.status_code}): {exc.response.text[:300]}"
            application.status = PipelineStatus.NEEDS_INPUT.value
            application.missing_fields = sorted({*application.missing_fields, "gmail_oauth_send"})
            db.add(
                ApplicationLog(
                    user_id=application.user_id,
                    application_id=application.id,
                    level=LogLevel.ERROR.value,
                    event="auto_email_failed",
                    detail=detail,
                )
            )
            await db.commit()
            return False, detail

    if oauth_sender_email is not None:
        submission_mode = "live_gmail_oauth"
        log_detail = f"Sent to {job.apply_email} via Gmail OAuth ({oauth_sender_email})"
    else:
        await sender.send(outgoing)
        is_simulated = settings.dev_mode or settings.mail_backend != "smtp"
        submission_mode = "simulated_dev_mode" if is_simulated else "live_smtp"
        log_detail = (
            f"Sent to {job.apply_email} "
            f"(dev_mode={settings.dev_mode}, mail_backend={settings.mail_backend})"
        )

    now = datetime.now(UTC)
    application.prepared_answers = {
        **application.prepared_answers,
        PreparedAnswerKey.SUBMISSION_MODE.value: submission_mode,
    }
    application.status = PipelineStatus.SUBMITTED.value
    application.submitted_at = now
    application.follow_up_at = now + timedelta(days=7)
    db.add(
        ApplicationLog(
            user_id=application.user_id,
            application_id=application.id,
            level=LogLevel.INFO.value,
            event=ApplicationEvent.AUTO_EMAIL_SUBMITTED.value,
            detail=log_detail,
        )
    )
    await db.commit()
    return True, f"Sent application email to {job.apply_email}"
