import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from fastapi import Depends, Header, HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.constants import TokenType
from app.core.db import get_db
from app.models.profile import Profile
from app.models.token import RefreshToken
from app.models.user import User
from app.schemas.auth import UserRole

ACCESS_TOKEN_TTL_SECONDS = 900  # 15 minutes
REFRESH_TOKEN_TTL_DAYS = 30
REFRESH_COOKIE_NAME = "jobpilot_refresh_token"


class Permission(StrEnum):
    PROFILE_READ = "profile:read"
    PROFILE_WRITE = "profile:write"
    JOBS_READ = "jobs:read"
    JOBS_WRITE = "jobs:write"
    APPLICATIONS_READ = "applications:read"
    APPLICATIONS_WRITE = "applications:write"
    TEMPLATES_READ = "templates:read"
    TEMPLATES_WRITE = "templates:write"
    PIPELINE_RUN = "pipeline:run"
    USERS_READ = "users:read"
    USERS_MANAGE = "users:manage"


_STANDARD_USER_PERMISSIONS: set[Permission] = {
    Permission.PROFILE_READ,
    Permission.PROFILE_WRITE,
    Permission.JOBS_READ,
    Permission.JOBS_WRITE,
    Permission.APPLICATIONS_READ,
    Permission.APPLICATIONS_WRITE,
    Permission.TEMPLATES_READ,
    Permission.TEMPLATES_WRITE,
    Permission.PIPELINE_RUN,
}

ROLE_PERMISSIONS: dict[UserRole, set[Permission]] = {
    UserRole.USER: _STANDARD_USER_PERMISSIONS,
    UserRole.ADMIN: {
        *_STANDARD_USER_PERMISSIONS,
        Permission.USERS_READ,
        Permission.USERS_MANAGE,
    },
}


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100_000)
    return f"{base64.urlsafe_b64encode(salt).decode()}:{base64.urlsafe_b64encode(dk).decode()}"


def verify_password(password: str, stored_hash: str) -> bool:
    if ":" not in stored_hash:
        return False
    salt_b64, dk_b64 = stored_hash.split(":", 1)
    salt = base64.urlsafe_b64decode(salt_b64.encode())
    expected = base64.urlsafe_b64decode(dk_b64.encode())
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100_000)
    return hmac.compare_digest(actual, expected)


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    pad = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + pad)


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_access_token(
    user_id: str,
    email: str,
    role: str = UserRole.USER.value,
    expires_in_seconds: int = ACCESS_TOKEN_TTL_SECONDS,
) -> str:
    settings = get_settings()
    header = _b64url(json.dumps({"alg": "HS256", "typ": "JWT"}).encode("utf-8"))
    payload = _b64url(
        json.dumps(
            {
                "sub": user_id,
                "email": email,
                "role": role,
                "type": TokenType.ACCESS.value,
                "exp": int(time.time()) + expires_in_seconds,
            }
        ).encode("utf-8")
    )
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = hmac.new(settings.secret_key.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64url(sig)}"


def decode_access_token(token: str) -> dict[str, object]:
    settings = get_settings()
    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError("Invalid token format")
    signing_input = f"{parts[0]}.{parts[1]}".encode("ascii")
    expected_sig = hmac.new(
        settings.secret_key.encode("utf-8"), signing_input, hashlib.sha256
    ).digest()
    actual_sig = _b64url_decode(parts[2])
    if not hmac.compare_digest(expected_sig, actual_sig):
        raise ValueError("Invalid token signature")
    payload: dict[str, object] = json.loads(_b64url_decode(parts[1]).decode("utf-8"))
    if payload.get("type") != TokenType.ACCESS.value:
        raise ValueError("Invalid token type")
    exp = payload.get("exp")
    if not isinstance(exp, int) or exp < int(time.time()):
        raise ValueError("Token expired")
    return payload


async def issue_token_pair(
    db: AsyncSession,
    user: User,
) -> tuple[str, str, int]:
    access_token = create_access_token(user.id, user.email, user.role)
    raw_refresh = secrets.token_urlsafe(48)
    refresh_row = RefreshToken(
        user_id=user.id,
        token_hash=_hash_token(raw_refresh),
        expires_at=datetime.now(UTC) + timedelta(days=REFRESH_TOKEN_TTL_DAYS),
    )
    db.add(refresh_row)
    await db.commit()
    return access_token, raw_refresh, ACCESS_TOKEN_TTL_SECONDS


async def rotate_refresh_token(
    db: AsyncSession,
    raw_refresh_token: str,
) -> tuple[User, str, str, int]:
    token_hash = _hash_token(raw_refresh_token)
    row = (
        await db.execute(select(RefreshToken).where(RefreshToken.token_hash == token_hash))
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=401, detail="Invalid refresh token")

    if row.revoked:
        await db.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == row.user_id)
            .values(revoked=True)
        )
        await db.commit()
        raise HTTPException(status_code=401, detail="Refresh token already used")

    expires_at = (
        row.expires_at.replace(tzinfo=UTC) if row.expires_at.tzinfo is None else row.expires_at
    )
    if expires_at <= datetime.now(UTC):
        row.revoked = True
        await db.commit()
        raise HTTPException(status_code=401, detail="Refresh token expired")

    user = (await db.execute(select(User).where(User.id == row.user_id))).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=401, detail="User not found")

    row.revoked = True
    access_token, new_refresh, ttl = await issue_token_pair(db, user)
    return user, access_token, new_refresh, ttl


async def revoke_refresh_token(db: AsyncSession, raw_refresh_token: str) -> None:
    token_hash = _hash_token(raw_refresh_token)
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.token_hash == token_hash)
        .values(revoked=True)
    )
    await db.commit()


async def revoke_all_user_tokens(db: AsyncSession, user_id: str) -> None:
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id)
        .values(revoked=True)
    )
    await db.commit()


async def get_current_user(
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> tuple[User, Profile]:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Authentication required")

    token = authorization.removeprefix("Bearer ").strip()
    try:
        claims = decode_access_token(token)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc

    user_id = claims.get("sub")
    if not isinstance(user_id, str):
        raise HTTPException(status_code=401, detail="Invalid token subject")

    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=401, detail="User not found")

    profile = (
        await db.execute(select(Profile).where(Profile.user_id == user.id))
    ).scalar_one_or_none()
    if profile is None:
        profile = Profile(user_id=user.id, email=user.email)
        db.add(profile)
        await db.commit()
        await db.refresh(profile)

    return user, profile


def has_permission(user: User, permission: Permission) -> bool:
    try:
        role = UserRole(user.role)
    except ValueError:
        return False
    return permission in ROLE_PERMISSIONS.get(role, set())


def require_permission(
    permission: Permission,
) -> Callable[[tuple[User, Profile]], Coroutine[Any, Any, tuple[User, Profile]]]:
    async def _dependency(
        current: tuple[User, Profile] = Depends(get_current_user),
    ) -> tuple[User, Profile]:
        user, _ = current
        if not has_permission(user, permission):
            raise HTTPException(status_code=403, detail=f"Missing permission: {permission.value}")
        return current

    return _dependency
