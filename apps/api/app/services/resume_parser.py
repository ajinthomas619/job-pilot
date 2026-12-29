from dataclasses import dataclass
import json
import re

from app.models.profile import Profile
from app.services.llm import generate_chat_completion

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{2,4}\)?[\s.-]?)?\d{3,5}[\s.-]?\d{4,5}")
_URL_RE = re.compile(r"https?://[^\s<>()\"']+|(?:github\.com|linkedin\.com)/[^\s<>()\"']+", re.I)
_YEARS_RE = re.compile(
    r"(?:over\s+)?(\d+(?:\.\d+)?)\+?\s*(?:years?|yrs?)(?:\s+of)?\s+(?:experience|exp)",
    re.I,
)

_KNOWN_SKILLS: tuple[str, ...] = (
    "Node.js",
    "NestJS",
    "TypeScript",
    "JavaScript",
    "Python",
    "FastAPI",
    "Django",
    "Flask",
    "React",
    "Next.js",
    "Vue",
    "Angular",
    "PostgreSQL",
    "MongoDB",
    "MySQL",
    "Redis",
    "Docker",
    "Kubernetes",
    "AWS",
    "GCP",
    "Azure",
    "GraphQL",
    "REST",
    "Microservices",
    "Kafka",
    "RabbitMQ",
    "Celery",
    "SQLAlchemy",
    "Prisma",
    "Tailwind CSS",
    "Go",
    "Rust",
    "Java",
    "Spring Boot",
    "Git",
    "Linux",
    "CI/CD",
)

_SECTION_HEADERS = frozenset(
    {
        "summary",
        "profile",
        "about",
        "about me",
        "experience",
        "work experience",
        "education",
        "skills",
        "technical skills",
        "projects",
        "certifications",
        "resume",
        "curriculum vitae",
    }
)


@dataclass(frozen=True)
class ExtractedResumeProfile:
    full_name: str = ""
    headline: str = ""
    years_of_experience: float | None = None
    email: str = ""
    phone: str = ""
    location: str = ""
    github_url: str | None = None
    linkedin_url: str | None = None
    portfolio_url: str | None = None
    skills: list[dict[str, object]] | None = None
    work_experiences: list[dict[str, object]] | None = None
    educations: list[dict[str, object]] | None = None
    summary: str = ""


def _normalize_url(raw: str) -> str:
    cleaned = raw.rstrip(".,;)")
    if cleaned.lower().startswith(("http://", "https://")):
        return cleaned
    return f"https://{cleaned}"


def extract_resume_deterministic(text: str) -> ExtractedResumeProfile:
    """Extract structured candidate profile fields deterministically from resume text."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    email_match = _EMAIL_RE.search(text)
    email = email_match.group(0) if email_match else ""

    phone = ""
    for line in lines[:12]:
        phone_match = _PHONE_RE.search(line)
        if phone_match and sum(ch.isdigit() for ch in phone_match.group(0)) >= 8:
            phone = phone_match.group(0).strip()
            break

    github_url: str | None = None
    linkedin_url: str | None = None
    portfolio_url: str | None = None
    for match in _URL_RE.finditer(text):
        url = _normalize_url(match.group(0))
        lower = url.lower()
        if "github.com" in lower and github_url is None:
            github_url = url
        elif "linkedin.com" in lower and linkedin_url is None:
            linkedin_url = url
        elif portfolio_url is None and "mailto:" not in lower:
            portfolio_url = url

    full_name = ""
    headline = ""
    for line in lines[:6]:
        lower = line.lower()
        if lower in _SECTION_HEADERS or "@" in line or "http" in lower:
            continue
        if sum(ch.isdigit() for ch in line) > 4:
            continue
        words = line.split()
        if not full_name and 2 <= len(words) <= 4 and all(len(w) <= 24 for w in words):
            full_name = line
            continue
        if full_name and not headline and 2 <= len(words) <= 10:
            headline = line[:200]
            break

    years_match = _YEARS_RE.search(text)
    years_of_experience = float(years_match.group(1)) if years_match else None

    location = ""
    for line in lines[:10]:
        loc_match = re.search(
            r"(?:location|based in|address)\s*[:\-]\s*([A-Za-z0-9 ,./-]+)",
            line,
            re.I,
        )
        if loc_match:
            location = loc_match.group(1).strip()[:200]
            break

    lower_text = text.lower()
    skills: list[dict[str, object]] = []
    default_years = years_of_experience if years_of_experience is not None else 0.0
    for skill in _KNOWN_SKILLS:
        pattern = rf"(?<![a-z0-9]){re.escape(skill.lower())}(?![a-z0-9])"
        if re.search(pattern, lower_text):
            skills.append({"name": skill, "years": default_years})

    summary = ""
    for idx, line in enumerate(lines):
        if line.lower().rstrip(":") in {"summary", "professional summary", "profile", "about", "objective"}:
            snippet_lines: list[str] = []
            for follow in lines[idx + 1 : idx + 5]:
                if follow.lower().rstrip(":") in _SECTION_HEADERS:
                    break
                snippet_lines.append(follow)
            summary = " ".join(snippet_lines).strip()[:1200]
            break
    if not summary and len(lines) > 2:
        body_candidates = [
            ln for ln in lines[1:8] if "@" not in ln and "http" not in ln.lower() and len(ln) > 35
        ]
        if body_candidates:
            summary = " ".join(body_candidates[:3])[:1200]

    work_experiences = _extract_experience_sections(lines)
    educations = _extract_education_sections(lines)

    return ExtractedResumeProfile(
        full_name=full_name,
        headline=headline,
        years_of_experience=years_of_experience,
        email=email,
        phone=phone,
        location=location,
        github_url=github_url,
        linkedin_url=linkedin_url,
        portfolio_url=portfolio_url,
        skills=skills,
        work_experiences=work_experiences,
        educations=educations,
        summary=summary,
    )


def _extract_experience_sections(lines: list[str]) -> list[dict[str, object]]:
    """Extract structured work experience entries from single-line or multi-line layouts."""
    exp_headers = {
        "experience",
        "work experience",
        "professional experience",
        "employment",
        "internships",
        "internship",
    }
    stop_headers = {
        "education",
        "personal projects",
        "projects",
        "certifications",
        "links",
    }
    section_lines: list[str] = []
    in_exp = False
    for line in lines:
        normalized = line.lower().rstrip(":")
        if normalized in exp_headers:
            in_exp = True
            continue
        if in_exp:
            if normalized in stop_headers:
                break
            section_lines.append(line)

    # Also allow fallback scan if no explicit header matched
    scan_lines = section_lines if section_lines else lines

    date_re = re.compile(
        r"((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?[\s\-]+\d{4}|\d{4})\s*[-–—to]+\s*((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?[\s\-]+\d{4}|\d{4}|Present|Current)",
        re.I,
    )
    entries: list[dict[str, object]] = []
    seen: set[tuple[str, str]] = set()

    def _is_company_candidate(candidate: str) -> bool:
        words = candidate.split()
        if not candidate or len(words) > 6 or len(candidate) > 65:
            return False
        if candidate.endswith(".") or "@" in candidate or "http" in candidate.lower():
            return False
        if date_re.search(candidate):
            return False
        lowered = candidate.lower()
        return not any(
            verb in lowered
            for verb in (
                "worked ",
                "developed ",
                "designed ",
                "built ",
                "owned ",
                "implemented ",
                "collaborated ",
                "migrated ",
                "performed ",
                "contributed ",
                "participated ",
                "experience ",
            )
        )

    for idx, line in enumerate(scan_lines):
        if "@" in line or "http" in line.lower():
            continue
        m = date_re.search(line)
        if m:
            before_date = re.sub(r"[\(\)\[\],]+$", "", line[: m.start()].strip()).strip(" |-–—")
            # Case A: "Role | Company (Date - Date)" on one line
            parts = re.split(r"\s+[|@–—-]\s+|\s+at\s+", before_date, maxsplit=1)
            role = ""
            company = ""
            if len(parts) >= 2 and parts[0].strip() and parts[1].strip():
                role = parts[0].strip()[:150]
                company = parts[1].strip(" ,-|")[:150]
            elif before_date:
                # Case B: "Role (Date - Date)" with Company on adjacent line (above or below)
                role = before_date[:150]
                prev_line = scan_lines[idx - 1].strip() if idx > 0 else ""
                next_line = scan_lines[idx + 1].strip() if idx + 1 < len(scan_lines) else ""
                if _is_company_candidate(prev_line):
                    company = prev_line[:150]
                elif _is_company_candidate(next_line):
                    company = next_line[:150]

            if role and company:
                key = (company.lower(), role.lower())
                if key not in seen:
                    seen.add(key)
                    highlights = ""
                    for lookahead in range(idx + 1, min(idx + 4, len(scan_lines))):
                        cand = scan_lines[lookahead].strip()
                        if cand != company and not date_re.search(cand) and len(cand) > 25:
                            highlights = cand[:500]
                            break
                    entries.append(
                        {
                            "company": company,
                            "role": role,
                            "start_date": m.group(1).strip(),
                            "end_date": m.group(2).strip(),
                            "location": "",
                            "highlights": highlights,
                        }
                    )
        elif ("|" in line or " at " in line.lower()) and len(line) < 90:
            parts = re.split(r"\s+[|@–—-]\s+|\s+at\s+", line, maxsplit=1)
            if len(parts) >= 2 and parts[0].strip() and parts[1].strip():
                role = parts[0].strip()[:150]
                company = parts[1].strip(" ,-|")[:150]
                key = (company.lower(), role.lower())
                if key not in seen:
                    seen.add(key)
                    entries.append(
                        {
                            "company": company,
                            "role": role,
                            "start_date": "",
                            "end_date": "",
                            "location": "",
                            "highlights": "",
                        }
                    )
    return entries[:8]


def _extract_education_sections(lines: list[str]) -> list[dict[str, object]]:
    """Extract structured education entries regardless of where the Education header appears."""
    degree_re = re.compile(
        r"\b(B\.?Tech|B\.?E\.?|B\.?Sc|M\.?Tech|M\.?Sc|MCA|BCA|MBA|Bachelor|Master|Ph\.?D|Diploma|Higher Secondary|Senior Secondary)\b",
        re.I,
    )
    year_re = re.compile(r"\b(19\d{2}|20\d{2})\b")
    grade_re = re.compile(r"\b(\d{2,3}(?:\.\d+)?%|\d\.\d{1,2}\s*(?:CGPA|GPA))\b", re.I)

    entries: list[dict[str, object]] = []
    seen: set[tuple[str, str]] = set()
    for idx, line in enumerate(lines):
        if not degree_re.search(line) or len(line) > 140:
            continue
        years = [int(y) for y in year_re.findall(line)]
        parts = re.split(r"\s+[|,-]\s+", line, maxsplit=1)
        degree = parts[0].strip()[:150]
        institution = parts[1].strip()[:200] if len(parts) > 1 and parts[1].strip() else ""
        grade = ""

        # Look ahead 1-2 lines for institution, year range, and grade (common in multi-line PDFs)
        for offset in (1, 2):
            if idx + offset >= len(lines):
                break
            follow = lines[idx + offset].strip()
            if not follow or follow.lower().rstrip(":") in {"education", "links"}:
                continue
            follow_years = [int(y) for y in year_re.findall(follow)]
            if follow_years and not years:
                years = follow_years
            grade_match = grade_re.search(follow)
            if grade_match and not grade:
                grade = grade_match.group(1)
            if (
                not institution
                and not degree_re.search(follow)
                and not follow.startswith("(")
                and len(follow) <= 120
            ):
                institution = follow[:200]

        if not institution:
            institution = "University"

        key = (institution.lower(), degree.lower())
        if key in seen:
            continue
        seen.add(key)
        entries.append(
            {
                "institution": institution,
                "degree": degree,
                "field_of_study": "",
                "start_year": years[0] if len(years) >= 2 else None,
                "end_year": years[-1] if years else None,
                "grade": grade,
            }
        )
    return entries[:5]


async def extract_resume_profile(text: str) -> ExtractedResumeProfile:
    """Extract resume fields deterministically and refine with the active LLM if configured."""
    baseline = extract_resume_deterministic(text)
    if not text.strip():
        return baseline

    llm_out = await generate_chat_completion(
        system_prompt=(
            "Extract candidate facts ONLY from the resume text. Never invent facts. "
            "Return JSON with keys: full_name, headline, years_of_experience (number|null), "
            "email, phone, location, github_url (string|null), linkedin_url (string|null), "
            "portfolio_url (string|null), summary, skills (array of {name, years}), "
            "work_experiences (array of {company, role, start_date, end_date, location, highlights}), "
            "educations (array of {institution, degree, field_of_study, start_year, end_year, grade})."
        ),
        user_prompt=text[:8000],
        temperature=0.0,
        max_tokens=700,
        json_mode=True,
    )
    if llm_out is None:
        return baseline

    try:
        data = json.loads(llm_out)
        raw_skills = data.get("skills")
        parsed_skills: list[dict[str, object]] = []
        if isinstance(raw_skills, list):
            for item in raw_skills:
                if isinstance(item, dict) and item.get("name"):
                    parsed_skills.append(
                        {
                            "name": str(item["name"])[:100],
                            "years": float(item.get("years") or baseline.years_of_experience or 1.0),
                        }
                    )
        parsed_exp: list[dict[str, object]] = []
        raw_exp = data.get("work_experiences")
        if isinstance(raw_exp, list):
            for item in raw_exp:
                if isinstance(item, dict) and item.get("company") and item.get("role"):
                    parsed_exp.append(
                        {
                            "company": str(item["company"])[:150],
                            "role": str(item["role"])[:150],
                            "start_date": str(item.get("start_date") or "")[:40],
                            "end_date": str(item.get("end_date") or "")[:40],
                            "location": str(item.get("location") or "")[:120],
                            "highlights": str(item.get("highlights") or "")[:1500],
                        }
                    )
        parsed_edu: list[dict[str, object]] = []
        raw_edu = data.get("educations")
        if isinstance(raw_edu, list):
            for item in raw_edu:
                if isinstance(item, dict) and item.get("institution") and item.get("degree"):
                    parsed_edu.append(
                        {
                            "institution": str(item["institution"])[:200],
                            "degree": str(item["degree"])[:150],
                            "field_of_study": str(item.get("field_of_study") or "")[:150],
                            "start_year": item.get("start_year"),
                            "end_year": item.get("end_year"),
                            "grade": str(item.get("grade") or "")[:50],
                        }
                    )
        years_val = data.get("years_of_experience")
        return ExtractedResumeProfile(
            full_name=str(data.get("full_name") or baseline.full_name)[:200],
            headline=str(data.get("headline") or baseline.headline)[:200],
            years_of_experience=(
                float(years_val) if years_val is not None else baseline.years_of_experience
            ),
            email=str(data.get("email") or baseline.email)[:320],
            phone=str(data.get("phone") or baseline.phone)[:50],
            location=str(data.get("location") or baseline.location)[:200],
            github_url=data.get("github_url") or baseline.github_url,
            linkedin_url=data.get("linkedin_url") or baseline.linkedin_url,
            portfolio_url=data.get("portfolio_url") or baseline.portfolio_url,
            skills=parsed_skills or baseline.skills,
            work_experiences=parsed_exp or baseline.work_experiences,
            educations=parsed_edu or baseline.educations,
            summary=str(data.get("summary") or baseline.summary)[:1500],
        )
    except (ValueError, TypeError, KeyError):
        return baseline


def apply_extracted_profile(profile: Profile, extracted: ExtractedResumeProfile) -> None:
    """Auto-fill empty or default profile fields and merge newly extracted skills."""
    if not profile.full_name.strip() and extracted.full_name:
        profile.full_name = extracted.full_name
    if not profile.headline.strip() and extracted.headline:
        profile.headline = extracted.headline
    if profile.years_of_experience is None and extracted.years_of_experience is not None:
        profile.years_of_experience = extracted.years_of_experience
    if (not profile.email.strip() or profile.email.endswith("@jobpilot.local")) and extracted.email:
        profile.email = extracted.email
    if not profile.phone.strip() and extracted.phone:
        profile.phone = extracted.phone
    if not profile.location.strip() and extracted.location:
        profile.location = extracted.location
    if not profile.github_url and extracted.github_url:
        profile.github_url = extracted.github_url
    if not profile.linkedin_url and extracted.linkedin_url:
        profile.linkedin_url = extracted.linkedin_url
    if not profile.portfolio_url and extracted.portfolio_url:
        profile.portfolio_url = extracted.portfolio_url
    if not profile.summary.strip() and extracted.summary:
        profile.summary = extracted.summary

    if extracted.skills:
        existing_by_name = {
            str(item.get("name", "")).lower(): dict(item)
            for item in profile.skills
            if item.get("name")
        }
        for item in extracted.skills:
            name = str(item.get("name", "")).strip()
            if name and name.lower() not in existing_by_name:
                existing_by_name[name.lower()] = {
                    "name": name,
                    "years": float(str(item.get("years", 1.0))),
                }
        profile.skills = list(existing_by_name.values())

    if extracted.work_experiences and not profile.work_experiences:
        profile.work_experiences = list(extracted.work_experiences)
    if extracted.educations and not profile.educations:
        profile.educations = list(extracted.educations)
