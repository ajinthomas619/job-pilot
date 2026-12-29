from dataclasses import dataclass
import re

from app.schemas.common import RoleCategory, RoleDomain


@dataclass(frozen=True)
class RoleClassification:
    domain: RoleDomain
    category: RoleCategory


@dataclass(frozen=True)
class _CategoryRule:
    domain: RoleDomain
    category: RoleCategory
    title_patterns: tuple[str, ...]
    body_patterns: tuple[str, ...]


_CATEGORY_RULES: tuple[_CategoryRule, ...] = (
    # --- Tech Classifications ---
    _CategoryRule(
        domain=RoleDomain.TECH,
        category=RoleCategory.FULL_STACK,
        title_patterns=(
            r"\bfull[\s\-]?stack\b",
            r"\bmern\b",
            r"\bmean\b",
            r"\bproduct engineer\b",
        ),
        body_patterns=(r"\bfull[\s\-]?stack\b", r"\bfrontend and backend\b"),
    ),
    _CategoryRule(
        domain=RoleDomain.TECH,
        category=RoleCategory.BACKEND,
        title_patterns=(
            r"\bback[\s\-]?end\b",
            r"\bnode\.?js\b",
            r"\bnestjs\b",
            r"\bfastapi\b",
            r"\bdjango\b",
            r"\bspring boot\b",
            r"\bgolang\b",
            r"\bpython\b",
            r"\bjava (?:developer|engineer)\b",
            r"\bphp (?:developer|engineer)\b",
            r"\bruby on rails\b",
            r"\bapi (?:developer|engineer)\b",
        ),
        body_patterns=(r"\bmicroservices\b", r"\brest api\b", r"\bgraphql\b", r"\bpostgresql\b"),
    ),
    _CategoryRule(
        domain=RoleDomain.TECH,
        category=RoleCategory.FRONTEND,
        title_patterns=(
            r"\bfront[\s\-]?end\b",
            r"\breact(?:\.js)?\b",
            r"\bnext\.?js\b",
            r"\bvue(?:\.js)?\b",
            r"\bangular\b",
            r"\bui (?:developer|engineer)\b",
            r"\bweb developer\b",
        ),
        body_patterns=(r"\breact\b", r"\bvue\b", r"\btailwind\b", r"\bcss\b"),
    ),
    _CategoryRule(
        domain=RoleDomain.TECH,
        category=RoleCategory.MOBILE,
        title_patterns=(
            r"\bmobile (?:developer|engineer)\b",
            r"\bios (?:developer|engineer)\b",
            r"\bandroid (?:developer|engineer)\b",
            r"\breact native\b",
            r"\bflutter\b",
            r"\bswift\b",
            r"\bkotlin\b",
        ),
        body_patterns=(r"\breact native\b", r"\bflutter\b", r"\bapp store\b", r"\bplay store\b"),
    ),
    _CategoryRule(
        domain=RoleDomain.TECH,
        category=RoleCategory.DEVOPS_CLOUD,
        title_patterns=(
            r"\bdevops\b",
            r"\bsre\b",
            r"\bsite reliability\b",
            r"\bcloud (?:engineer|architect)\b",
            r"\bplatform engineer\b",
            r"\binfrastructure engineer\b",
            r"\bkubernetes\b",
            r"\bsystem(?:s)? (?:administrator|engineer)\b",
            r"\bsysadmin\b",
        ),
        body_patterns=(r"\bkubernetes\b", r"\bterraform\b", r"\bci/cd\b", r"\bhelm\b"),
    ),
    _CategoryRule(
        domain=RoleDomain.TECH,
        category=RoleCategory.QA_TESTING,
        title_patterns=(
            r"\bqa\b",
            r"\bquality assurance\b",
            r"\bsdet\b",
            r"\btest (?:engineer|automation|analyst)\b",
            r"\bautomation tester\b",
        ),
        body_patterns=(r"\bplaywright\b", r"\bselenium\b", r"\bcypress\b", r"\btest cases\b"),
    ),
    _CategoryRule(
        domain=RoleDomain.TECH,
        category=RoleCategory.DATA_AI_ML,
        title_patterns=(
            r"\bdata (?:scientist|engineer|analyst)\b",
            r"\bmachine learning\b",
            r"\bml engineer\b",
            r"\bai engineer\b",
            r"\bapplied scientist\b",
            r"\bllm\b",
            r"\bnlp\b",
            r"\bcomputer vision\b",
            r"\bbi (?:developer|analyst|engineer)\b",
        ),
        body_patterns=(r"\bpytorch\b", r"\btensorflow\b", r"\brag\b", r"\bembeddings\b"),
    ),
    _CategoryRule(
        domain=RoleDomain.TECH,
        category=RoleCategory.SECURITY,
        title_patterns=(
            r"\bcyber[\s\-]?security\b",
            r"\bsecurity engineer\b",
            r"\binfosec\b",
            r"\bappsec\b",
            r"\bsoc analyst\b",
            r"\bpenetration tester\b",
        ),
        body_patterns=(r"\bowasp\b", r"\bsiem\b", r"\bvulnerability\b", r"\biam\b"),
    ),
    _CategoryRule(
        domain=RoleDomain.TECH,
        category=RoleCategory.ARCHITECTURE_LEAD,
        title_patterns=(
            r"\b(?:software|solutions|enterprise) architect\b",
            r"\bprincipal engineer\b",
            r"\bstaff engineer\b",
            r"\btech lead\b",
            r"\bengineering manager\b",
            r"\bvp of engineering\b",
            r"\bcto\b",
        ),
        body_patterns=(r"\bsystem design\b", r"\barchitecture\b"),
    ),
    _CategoryRule(
        domain=RoleDomain.TECH,
        category=RoleCategory.DESIGN_UX,
        title_patterns=(
            r"\bui/ux\b",
            r"\bux (?:designer|researcher)\b",
            r"\bproduct designer\b",
            r"\bgraphic designer\b",
        ),
        body_patterns=(r"\bfigma\b", r"\bwireframes\b", r"\bprototyping\b"),
    ),
    _CategoryRule(
        domain=RoleDomain.TECH,
        category=RoleCategory.PRODUCT_MANAGEMENT,
        title_patterns=(
            r"\bproduct manager\b",
            r"\bproduct owner\b",
            r"\bscrum master\b",
            r"\bagile coach\b",
            r"\btechnical program manager\b",
        ),
        body_patterns=(r"\bproduct roadmap\b", r"\buser stories\b", r"\bsprint\b"),
    ),
    _CategoryRule(
        domain=RoleDomain.TECH,
        category=RoleCategory.IT_SUPPORT,
        title_patterns=(
            r"\bit support\b",
            r"\bhelpdesk\b",
            r"\bdesktop support\b",
            r"\bnetwork engineer\b",
            r"\btechnical support\b",
        ),
        body_patterns=(r"\bactive directory\b", r"\btroubleshooting\b", r"\bticketing\b"),
    ),
    # --- Non-Tech Classifications ---
    _CategoryRule(
        domain=RoleDomain.NON_TECH,
        category=RoleCategory.SALES_BD,
        title_patterns=(
            r"\bsales\b",
            r"\bbusiness development\b",
            r"\bsdr\b",
            r"\bbdr\b",
            r"\baccount executive\b",
            r"\baccount manager\b",
            r"\bpartnerships\b",
        ),
        body_patterns=(r"\bpipeline\b", r"\bquota\b", r"\bcold outreach\b", r"\bcrm\b"),
    ),
    _CategoryRule(
        domain=RoleDomain.NON_TECH,
        category=RoleCategory.MARKETING,
        title_patterns=(
            r"\bmarketing\b",
            r"\bseo\b",
            r"\bsem\b",
            r"\bgrowth (?:manager|lead|marketer)\b",
            r"\bbrand manager\b",
            r"\bsocial media\b",
            r"\bpublic relations\b",
        ),
        body_patterns=(r"\bpaid acquisition\b", r"\bcampaigns\b", r"\bgoogle ads\b"),
    ),
    _CategoryRule(
        domain=RoleDomain.NON_TECH,
        category=RoleCategory.OPERATIONS,
        title_patterns=(
            r"\boperations\b",
            r"\bsupply chain\b",
            r"\blogistics\b",
            r"\bprocurement\b",
            r"\boffice assistant\b",
            r"\bexecutive assistant\b",
            r"\bproject coordinator\b",
            r"\badmin(?:istrator)?\b",
        ),
        body_patterns=(r"\bscheduling\b", r"\bvendor management\b", r"\btravel bookings\b"),
    ),
    _CategoryRule(
        domain=RoleDomain.NON_TECH,
        category=RoleCategory.FINANCE_ACCOUNTING,
        title_patterns=(
            r"\bfinance\b",
            r"\baccounting\b",
            r"\baccountant\b",
            r"\bbookkeeper\b",
            r"\bcontroller\b",
            r"\bauditor\b",
            r"\btax\b",
            r"\bpayroll\b",
        ),
        body_patterns=(r"\bgeneral ledger\b", r"\breconciliation\b", r"\binvoices\b"),
    ),
    _CategoryRule(
        domain=RoleDomain.NON_TECH,
        category=RoleCategory.HR_RECRUITING,
        title_patterns=(
            r"\bhuman resources\b",
            r"\bhr\b",
            r"\brecruiter\b",
            r"\btalent acquisition\b",
            r"\bpeople ops\b",
        ),
        body_patterns=(r"\bonboarding\b", r"\bsourcing candidates\b", r"\binterviews\b"),
    ),
    _CategoryRule(
        domain=RoleDomain.NON_TECH,
        category=RoleCategory.CUSTOMER_SUPPORT,
        title_patterns=(
            r"\bcustomer (?:support|service|success)\b",
            r"\bclient care\b",
            r"\bpatient care\b",
            r"\bkundendienst\b",
            r"\bcall center\b",
        ),
        body_patterns=(r"\bcustomer inquiries\b", r"\bsupport tickets\b"),
    ),
    _CategoryRule(
        domain=RoleDomain.NON_TECH,
        category=RoleCategory.LEGAL_COMPLIANCE,
        title_patterns=(
            r"\blegal\b",
            r"\bcounsel\b",
            r"\bparalegal\b",
            r"\bcompliance\b",
            r"\bprivacy officer\b",
        ),
        body_patterns=(r"\bcontracts\b", r"\bregulatory\b", r"\bgdpr\b"),
    ),
    _CategoryRule(
        domain=RoleDomain.NON_TECH,
        category=RoleCategory.CONTENT_WRITING,
        title_patterns=(
            r"\bcontent (?:writer|orchestrator|strategist|creator)\b",
            r"\bcopywriter\b",
            r"\btechnical writer\b",
            r"\beditor\b",
            r"\bcommunications\b",
        ),
        body_patterns=(r"\beditorial\b", r"\bproofreading\b"),
    ),
    _CategoryRule(
        domain=RoleDomain.NON_TECH,
        category=RoleCategory.HEALTHCARE_RESEARCH,
        title_patterns=(
            r"\bbiostatistician\b",
            r"\bclinical\b",
            r"\bnurse\b",
            r"\bmedical\b",
            r"\bpharmacist\b",
        ),
        body_patterns=(r"\bclinical trials\b", r"\bpatient\b"),
    ),
    _CategoryRule(
        domain=RoleDomain.NON_TECH,
        category=RoleCategory.EDUCATION_TRAINING,
        title_patterns=(
            r"\bteacher\b",
            r"\binstructor\b",
            r"\btrainer\b",
            r"\btutor\b",
            r"\bcurriculum\b",
        ),
        body_patterns=(r"\blesson plans\b", r"\bstudents\b"),
    ),
)

_GENERIC_SOFTWARE_TITLE_RE = re.compile(
    r"\b(?:software engineer|software developer|programmer|sde|swe|coder|developer|engineer)\b",
    re.I,
)


def classify_job_role(title: str, description: str = "") -> RoleClassification:
    """Classify a job posting into Tech/Non-Tech domain and granular role category."""
    title_lower = (title or "").lower()
    desc_lower = (description or "")[:3000].lower()

    best_rule: _CategoryRule | None = None
    best_score = 0

    for rule in _CATEGORY_RULES:
        score = 0
        for pat in rule.title_patterns:
            if re.search(pat, title_lower, re.I):
                score += 10
        for pat in rule.body_patterns:
            if re.search(pat, desc_lower, re.I):
                score += 2
        if score > best_score:
            best_score = score
            best_rule = rule

    if best_rule is not None and best_score >= 4:
        return RoleClassification(domain=best_rule.domain, category=best_rule.category)

    if _GENERIC_SOFTWARE_TITLE_RE.search(title_lower):
        return RoleClassification(domain=RoleDomain.TECH, category=RoleCategory.FULL_STACK)

    return RoleClassification(domain=RoleDomain.OTHER, category=RoleCategory.OTHER)
