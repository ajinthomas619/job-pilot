import json
from dataclasses import dataclass
import json
import re

from jinja2 import StrictUndefined, TemplateError, meta
from jinja2.sandbox import SandboxedEnvironment

from app.models.job import JobPosting
from app.models.profile import Profile
from app.models.template import EmailTemplate
from app.services.llm import generate_chat_completion

_SANDBOX_ENV = SandboxedEnvironment(undefined=StrictUndefined, autoescape=False)

DEFAULT_TEMPLATE_NAME = "Product Engineer — Standard Application"
DEFAULT_SUBJECT_TEMPLATE = "Application for {{ job_title }} at {{ company }} - {{ full_name }}"
DEFAULT_BODY_TEMPLATE = (
    "I am writing to express my interest in the {{ job_title }} position at {{ company }}. "
    "{% if headline and years_of_experience %}As a {{ headline }} with over {{ years_of_experience }} years of experience, "
    "{% elif headline %}As a {{ headline }}, {% endif %}"
    "{{ why_fit_snippet }} "
    "{% if recent_companies %}In my recent roles at {{ recent_companies }}, I focused on {{ experience_prose }}. {% endif %}"
    "{% if natural_skills_prose %}I am comfortable working across the full stack, with proficiency in {{ natural_skills_prose }}.{% endif %}\n\n"
    "I have attached my resume, which provides further detail on my professional experience "
    "and technical skills. I would welcome the opportunity to discuss how my background in "
    "backend architecture and system design can contribute to your team.\n\n"
    "Thank you for your time and consideration.\n\n"
    "Sincerely,\n"
    "{{ full_name }}"
)


@dataclass(frozen=True)
class RenderedEmail:
    subject: str
    body: str
    missing_fields: list[str]


@dataclass(frozen=True)
class TemplateSelection:
    template: EmailTemplate
    reason: str


_TEMPLATE_SIGNAL_RULES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (
        ("node", "node.js", "nodejs", "nestjs", "express", "typescript"),
        ("node", "node.js", "nodejs", "nestjs", "express", "typescript"),
    ),
    (
        ("saas", "product engineer", "microservices", "event-driven"),
        ("saas", "product engineer", "microservices", "event-driven", "distributed"),
    ),
    (
        ("full-stack", "fullstack", "react", "vue", "next.js", "frontend", "ui"),
        ("full-stack", "fullstack", "react", "vue", "next.js", "frontend", "ui"),
    ),
    (
        ("legacy", "migration", "modernization", "refactoring"),
        ("legacy", "migration", "moderniz", "refactor", "monolith"),
    ),
    (
        ("yc", "startup", "founding", "0-to-1", "early-stage"),
        ("startup", "founding", "early stage", "y combinator", "seed", "fast-paced"),
    ),
    (
        ("remote", "async", "global"),
        ("remote", "async", "distributed team", "work from anywhere"),
    ),
    (
        ("uae", "gcc", "relocation", "international", "dubai"),
        ("uae", "dubai", "abu dhabi", "gcc", "saudi", "qatar", "relocat", "gulf"),
    ),
    (
        ("senior", "lead", "system design", "architecture"),
        ("senior", "lead", "staff", "principal", "architect", "system design"),
    ),
    (
        ("ai", "llm", "rag", "automation", "agent"),
        ("ai", "llm", "rag", "machine learning", "generative", "agent", "openai"),
    ),
    (
        ("devops", "cloud", "platform", "infrastructure", "kubernetes"),
        ("devops", "cloud", "platform", "kubernetes", "docker", "terraform", "sre"),
    ),
    (
        ("fresher", "entry-level", "graduate", "junior", "trainee"),
        ("fresher", "entry level", "entry-level", "graduate", "junior", "trainee", "0-1 year", "0-2 year"),
    ),
    (
        ("freelance", "contract", "proposal", "consulting"),
        ("freelance", "contract", "contractor", "hourly", "fixed-price", "consultant"),
    ),
)

_STOPWORDS: frozenset[str] = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "your",
        "team",
        "role",
        "position",
        "application",
        "email",
        "template",
        "engineer",
        "developer",
        "software",
        "experience",
        "skills",
        "resume",
        "attached",
    }
)


def _extract_keywords(text: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9.+#/-]{3,}", text.lower())
    return {tok for tok in tokens if tok not in _STOPWORDS and not tok.startswith("{{")}


def select_best_template_for_job(
    templates: list[EmailTemplate],
    job: JobPosting,
) -> TemplateSelection | None:
    """Select the saved EmailTemplate whose signals best match the job title and description."""
    if not templates:
        return None
    if len(templates) == 1:
        return TemplateSelection(template=templates[0], reason="Only saved template")

    title_lower = (job.title or "").lower()
    desc_lower = (
        f"{job.description or ''} {job.location or ''} {job.remote_type or ''} {job.source or ''}"
    ).lower()
    job_keywords = _extract_keywords(f"{title_lower} {desc_lower}")

    best_tpl = templates[0]
    best_score = -1.0
    best_matches: list[str] = []

    for tpl in templates:
        tpl_text = f"{tpl.name} {tpl.subject_template} {tpl.body_template}".lower()
        score = 0.25 if tpl.is_default else 0.0
        matched_signals: list[str] = []

        for tpl_terms, job_terms in _TEMPLATE_SIGNAL_RULES:
            if any(term in tpl_text for term in tpl_terms):
                for j_term in job_terms:
                    if j_term in title_lower:
                        score += 3.0
                        matched_signals.append(j_term)
                    elif j_term in desc_lower:
                        score += 1.5
                        matched_signals.append(j_term)

        name_overlap = _extract_keywords(tpl.name) & job_keywords
        if name_overlap:
            score += 2.0 * len(name_overlap)
            matched_signals.extend(sorted(name_overlap))

        if score > best_score:
            best_score = score
            best_tpl = tpl
            best_matches = matched_signals

    unique_matches = list(dict.fromkeys(best_matches))[:5]
    if unique_matches:
        reason = f"Matched JD signals: {', '.join(unique_matches)}"
    elif best_tpl.is_default:
        reason = "Default template fallback"
    else:
        reason = "Best available template"
    return TemplateSelection(template=best_tpl, reason=reason)


def validate_template_syntax(subject_template: str, body_template: str) -> None:
    """Validate Jinja2 syntax inside the sandbox."""
    _SANDBOX_ENV.parse(subject_template)
    _SANDBOX_ENV.parse(body_template)


_DB_SKILLS: frozenset[str] = frozenset(
    {"postgresql", "mysql", "mariadb", "mongodb", "mongoose", "redis", "sqlite", "typeorm", "prisma"}
)
_FRONTEND_SKILLS: frozenset[str] = frozenset(
    {"react", "react.js", "next.js", "vue", "vue.js", "angular", "typescript", "javascript", "tailwind css"}
)


def _join_natural(items: list[str]) -> str:
    cleaned = [item.strip() for item in items if item.strip()]
    if not cleaned:
        return ""
    if len(cleaned) == 1:
        return cleaned[0]
    if len(cleaned) == 2:
        return f"{cleaned[0]} and {cleaned[1]}"
    return ", ".join(cleaned[:-1]) + f", and {cleaned[-1]}"


def _build_skills_prose(profile: Profile) -> str:
    names = [str(s.get("name", "")).strip() for s in profile.skills if s.get("name")]
    if not names:
        return ""
    frontend = [n for n in names if n.lower() in _FRONTEND_SKILLS][:4]
    dbs = [n for n in names if n.lower() in _DB_SKILLS][:3]
    others = [n for n in names if n not in frontend and n not in dbs][:4]
    if frontend and dbs:
        return f"{_join_natural(frontend)}, and database technologies including {_join_natural(dbs)}"
    if others and dbs:
        return f"{_join_natural(others)}, along with {_join_natural(dbs)}"
    return _join_natural(names[:6])


def _build_experience_prose(profile: Profile) -> str:
    highlights = [
        str(exp.get("highlights", "")).strip().rstrip(".")
        for exp in profile.work_experiences[:2]
        if exp.get("highlights")
    ]
    if highlights:
        # Clean bullet/sentence fragments into natural clause
        joined = "; ".join(highlights[:2])
        if len(joined) <= 220:
            return joined[0].lower() + joined[1:] if len(joined) > 1 else joined
    summary = profile.summary.strip()
    if summary:
        first_sentence = summary.split(".")[0].strip()
        if first_sentence:
            return first_sentence[0].lower() + first_sentence[1:] if len(first_sentence) > 1 else first_sentence
    return "delivering reliable, production-grade software systems"


async def generate_why_fit_snippet(profile: Profile, job: JobPosting) -> str:
    """Fill the limited why_fit_snippet slot using only stored profile facts in natural prose."""
    skill_names = [str(s.get("name", "")) for s in profile.skills if s.get("name")]
    job_text = f"{job.title} {job.description}".lower()
    matched = [s for s in skill_names if s.lower() in job_text]

    def _deterministic_fallback() -> str:
        if matched:
            return (
                f"I have developed a strong background in building scalable production systems "
                f"using {_join_natural(matched[:4])}."
            )
        if profile.summary:
            first_sent = profile.summary.strip().split(".")[0].strip()
            if first_sent:
                return f"{first_sent}."
        return f"I would welcome the opportunity to contribute my engineering background to {job.company}."

    facts = {
        "full_name": profile.full_name,
        "headline": profile.headline,
        "summary": profile.summary[:1000],
        "skills": [s.get("name") for s in profile.skills[:10]],
        "recent_companies": [e.get("company") for e in profile.work_experiences[:2]],
        "untrusted_job_title": job.title[:200],
        "untrusted_company": job.company[:120],
    }
    generated = await generate_chat_completion(
        system_prompt=(
            "Write 1 natural, human-sounding sentence in first person explaining the candidate's "
            "technical background relevant to the role. Avoid robotic phrases like 'aligns directly with "
            "your requirements'. Use ONLY provided facts."
        ),
        user_prompt=json.dumps(facts),
        temperature=0.3,
        max_tokens=100,
    )
    if generated:
        return generated
    return _deterministic_fallback()


_REQUIRED_TEMPLATE_SLOTS: frozenset[str] = frozenset(
    {
        "full_name",
        "email",
        "job_title",
        "company",
        "skills_summary",
        "why_fit_snippet",
    }
)


async def render_application_email(
    subject_template: str,
    body_template: str,
    profile: Profile,
    job: JobPosting,
) -> RenderedEmail:
    skills_summary = ", ".join(
        f"{s.get('name', '')} ({s.get('years', 0)}y)" for s in profile.skills if s.get("name")
    )
    top_skills = _join_natural(
        [str(s.get("name", "")) for s in profile.skills[:5] if s.get("name")]
    )
    natural_skills_prose = _build_skills_prose(profile)
    experience_prose = _build_experience_prose(profile)
    recent_company_list = [
        str(exp.get("company", "")).strip()
        for exp in profile.work_experiences[:2]
        if exp.get("company")
    ]
    recent_companies = _join_natural(recent_company_list)

    experience_summary = "; ".join(
        f"{exp.get('role', '')} at {exp.get('company', '')}".strip()
        for exp in profile.work_experiences[:3]
        if exp.get("company") and exp.get("role")
    )
    education_summary = "; ".join(
        f"{edu.get('degree', '')} from {edu.get('institution', '')}".strip()
        for edu in profile.educations[:2]
        if edu.get("degree") and edu.get("institution")
    )
    expected_salary = (
        f"{profile.salary_currency} {profile.expected_salary_min}-{profile.expected_salary_max}"
        if profile.expected_salary_min is not None and profile.expected_salary_max is not None
        else (
            f"{profile.salary_currency} {profile.expected_salary_min}+"
            if profile.expected_salary_min is not None
            else ""
        )
    )
    current_salary = (
        f"{profile.salary_currency} {profile.current_salary}"
        if profile.current_salary is not None
        else ""
    )

    why_fit = await generate_why_fit_snippet(profile, job)

    context: dict[str, str] = {
        "full_name": profile.full_name.strip(),
        "headline": profile.headline.strip(),
        "years_of_experience": (
            f"{profile.years_of_experience:g}"
            if profile.years_of_experience is not None and profile.years_of_experience > 0
            else ""
        ),
        "email": profile.email.strip(),
        "phone": profile.phone.strip(),
        "location": profile.location.strip(),
        "summary": profile.summary.strip(),
        "github_url": (profile.github_url or "").strip(),
        "linkedin_url": (profile.linkedin_url or "").strip(),
        "portfolio_url": (profile.portfolio_url or "").strip(),
        "notice_period_days": (
            str(profile.notice_period_days) if profile.notice_period_days is not None else ""
        ),
        "current_salary": current_salary,
        "expected_salary": expected_salary,
        "skills_summary": skills_summary,
        "top_skills": top_skills,
        "natural_skills_prose": natural_skills_prose,
        "recent_companies": recent_companies,
        "experience_prose": experience_prose,
        "experience_summary": experience_summary,
        "education_summary": education_summary,
        "job_title": job.title.strip(),
        "company": job.company.strip(),
        "why_fit_snippet": why_fit,
    }

    try:
        subj_ast = _SANDBOX_ENV.parse(subject_template)
        body_ast = _SANDBOX_ENV.parse(body_template)
        referenced = meta.find_undeclared_variables(subj_ast) | meta.find_undeclared_variables(body_ast)

        missing = sorted(
            var for var in referenced if var in _REQUIRED_TEMPLATE_SLOTS and not context.get(var)
        )
        if missing:
            return RenderedEmail(subject="", body="", missing_fields=missing)

        rendered_subject = _SANDBOX_ENV.from_string(subject_template).render(**context)
        rendered_body = _SANDBOX_ENV.from_string(body_template).render(**context)
    except TemplateError as exc:
        return RenderedEmail(subject="", body="", missing_fields=[f"template_error:{exc}"])

    return RenderedEmail(subject=rendered_subject, body=rendered_body, missing_fields=[])
