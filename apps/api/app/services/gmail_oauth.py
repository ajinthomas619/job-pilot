import base64
import hashlib
import hmac
import json
import secrets
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from urllib.parse import urlencode

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.apply.base import OutgoingEmail
from app.core.config import get_settings
from app.core.security import decrypt_secret, encrypt_secret
from app.models.gmail_oauth import GmailOAuthToken

GOOGLE_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_ENDPOINT = "https://www.googleapis.com/oauth2/v2/userinfo"
GMAIL_SEND_ENDPOINT = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
GMAIL_OAUTH_SCOPES = (
    "https://www.googleapis.com/auth/gmail.send "
    "https://www.googleapis.com/auth/userinfo.email"
)


def is_google_oauth_configured() -> bool:
    settings = get_settings()
    return bool(settings.google_oauth_client_id and settings.google_oauth_client_secret)


def _sign_state(payload: dict[str, object]) -> str:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    encoded = base64.urlsafe_b64encode(raw).decode("utf-8").rstrip("=")
    sig = hmac.new(
        get_settings().secret_key.encode("utf-8"),
        encoded.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{encoded}.{sig}"


def _verify_state(state: str) -> dict[str, object]:
    encoded, dot, sig = state.partition(".")
    if not dot or not encoded or not sig:
        raise ValueError("Invalid OAuth state format")
    expected = hmac.new(
        get_settings().secret_key.encode("utf-8"),
        encoded.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(sig, expected):
        raise ValueError("Invalid OAuth state signature")
    padded = encoded + "=" * (-len(encoded) % 4)
    data = json.loads(base64.urlsafe_b64decode(padded.encode("utf-8")).decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid OAuth state payload")
    exp = data.get("exp")
    if not isinstance(exp, int) or exp < int(datetime.now(UTC).timestamp()):
        raise ValueError("OAuth state expired")
    return data


def build_google_authorize_url(user_id: str) -> str:
    settings = get_settings()
    if not is_google_oauth_configured():
        raise ValueError("Google OAuth is not configured on this server")

    code_verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(code_verifier.encode("utf-8")).digest()
    code_challenge = base64.urlsafe_b64encode(digest).decode("utf-8").rstrip("=")

    state = _sign_state(
        {
            "uid": user_id,
            "cv": code_verifier,
            "exp": int((datetime.now(UTC) + timedelta(minutes=15)).timestamp()),
        }
    )

    params = {
        "client_id": settings.google_oauth_client_id,
        "redirect_uri": settings.google_oauth_redirect_uri,
        "response_type": "code",
        "scope": GMAIL_OAUTH_SCOPES,
        "access_type": "offline",
        "prompt": "consent",
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "state": state,
    }
    return f"{GOOGLE_AUTH_ENDPOINT}?{urlencode(params)}"


async def exchange_google_code(
    db: AsyncSession, code: str, state: str
) -> GmailOAuthToken:
    settings = get_settings()
    if not is_google_oauth_configured():
        raise ValueError("Google OAuth is not configured on this server")

    state_data = _verify_state(state)
    user_id = str(state_data["uid"])
    code_verifier = str(state_data["cv"])

    async with httpx.AsyncClient(timeout=20) as client:
        token_resp = await client.post(
            GOOGLE_TOKEN_ENDPOINT,
            data={
                "client_id": settings.google_oauth_client_id,
                "client_secret": settings.google_oauth_client_secret,
                "code": code,
                "code_verifier": code_verifier,
                "grant_type": "authorization_code",
                "redirect_uri": settings.google_oauth_redirect_uri,
            },
        )
        token_resp.raise_for_status()
        token_json = token_resp.json()

        access_token = str(token_json["access_token"])
        refresh_token = str(token_json.get("refresh_token", ""))
        expires_in = int(token_json.get("expires_in", 3600))
        scopes = str(token_json.get("scope", GMAIL_OAUTH_SCOPES))

        info_resp = await client.get(
            GOOGLE_USERINFO_ENDPOINT,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        info_resp.raise_for_status()
        gmail_email = str(info_resp.json()["email"])

    expires_at = datetime.now(UTC) + timedelta(seconds=expires_in)
    existing = (
        await db.execute(select(GmailOAuthToken).where(GmailOAuthToken.user_id == user_id))
    ).scalar_one_or_none()

    if existing is None:
        existing = GmailOAuthToken(
            user_id=user_id,
            gmail_email=gmail_email,
            encrypted_access_token=encrypt_secret(access_token),
            encrypted_refresh_token=encrypt_secret(refresh_token) if refresh_token else "",
            token_expires_at=expires_at,
            scopes=scopes,
        )
        db.add(existing)
    else:
        existing.gmail_email = gmail_email
        existing.encrypted_access_token = encrypt_secret(access_token)
        if refresh_token:
            existing.encrypted_refresh_token = encrypt_secret(refresh_token)
        existing.token_expires_at = expires_at
        existing.scopes = scopes

    await db.commit()
    await db.refresh(existing)
    return existing


async def _get_valid_access_token(db: AsyncSession, token_row: GmailOAuthToken) -> str:
    now = datetime.now(UTC)
    expires_at = token_row.token_expires_at
    if expires_at is not None:
        aware_exp = expires_at.replace(tzinfo=UTC) if expires_at.tzinfo is None else expires_at
        if aware_exp > now + timedelta(seconds=60):
            return decrypt_secret(token_row.encrypted_access_token)

    if not token_row.encrypted_refresh_token:
        return decrypt_secret(token_row.encrypted_access_token)

    settings = get_settings()
    refresh_token = decrypt_secret(token_row.encrypted_refresh_token)
    async with httpx.AsyncClient(timeout=20) as client:
        resp = await client.post(
            GOOGLE_TOKEN_ENDPOINT,
            data={
                "client_id": settings.google_oauth_client_id,
                "client_secret": settings.google_oauth_client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )
        resp.raise_for_status()
        payload = resp.json()

    access_token = str(payload["access_token"])
    expires_in = int(payload.get("expires_in", 3600))
    token_row.encrypted_access_token = encrypt_secret(access_token)
    token_row.token_expires_at = now + timedelta(seconds=expires_in)
    await db.commit()
    return access_token


async def send_via_gmail_api(
    db: AsyncSession, user_id: str, outgoing: OutgoingEmail
) -> str | None:
    """Send email via the user's connected Gmail OAuth 2.0 token.

    Returns the connected Gmail address if sent, or None if not connected.
    """
    token_row = (
        await db.execute(select(GmailOAuthToken).where(GmailOAuthToken.user_id == user_id))
    ).scalar_one_or_none()
    if token_row is None:
        return None

    if "gmail.send" not in token_row.scopes:
        raise ValueError(
            "Gmail OAuth token is missing the 'gmail.send' permission. "
            "Reconnect Gmail in Settings and check 'Send email on your behalf'."
        )

    access_token = await _get_valid_access_token(db, token_row)

    msg = EmailMessage()
    msg["From"] = token_row.gmail_email
    msg["To"] = outgoing.to_email
    msg["Subject"] = outgoing.subject
    msg.set_content(outgoing.body)
    for att in outgoing.attachments:
        maintype, _, subtype = att.content_type.partition("/")
        msg.add_attachment(
            att.data,
            maintype=maintype or "application",
            subtype=subtype or "octet-stream",
            filename=att.filename,
        )

    raw_message = base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")
    async with httpx.AsyncClient(timeout=20) as client:
        resp = await client.post(
            GMAIL_SEND_ENDPOINT,
            headers={"Authorization": f"Bearer {access_token}"},
            json={"raw": raw_message},
        )
        resp.raise_for_status()

    return token_row.gmail_email
