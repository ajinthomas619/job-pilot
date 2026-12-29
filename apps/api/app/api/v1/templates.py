from fastapi import APIRouter, Depends, HTTPException
from jinja2 import TemplateError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Permission, require_permission
from app.core.db import get_db
from app.models.profile import Profile
from app.models.template import EmailTemplate
from app.models.user import User
from app.schemas.common import MessageResponse
from app.schemas.template import (
    EmailTemplateCreate,
    EmailTemplateRead,
    EmailTemplateUpdate,
    PresetEmailTemplateRead,
)
from app.services.template_presets import list_preset_templates
from app.services.templates import (
    DEFAULT_BODY_TEMPLATE,
    DEFAULT_SUBJECT_TEMPLATE,
    DEFAULT_TEMPLATE_NAME,
    validate_template_syntax,
)

router = APIRouter(prefix="/templates", tags=["templates"])


@router.get("/presets", response_model=list[PresetEmailTemplateRead])
async def get_template_presets(
    _current: tuple[User, Profile] = Depends(require_permission(Permission.TEMPLATES_READ)),
) -> list[PresetEmailTemplateRead]:
    """Return predefined email templates users can load, customize, or set as default."""
    return list_preset_templates()


@router.get("", response_model=list[EmailTemplateRead])
async def list_templates(
    current: tuple[User, Profile] = Depends(require_permission(Permission.TEMPLATES_READ)),
    db: AsyncSession = Depends(get_db),
) -> list[EmailTemplateRead]:
    user, _ = current
    res = await db.execute(
        select(EmailTemplate)
        .where(EmailTemplate.user_id == user.id)
        .order_by(EmailTemplate.created_at.desc())
    )
    items = list(res.scalars().all())
    if not items:
        default_tpl = EmailTemplate(
            user_id=user.id,
            name=DEFAULT_TEMPLATE_NAME,
            subject_template=DEFAULT_SUBJECT_TEMPLATE,
            body_template=DEFAULT_BODY_TEMPLATE,
            is_default=True,
        )
        db.add(default_tpl)
        await db.commit()
        await db.refresh(default_tpl)
        items = [default_tpl]
    return [EmailTemplateRead.model_validate(t) for t in items]


@router.post("", response_model=EmailTemplateRead)
async def create_template(
    payload: EmailTemplateCreate,
    current: tuple[User, Profile] = Depends(require_permission(Permission.TEMPLATES_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> EmailTemplateRead:
    user, _ = current
    name = payload.name.strip()
    subject_tpl = payload.subject_template.strip()
    body_tpl = payload.body_template.strip()
    if not name or not subject_tpl or not body_tpl:
        raise HTTPException(
            status_code=422,
            detail="Template name, subject, and body must not be blank.",
        )
    try:
        validate_template_syntax(subject_tpl, body_tpl)
    except TemplateError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid Jinja2 syntax: {exc}") from exc

    if payload.is_default:
        await db.execute(
            update(EmailTemplate)
            .where(EmailTemplate.user_id == user.id)
            .values(is_default=False)
        )

    tpl = EmailTemplate(
        user_id=user.id,
        name=name,
        subject_template=subject_tpl,
        body_template=body_tpl,
        is_default=payload.is_default,
    )
    db.add(tpl)
    await db.commit()
    await db.refresh(tpl)
    return EmailTemplateRead.model_validate(tpl)


@router.patch("/{template_id}", response_model=EmailTemplateRead)
async def update_template(
    template_id: str,
    payload: EmailTemplateUpdate,
    current: tuple[User, Profile] = Depends(require_permission(Permission.TEMPLATES_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> EmailTemplateRead:
    user, _ = current
    res = await db.execute(
        select(EmailTemplate).where(
            EmailTemplate.id == template_id, EmailTemplate.user_id == user.id
        )
    )
    tpl = res.scalar_one_or_none()
    if tpl is None:
        raise HTTPException(status_code=404, detail="Template not found")

    new_subj = (
        payload.subject_template.strip()
        if payload.subject_template is not None
        else tpl.subject_template
    )
    new_body = (
        payload.body_template.strip() if payload.body_template is not None else tpl.body_template
    )
    new_name = payload.name.strip() if payload.name is not None else tpl.name
    if not new_name or not new_subj or not new_body:
        raise HTTPException(
            status_code=422,
            detail="Template name, subject, and body must not be blank.",
        )
    try:
        validate_template_syntax(new_subj, new_body)
    except TemplateError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid Jinja2 syntax: {exc}") from exc

    tpl.name = new_name
    tpl.subject_template = new_subj
    tpl.body_template = new_body
    if payload.is_default is not None:
        if payload.is_default:
            await db.execute(
                update(EmailTemplate)
                .where(EmailTemplate.user_id == user.id)
                .values(is_default=False)
            )
        tpl.is_default = payload.is_default

    await db.commit()
    await db.refresh(tpl)
    return EmailTemplateRead.model_validate(tpl)


@router.delete("/{template_id}", response_model=MessageResponse)
async def delete_template(
    template_id: str,
    current: tuple[User, Profile] = Depends(require_permission(Permission.TEMPLATES_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    user, _ = current
    res = await db.execute(
        select(EmailTemplate).where(
            EmailTemplate.id == template_id, EmailTemplate.user_id == user.id
        )
    )
    tpl = res.scalar_one_or_none()
    if tpl is None:
        raise HTTPException(status_code=404, detail="Template not found")
    was_default = tpl.is_default
    await db.delete(tpl)
    await db.flush()
    if was_default:
        next_res = await db.execute(
            select(EmailTemplate)
            .where(EmailTemplate.user_id == user.id)
            .order_by(EmailTemplate.created_at.desc())
            .limit(1)
        )
        next_tpl = next_res.scalar_one_or_none()
        if next_tpl is not None:
            next_tpl.is_default = True
    await db.commit()
    return MessageResponse(message="Template deleted")
