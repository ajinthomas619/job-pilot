import asyncio
import email
import imaplib
from email.header import decode_header
from email.message import Message

from app.schemas.common import JobSourceType
from app.sources.base import NormalizedJob
from app.sources.paste import parse_pasted_job


def _decode_mime_header(value: str | None) -> str:
    if not value:
        return ""
    parts = decode_header(value)
    decoded: list[str] = []
    for chunk, charset in parts:
        if isinstance(chunk, bytes):
            decoded.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            decoded.append(chunk)
    return "".join(decoded).strip()


def _extract_email_body(msg: Message) -> str:
    if msg.is_multipart():
        texts: list[str] = []
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype in ("text/plain", "text/html"):
                payload = part.get_payload(decode=True)
                if isinstance(payload, bytes):
                    charset = part.get_content_charset() or "utf-8"
                    texts.append(payload.decode(charset, errors="replace"))
        return "\n".join(texts)
    payload = msg.get_payload(decode=True)
    if isinstance(payload, bytes):
        charset = msg.get_content_charset() or "utf-8"
        return payload.decode(charset, errors="replace")
    return ""


def parse_alert_email(raw_rfc822: bytes) -> NormalizedJob:
    """Parse an untrusted job alert email into a NormalizedJob."""
    msg = email.message_from_bytes(raw_rfc822)
    subject = _decode_mime_header(msg.get("Subject"))
    sender = _decode_mime_header(msg.get("From"))
    body = _extract_email_body(msg)

    return parse_pasted_job(
        raw_text=f"{subject}\n\n{body}",
        title=subject or "Job Alert",
        company=sender or "Job Alert",
        source=JobSourceType.IMAP,
    )


class ImapAlertSource:
    source_type = JobSourceType.IMAP

    def __init__(
        self,
        host: str,
        port: int,
        username: str,
        password: str,
        folder: str = "INBOX",
        limit: int = 20,
    ) -> None:
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.folder = folder
        self.limit = limit

    async def fetch_jobs(self) -> list[NormalizedJob]:
        def _fetch_sync() -> list[NormalizedJob]:
            jobs: list[NormalizedJob] = []
            with imaplib.IMAP4_SSL(self.host, self.port) as imap:
                imap.login(self.username, self.password)
                imap.select(self.folder, readonly=True)
                status, data = imap.search(None, "ALL")
                if status != "OK" or not data or not data[0]:
                    return jobs
                ids = data[0].split()[-self.limit :]
                for msg_id in reversed(ids):
                    fetch_status, msg_data = imap.fetch(msg_id, "(RFC822)")
                    if fetch_status != "OK" or not msg_data:
                        continue
                    for part in msg_data:
                        if isinstance(part, tuple) and len(part) >= 2 and isinstance(part[1], bytes):
                            jobs.append(parse_alert_email(part[1]))
                            break
            return jobs

        return await asyncio.to_thread(_fetch_sync)
