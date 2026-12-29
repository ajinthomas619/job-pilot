from app.models.profile import Profile, ScreeningAnswer

DEMOGRAPHIC_OR_CONSENT_KEYWORDS: tuple[str, ...] = (
    "gender",
    "ethnicity",
    "race",
    "veteran",
    "disability",
    "pronouns",
    "sexual orientation",
    "i agree to the terms",
    "consent",
    "privacy policy",
)

CAPTCHA_SELECTORS: tuple[str, ...] = (
    "iframe[src*='recaptcha']",
    "iframe[src*='hcaptcha']",
    "iframe[src*='challenges.cloudflare.com']",
    ".g-recaptcha",
    ".h-captcha",
    "[data-sitekey]",
)

SIGN_IN_KEYWORDS: tuple[str, ...] = (
    "sign in to continue",
    "log in to apply",
    "create an account",
    "sign in with google",
)


def is_demographic_or_consent(label: str) -> bool:
    lower = label.lower()
    return any(kw in lower for kw in DEMOGRAPHIC_OR_CONSENT_KEYWORDS)


def detect_sign_in_wall(page_text: str, current_url: str) -> bool:
    if "accounts.google.com" in current_url.lower():
        return True
    lower = page_text.lower()
    return any(kw in lower for kw in SIGN_IN_KEYWORDS)


def build_fact_map(
    profile: Profile,
    screening_answers: list[ScreeningAnswer],
) -> dict[str, str]:
    """Build a fact-only lookup map from stored profile & screening answers."""
    parts = profile.full_name.strip().split(None, 1)
    first_name = parts[0] if parts else ""
    last_name = parts[1] if len(parts) > 1 else ""

    facts: dict[str, str] = {}
    if profile.full_name.strip():
        facts["full_name"] = profile.full_name.strip()
    if first_name:
        facts["first_name"] = first_name
    if last_name:
        facts["last_name"] = last_name
    if profile.email.strip():
        facts["email"] = profile.email.strip()
    if profile.phone.strip():
        facts["phone"] = profile.phone.strip()
    if profile.location.strip():
        facts["location"] = profile.location.strip()
    if profile.linkedin_url:
        facts["linkedin"] = profile.linkedin_url.strip()
    if profile.github_url:
        facts["github"] = profile.github_url.strip()
    if profile.portfolio_url:
        facts["portfolio"] = profile.portfolio_url.strip()
    if profile.notice_period_days is not None:
        facts["notice_period"] = f"{profile.notice_period_days} days"
    if profile.expected_salary_min is not None:
        facts["salary"] = f"{profile.expected_salary_min} {profile.salary_currency}"
    if profile.work_authorizations:
        facts["work_authorization"] = "; ".join(
            f"{w.get('country', '')}: {w.get('status', '')}"
            for w in profile.work_authorizations
        )

    for ans in screening_answers:
        facts[ans.question_key.lower()] = ans.answer_text
        facts[ans.question_label.lower()] = ans.answer_text

    return facts


def match_label_to_fact(label: str, facts: dict[str, str]) -> str | None:
    lower = label.strip().lower()
    if not lower:
        return None
    if lower in facts:
        return facts[lower]

    mappings: list[tuple[tuple[str, ...], str]] = [
        (("first name", "given name"), "first_name"),
        (("last name", "family name", "surname"), "last_name"),
        (("full name", "your name", "name"), "full_name"),
        (("email", "e-mail"), "email"),
        (("phone", "mobile", "telephone"), "phone"),
        (("location", "city", "country", "address"), "location"),
        (("linkedin",), "linkedin"),
        (("github",), "github"),
        (("portfolio", "website", "personal site"), "portfolio"),
        (("notice period", "availability", "start date"), "notice_period"),
        (("salary", "compensation", "expected pay"), "salary"),
        (("work authorization", "visa", "authorized to work", "sponsorship"), "work_authorization"),
    ]
    for keywords, fact_key in mappings:
        if any(kw in lower for kw in keywords):
            return facts.get(fact_key)

    for k, v in facts.items():
        if k in lower and len(k) > 4:
            return v
    return None
