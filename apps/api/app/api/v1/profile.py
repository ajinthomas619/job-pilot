import io
import uuid
import xml.etree.ElementTree as ET
import zipfile

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pypdf import PdfReader
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Permission, require_permission
from app.core.db import get_db
from app.core.storage import S3Storage, get_storage
from app.models.profile import Certificate, Profile, ResumeVersion, ScreeningAnswer
from app.models.user import User
from app.schemas.common import MessageResponse
from app.schemas.profile import (
    CertificateCreate,
    CertificateRead,
    CertificateUpdate,
    EducationItem,
    ProfileRead,
    ProfileUpdate,
    ResumeVersionRead,
    ResumeVersionUpdate,
    ScreeningAnswerCreate,
    ScreeningAnswerRead,
    ScreeningAnswerUpdate,
    SkillExperienceItem,
    WorkAuthorizationItem,
    WorkExperienceItem,
)
from app.services.matching import compute_embedding
from app.services.resume_parser import apply_extracted_profile, extract_resume_profile

router = APIRouter(prefix="/profile", tags=["profile"])


def _to_profile_read(profile: Profile) -> ProfileRead:
    return ProfileRead(
        id=profile.id,
        user_id=profile.user_id,
        full_name=profile.full_name,
        headline=profile.headline,
        years_of_experience=profile.years_of_experience,
        avatar_data_url=profile.avatar_data_url,
        email=profile.email,
        phone=profile.phone,
        location=profile.location,
        target_regions=list(profile.target_regions),
        remote_only=profile.remote_only,
        relocation_ok=profile.relocation_ok,
        github_url=profile.github_url,
        linkedin_url=profile.linkedin_url,
        portfolio_url=profile.portfolio_url,
        notice_period_days=profile.notice_period_days,
        current_salary=profile.current_salary,
        expected_salary_min=profile.expected_salary_min,
        expected_salary_max=profile.expected_salary_max,
        salary_currency=profile.salary_currency,
        work_authorizations=[
            WorkAuthorizationItem.model_validate(item) for item in profile.work_authorizations
        ],
        skills=[SkillExperienceItem.model_validate(item) for item in profile.skills],
        work_experiences=[
            WorkExperienceItem.model_validate(item) for item in profile.work_experiences
        ],
        educations=[EducationItem.model_validate(item) for item in profile.educations],
        summary=profile.summary,
        updated_at=profile.updated_at,
    )


@router.get("", response_model=ProfileRead)
async def get_profile(
    current: tuple[User, Profile] = Depends(require_permission(Permission.PROFILE_READ)),
) -> ProfileRead:
    _, profile = current
    return _to_profile_read(profile)


@router.put("", response_model=ProfileRead)
async def update_profile(
    payload: ProfileUpdate,
    current: tuple[User, Profile] = Depends(require_permission(Permission.PROFILE_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> ProfileRead:
    _, profile = current
    profile.full_name = payload.full_name
    profile.headline = payload.headline
    profile.years_of_experience = payload.years_of_experience
    profile.avatar_data_url = payload.avatar_data_url
    profile.email = payload.email
    profile.phone = payload.phone
    profile.location = payload.location
    profile.target_regions = payload.target_regions
    profile.remote_only = payload.remote_only
    profile.relocation_ok = payload.relocation_ok
    profile.github_url = payload.github_url
    profile.linkedin_url = payload.linkedin_url
    profile.portfolio_url = payload.portfolio_url
    profile.notice_period_days = payload.notice_period_days
    profile.current_salary = payload.current_salary
    profile.expected_salary_min = payload.expected_salary_min
    profile.expected_salary_max = payload.expected_salary_max
    profile.salary_currency = payload.salary_currency.upper()
    profile.work_authorizations = [item.model_dump() for item in payload.work_authorizations]
    profile.skills = [item.model_dump() for item in payload.skills]
    profile.work_experiences = [item.model_dump() for item in payload.work_experiences]
    profile.educations = [item.model_dump() for item in payload.educations]
    profile.summary = payload.summary

    skills_str = ", ".join(f"{s.name} ({s.years}y)" for s in payload.skills)
    emb_text = f"{payload.full_name}\n{payload.headline}\n{payload.summary}\nSkills: {skills_str}\n{payload.location}"
    profile.embedding = await compute_embedding(emb_text)

    await db.commit()
    await db.refresh(profile)
    return _to_profile_read(profile)


@router.delete("", response_model=ProfileRead)
async def reset_profile(
    current: tuple[User, Profile] = Depends(require_permission(Permission.PROFILE_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> ProfileRead:
    """Reset candidate profile fields and clear user-owned resumes, certificates, and answers."""
    user, profile = current
    profile.full_name = ""
    profile.headline = ""
    profile.years_of_experience = None
    profile.avatar_data_url = None
    profile.email = user.email
    profile.phone = ""
    profile.location = ""
    profile.target_regions = []
    profile.remote_only = False
    profile.relocation_ok = True
    profile.github_url = None
    profile.linkedin_url = None
    profile.portfolio_url = None
    profile.notice_period_days = None
    profile.current_salary = None
    profile.expected_salary_min = None
    profile.expected_salary_max = None
    profile.salary_currency = "USD"
    profile.work_authorizations = []
    profile.skills = []
    profile.work_experiences = []
    profile.educations = []
    profile.summary = ""
    profile.embedding = None

    await db.execute(delete(ResumeVersion).where(ResumeVersion.user_id == user.id))
    await db.execute(delete(Certificate).where(Certificate.user_id == user.id))
    await db.execute(delete(ScreeningAnswer).where(ScreeningAnswer.user_id == user.id))
    await db.commit()
    await db.refresh(profile)
    return _to_profile_read(profile)


@router.get("/resumes", response_model=list[ResumeVersionRead])
async def list_resumes(
    current: tuple[User, Profile] = Depends(require_permission(Permission.PROFILE_READ)),
    db: AsyncSession = Depends(get_db),
) -> list[ResumeVersionRead]:
    user, _ = current
    res = await db.execute(
        select(ResumeVersion)
        .where(ResumeVersion.user_id == user.id)
        .order_by(ResumeVersion.created_at.desc())
    )
    return [ResumeVersionRead.model_validate(r) for r in res.scalars().all()]


@router.post("/resumes", response_model=ResumeVersionRead)
async def upload_resume(
    label: str = Form(...),
    is_default: bool = Form(default=False),
    file: UploadFile = File(...),
    current: tuple[User, Profile] = Depends(require_permission(Permission.PROFILE_WRITE)),
    db: AsyncSession = Depends(get_db),
    storage: S3Storage = Depends(get_storage),
) -> ResumeVersionRead:
    user, profile = current
    raw_bytes = await file.read()
    filename = file.filename or "resume.pdf"
    content_type = file.content_type or "application/pdf"
    key = f"users/{user.id}/resumes/{uuid.uuid4()}-{filename}"
    await storage.upload_bytes(key=key, data=raw_bytes, content_type=content_type)

    if is_default:
        await db.execute(
            update(ResumeVersion)
            .where(ResumeVersion.user_id == user.id)
            .values(is_default=False)
        )

    extracted = ""
    if "pdf" in content_type or filename.lower().endswith(".pdf"):
        try:
            reader = PdfReader(io.BytesIO(raw_bytes))
            text_parts: list[str] = []
            uris: list[str] = []
            for page in reader.pages:
                page_text = page.extract_text() or ""
                if page_text:
                    text_parts.append(page_text)
                annots = page.get("/Annots")
                if annots:
                    for annot_ref in annots:
                        annot_obj = annot_ref.get_object()
                        action = annot_obj.get("/A") if hasattr(annot_obj, "get") else None
                        uri = action.get("/URI") if action and hasattr(action, "get") else None
                        if uri:
                            uri_str = str(uri).strip()
                            if uri_str and uri_str not in uris:
                                uris.append(uri_str)
            combined = "\n".join(text_parts)
            if uris:
                combined = f"{combined}\n\nLinks:\n" + "\n".join(uris)
            extracted = combined[:12000]
        except Exception:
            extracted = ""
    elif "text" in content_type or filename.lower().endswith(".txt"):
        extracted = raw_bytes.decode("utf-8", errors="ignore")[:12000]
    elif (
        "wordprocessingml" in content_type
        or filename.lower().endswith(".docx")
    ):
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                xml_bytes = zf.read("word/document.xml")
                rels_bytes = (
                    zf.read("word/_rels/document.xml.rels")
                    if "word/_rels/document.xml.rels" in zf.namelist()
                    else b""
                )
            root = ET.fromstring(xml_bytes)
            paragraphs = [
                "".join(node.text or "" for node in p.iter() if node.text)
                for p in root.iter()
                if p.tag.endswith("}p")
            ]
            docx_uris: list[str] = []
            if rels_bytes:
                rels_root = ET.fromstring(rels_bytes)
                for rel in rels_root.iter():
                    target = rel.attrib.get("Target", "").strip()
                    if target.startswith(("http://", "https://")) and target not in docx_uris:
                        docx_uris.append(target)
            combined_docx = "\n".join(line.strip() for line in paragraphs if line.strip())
            if docx_uris:
                combined_docx = f"{combined_docx}\n\nLinks:\n" + "\n".join(docx_uris)
            extracted = combined_docx[:12000]
        except Exception:
            extracted = ""

    resume = ResumeVersion(
        user_id=user.id,
        profile_id=profile.id,
        label=label,
        file_key=key,
        file_name=filename,
        content_type=content_type,
        extracted_text=extracted,
        is_default=is_default,
    )
    db.add(resume)
    if extracted:
        parsed_profile = await extract_resume_profile(extracted)
        apply_extracted_profile(profile, parsed_profile)

    if is_default and extracted:
        skills_str = ", ".join(f"{s.get('name', '')} ({s.get('years', 0)}y)" for s in profile.skills)
        profile.embedding = await compute_embedding(
            f"{profile.full_name}\n{profile.headline}\n{profile.summary}\n{skills_str}\n{extracted[:4000]}"
        )
    await db.commit()
    await db.refresh(resume)
    return ResumeVersionRead.model_validate(resume)


@router.patch("/resumes/{resume_id}", response_model=ResumeVersionRead)
async def update_resume(
    resume_id: str,
    payload: ResumeVersionUpdate,
    current: tuple[User, Profile] = Depends(require_permission(Permission.PROFILE_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> ResumeVersionRead:
    user, profile = current
    res = await db.execute(
        select(ResumeVersion).where(
            ResumeVersion.id == resume_id, ResumeVersion.user_id == user.id
        )
    )
    resume = res.scalar_one_or_none()
    if resume is None:
        raise HTTPException(status_code=404, detail="Resume not found")

    if payload.label is not None:
        resume.label = payload.label.strip() or resume.label
    if payload.is_default is not None:
        if payload.is_default:
            await db.execute(
                update(ResumeVersion)
                .where(ResumeVersion.user_id == user.id)
                .values(is_default=False)
            )
            if resume.extracted_text:
                skills_str = ", ".join(
                    f"{s.get('name', '')} ({s.get('years', 0)}y)" for s in profile.skills
                )
                profile.embedding = await compute_embedding(
                    f"{profile.full_name}\n{profile.summary}\n{skills_str}\n{resume.extracted_text[:4000]}"
                )
        resume.is_default = payload.is_default

    await db.commit()
    await db.refresh(resume)
    return ResumeVersionRead.model_validate(resume)


@router.delete("/resumes/{resume_id}", response_model=MessageResponse)
async def delete_resume(
    resume_id: str,
    current: tuple[User, Profile] = Depends(require_permission(Permission.PROFILE_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    user, _ = current
    res = await db.execute(
        select(ResumeVersion).where(
            ResumeVersion.id == resume_id, ResumeVersion.user_id == user.id
        )
    )
    resume = res.scalar_one_or_none()
    if resume is None:
        raise HTTPException(status_code=404, detail="Resume not found")
    was_default = resume.is_default
    await db.delete(resume)
    await db.flush()
    if was_default:
        next_res = await db.execute(
            select(ResumeVersion)
            .where(ResumeVersion.user_id == user.id)
            .order_by(ResumeVersion.created_at.desc())
            .limit(1)
        )
        next_resume = next_res.scalar_one_or_none()
        if next_resume is not None:
            next_resume.is_default = True
    await db.commit()
    return MessageResponse(message="Resume deleted")


@router.get("/certificates", response_model=list[CertificateRead])
async def list_certificates(
    current: tuple[User, Profile] = Depends(require_permission(Permission.PROFILE_READ)),
    db: AsyncSession = Depends(get_db),
) -> list[CertificateRead]:
    user, _ = current
    res = await db.execute(
        select(Certificate)
        .where(Certificate.user_id == user.id)
        .order_by(Certificate.created_at.desc())
    )
    return [CertificateRead.model_validate(c) for c in res.scalars().all()]


@router.post("/certificates", response_model=CertificateRead)
async def create_certificate(
    payload: CertificateCreate,
    current: tuple[User, Profile] = Depends(require_permission(Permission.PROFILE_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> CertificateRead:
    user, profile = current
    cert = Certificate(
        user_id=user.id,
        profile_id=profile.id,
        name=payload.name,
        issuer=payload.issuer,
        issued_year=payload.issued_year,
        credential_url=payload.credential_url,
    )
    db.add(cert)
    await db.commit()
    await db.refresh(cert)
    return CertificateRead.model_validate(cert)


@router.patch("/certificates/{cert_id}", response_model=CertificateRead)
async def update_certificate(
    cert_id: str,
    payload: CertificateUpdate,
    current: tuple[User, Profile] = Depends(require_permission(Permission.PROFILE_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> CertificateRead:
    user, _ = current
    res = await db.execute(
        select(Certificate).where(Certificate.id == cert_id, Certificate.user_id == user.id)
    )
    cert = res.scalar_one_or_none()
    if cert is None:
        raise HTTPException(status_code=404, detail="Certificate not found")
    if payload.name is not None:
        cert.name = payload.name
    if payload.issuer is not None:
        cert.issuer = payload.issuer
    if payload.issued_year is not None:
        cert.issued_year = payload.issued_year
    if payload.credential_url is not None:
        cert.credential_url = payload.credential_url
    await db.commit()
    await db.refresh(cert)
    return CertificateRead.model_validate(cert)


@router.delete("/certificates/{cert_id}", response_model=MessageResponse)
async def delete_certificate(
    cert_id: str,
    current: tuple[User, Profile] = Depends(require_permission(Permission.PROFILE_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    user, _ = current
    res = await db.execute(
        select(Certificate).where(Certificate.id == cert_id, Certificate.user_id == user.id)
    )
    cert = res.scalar_one_or_none()
    if cert is None:
        raise HTTPException(status_code=404, detail="Certificate not found")
    await db.delete(cert)
    await db.commit()
    return MessageResponse(message="Certificate deleted")


@router.get("/screening-answers", response_model=list[ScreeningAnswerRead])
async def list_screening_answers(
    current: tuple[User, Profile] = Depends(require_permission(Permission.PROFILE_READ)),
    db: AsyncSession = Depends(get_db),
) -> list[ScreeningAnswerRead]:
    user, _ = current
    res = await db.execute(
        select(ScreeningAnswer)
        .where(ScreeningAnswer.user_id == user.id)
        .order_by(ScreeningAnswer.created_at.desc())
    )
    return [ScreeningAnswerRead.model_validate(a) for a in res.scalars().all()]


@router.post("/screening-answers", response_model=ScreeningAnswerRead)
async def create_screening_answer(
    payload: ScreeningAnswerCreate,
    current: tuple[User, Profile] = Depends(require_permission(Permission.PROFILE_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> ScreeningAnswerRead:
    user, profile = current
    answer = ScreeningAnswer(
        user_id=user.id,
        profile_id=profile.id,
        question_key=payload.question_key,
        question_label=payload.question_label,
        answer_text=payload.answer_text,
    )
    db.add(answer)
    await db.commit()
    await db.refresh(answer)
    return ScreeningAnswerRead.model_validate(answer)


@router.patch("/screening-answers/{answer_id}", response_model=ScreeningAnswerRead)
async def update_screening_answer(
    answer_id: str,
    payload: ScreeningAnswerUpdate,
    current: tuple[User, Profile] = Depends(require_permission(Permission.PROFILE_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> ScreeningAnswerRead:
    user, _ = current
    res = await db.execute(
        select(ScreeningAnswer).where(
            ScreeningAnswer.id == answer_id, ScreeningAnswer.user_id == user.id
        )
    )
    answer = res.scalar_one_or_none()
    if answer is None:
        raise HTTPException(status_code=404, detail="Screening answer not found")
    if payload.question_key is not None:
        answer.question_key = payload.question_key
    if payload.question_label is not None:
        answer.question_label = payload.question_label
    if payload.answer_text is not None:
        answer.answer_text = payload.answer_text
    await db.commit()
    await db.refresh(answer)
    return ScreeningAnswerRead.model_validate(answer)


@router.delete("/screening-answers/{answer_id}", response_model=MessageResponse)
async def delete_screening_answer(
    answer_id: str,
    current: tuple[User, Profile] = Depends(require_permission(Permission.PROFILE_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    user, _ = current
    res = await db.execute(
        select(ScreeningAnswer).where(
            ScreeningAnswer.id == answer_id, ScreeningAnswer.user_id == user.id
        )
    )
    answer = res.scalar_one_or_none()
    if answer is None:
        raise HTTPException(status_code=404, detail="Screening answer not found")
    await db.delete(answer)
    await db.commit()
    return MessageResponse(message="Screening answer deleted")
