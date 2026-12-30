from urllib.parse import urlencode

from fastapi import APIRouter, Cookie, Depends, HTTPException, Query, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import (
    REFRESH_COOKIE_NAME,
    REFRESH_TOKEN_TTL_DAYS,
    Permission,
    get_current_user,
    hash_password,
    issue_token_pair,
    require_permission,
    revoke_all_user_tokens,
    revoke_refresh_token,
    rotate_refresh_token,
    verify_password,
)
from app.core.config import get_settings
from app.core.db import get_db
from app.models.gmail_oauth import GmailOAuthToken
from app.models.profile import Profile
from app.models.user import User
from app.schemas.auth import (
    AuthLoginRequest,
    AuthRefreshRequest,
    AuthRegisterRequest,
    AuthTokenResponse,
    GoogleOAuthAuthorizeResponse,
    GoogleOAuthStatusResponse,
    UserRole,
    UserRoleUpdate,
    UserSettingsRead,
    UserSettingsUpdate,
)
from app.schemas.common import MessageResponse
from app.services.gmail_oauth import (
    build_google_authorize_url,
    exchange_google_code,
    is_google_oauth_configured,
)
from app.services.subscriptions import ensure_default_subscriptions

router = APIRouter(prefix="/auth", tags=["auth"])


def _set_refresh_cookie(response: Response, refresh_token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=refresh_token,
        httponly=True,
        samesite="lax",
        secure=not settings.dev_mode,
        path="/api/v1/auth",
        max_age=REFRESH_TOKEN_TTL_DAYS * 86400,
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(key=REFRESH_COOKIE_NAME, path="/api/v1/auth")


def _build_token_response(
    user: User, access_token: str, refresh_token: str, ttl: int
) -> AuthTokenResponse:
    return AuthTokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in_seconds=ttl,
        user_id=user.id,
        email=user.email,
        role=UserRole(user.role),
    )


@router.post("/register", response_model=AuthTokenResponse)
async def register(
    payload: AuthRegisterRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> AuthTokenResponse:
    email = payload.email.strip().lower()
    existing = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(status_code=409, detail="Email already registered")

    total_users = (await db.scalar(select(func.count(User.id)))) or 0
    assigned_role = UserRole.ADMIN.value if total_users == 0 else UserRole.USER.value

    user = User(
        email=email,
        hashed_password=hash_password(payload.password),
        role=assigned_role,
        auto_apply_enabled=False,
        daily_apply_limit=10,
    )
    db.add(user)
    await db.flush()

    profile = Profile(user_id=user.id, email=email)
    db.add(profile)
    await db.commit()
    await db.refresh(user)
    await ensure_default_subscriptions(db, user.id)

    access_token, refresh_token, ttl = await issue_token_pair(db, user)
    _set_refresh_cookie(response, refresh_token)
    return _build_token_response(user, access_token, refresh_token, ttl)


@router.post("/login", response_model=AuthTokenResponse)
async def login(
    payload: AuthLoginRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> AuthTokenResponse:
    email = payload.email.strip().lower()
    user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if user is None or not verify_password(payload.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    access_token, refresh_token, ttl = await issue_token_pair(db, user)
    _set_refresh_cookie(response, refresh_token)
    return _build_token_response(user, access_token, refresh_token, ttl)


@router.post("/refresh", response_model=AuthTokenResponse)
async def refresh_tokens(
    response: Response,
    payload: AuthRefreshRequest | None = None,
    refresh_cookie: str | None = Cookie(default=None, alias=REFRESH_COOKIE_NAME),
    db: AsyncSession = Depends(get_db),
) -> AuthTokenResponse:
    raw_token = (payload.refresh_token if payload else None) or refresh_cookie
    if not raw_token:
        raise HTTPException(status_code=401, detail="Refresh token required")

    user, access_token, refresh_token, ttl = await rotate_refresh_token(db, raw_token)
    _set_refresh_cookie(response, refresh_token)
    return _build_token_response(user, access_token, refresh_token, ttl)


@router.post("/logout", response_model=MessageResponse)
async def logout(
    response: Response,
    payload: AuthRefreshRequest | None = None,
    refresh_cookie: str | None = Cookie(default=None, alias=REFRESH_COOKIE_NAME),
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    raw_token = (payload.refresh_token if payload else None) or refresh_cookie
    if raw_token:
        await revoke_refresh_token(db, raw_token)
    _clear_refresh_cookie(response)
    return MessageResponse(message="Logged out")


@router.post("/logout-all", response_model=MessageResponse)
async def logout_all_sessions(
    response: Response,
    current: tuple[User, Profile] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    user, _ = current
    await revoke_all_user_tokens(db, user.id)
    _clear_refresh_cookie(response)
    return MessageResponse(message="All sessions revoked")


@router.get("/me", response_model=UserSettingsRead)
async def get_me(
    current: tuple[User, Profile] = Depends(get_current_user),
) -> UserSettingsRead:
    user, _ = current
    return UserSettingsRead.model_validate(user)


@router.patch("/settings", response_model=UserSettingsRead)
async def update_user_settings(
    payload: UserSettingsUpdate,
    current: tuple[User, Profile] = Depends(require_permission(Permission.PROFILE_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> UserSettingsRead:
    user, _ = current
    if payload.auto_apply_enabled is not None:
        user.auto_apply_enabled = payload.auto_apply_enabled
    if payload.daily_apply_limit is not None:
        user.daily_apply_limit = payload.daily_apply_limit
    if payload.auto_apply_role_domains is not None:
        user.auto_apply_role_domains = [d.value for d in payload.auto_apply_role_domains]
    if payload.auto_apply_role_categories is not None:
        user.auto_apply_role_categories = [c.value for c in payload.auto_apply_role_categories]
    await db.commit()
    await db.refresh(user)
    return UserSettingsRead.model_validate(user)


@router.get("/users", response_model=list[UserSettingsRead])
async def list_users_admin(
    _admin: tuple[User, Profile] = Depends(require_permission(Permission.USERS_READ)),
    db: AsyncSession = Depends(get_db),
) -> list[UserSettingsRead]:
    users_result = await db.execute(select(User).order_by(User.created_at.desc()))
    return [UserSettingsRead.model_validate(u) for u in users_result.scalars().all()]


@router.patch("/users/{user_id}/role", response_model=UserSettingsRead)
async def update_user_role_admin(
    user_id: str,
    payload: UserRoleUpdate,
    _admin: tuple[User, Profile] = Depends(require_permission(Permission.USERS_MANAGE)),
    db: AsyncSession = Depends(get_db),
) -> UserSettingsRead:
    target = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")
    target.role = payload.role.value
    await db.commit()
    await db.refresh(target)
    return UserSettingsRead.model_validate(target)


@router.get("/google/status", response_model=GoogleOAuthStatusResponse)
async def get_google_oauth_status(
    current: tuple[User, Profile] = Depends(require_permission(Permission.PROFILE_READ)),
    db: AsyncSession = Depends(get_db),
) -> GoogleOAuthStatusResponse:
    user, _ = current
    token_row = (
        await db.execute(select(GmailOAuthToken).where(GmailOAuthToken.user_id == user.id))
    ).scalar_one_or_none()
    return GoogleOAuthStatusResponse(
        configured=is_google_oauth_configured(),
        connected=token_row is not None,
        gmail_email=token_row.gmail_email if token_row is not None else None,
    )


@router.get("/google/authorize", response_model=GoogleOAuthAuthorizeResponse)
async def authorize_google_oauth(
    current: tuple[User, Profile] = Depends(require_permission(Permission.PROFILE_WRITE)),
) -> GoogleOAuthAuthorizeResponse:
    user, _ = current
    try:
        url = build_google_authorize_url(user.id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return GoogleOAuthAuthorizeResponse(authorize_url=url)


@router.get("/google/callback")
async def google_oauth_callback(
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    settings = get_settings()
    base_redirect = f"{settings.frontend_url.rstrip('/')}/settings"
    if error or not code or not state:
        params = urlencode({"gmail": "error", "reason": error or "missing_code_or_state"})
        return RedirectResponse(url=f"{base_redirect}?{params}")

    try:
        await exchange_google_code(db, code, state)
    except Exception as exc:
        params = urlencode({"gmail": "error", "reason": str(exc)[:120]})
        return RedirectResponse(url=f"{base_redirect}?{params}")

    return RedirectResponse(url=f"{base_redirect}?gmail=connected")


@router.delete("/google", response_model=MessageResponse)
async def disconnect_google_oauth(
    current: tuple[User, Profile] = Depends(require_permission(Permission.PROFILE_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    user, _ = current
    token_row = (
        await db.execute(select(GmailOAuthToken).where(GmailOAuthToken.user_id == user.id))
    ).scalar_one_or_none()
    if token_row is not None:
        await db.delete(token_row)
        await db.commit()
    return MessageResponse(message="Disconnected Gmail OAuth")
