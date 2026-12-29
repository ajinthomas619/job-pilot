from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class EmailAttachment:
    filename: str
    content_type: str
    data: bytes


@dataclass(frozen=True)
class OutgoingEmail:
    to_email: str
    from_email: str
    subject: str
    body: str
    attachments: list[EmailAttachment]


class MailSender(Protocol):
    async def send(self, message: OutgoingEmail) -> None: ...
