from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class PipelineStatus(StrEnum):
    DISCOVERED = "discovered"
    MATCHED = "matched"
    DRAFTED = "drafted"
    NEEDS_INPUT = "needs_input"
    NEEDS_VERIFICATION = "needs_verification"
    QUEUED = "queued"
    SUBMITTED = "submitted"
    FAILED = "failed"
    UNKNOWN = "unknown"


class SubmitAttemptResolution(StrEnum):
    SUBMITTED = "submitted"
    NOT_SUBMITTED = "not_submitted"


class ApplicationSortBy(StrEnum):
    SCORE_DESC = "score_desc"
    SCORE_ASC = "score_asc"
    UPDATED_DESC = "updated_desc"


class ApplyMethod(StrEnum):
    AUTO_EMAIL = "auto_email"
    GOOGLE_FORM = "google_form"
    CAREER_FORM = "career_form"
    MANUAL = "manual"


class JobSourceType(StrEnum):
    GREENHOUSE = "greenhouse"
    LEVER = "lever"
    ASHBY = "ashby"
    ADZUNA = "adzuna"
    REMOTIVE = "remotive"
    JOBICY = "jobicy"
    ARBEITNOW = "arbeitnow"
    REMOTEOK = "remoteok"
    HIMALAYAS = "himalayas"
    HN_HIRING = "hn_hiring"
    WORKING_NOMADS = "working_nomads"
    FREELANCER = "freelancer"
    TECHNOPARK = "technopark"
    INFOPARK = "infopark"
    CYBERPARK = "cyberpark"
    PORTAL = "portal"
    IMAP = "imap"
    PASTE = "paste"


class RemoteType(StrEnum):
    REMOTE = "remote"
    HYBRID = "hybrid"
    ONSITE = "onsite"
    UNKNOWN = "unknown"


class RoleDomain(StrEnum):
    TECH = "tech"
    NON_TECH = "non_tech"
    OTHER = "other"


class RoleCategory(StrEnum):
    # Tech classifications
    BACKEND = "backend"
    FRONTEND = "frontend"
    FULL_STACK = "full_stack"
    MOBILE = "mobile"
    DEVOPS_CLOUD = "devops_cloud"
    QA_TESTING = "qa_testing"
    DATA_AI_ML = "data_ai_ml"
    SECURITY = "security"
    ARCHITECTURE_LEAD = "architecture_lead"
    DESIGN_UX = "design_ux"
    PRODUCT_MANAGEMENT = "product_management"
    IT_SUPPORT = "it_support"
    # Non-tech classifications
    SALES_BD = "sales_bd"
    MARKETING = "marketing"
    OPERATIONS = "operations"
    FINANCE_ACCOUNTING = "finance_accounting"
    HR_RECRUITING = "hr_recruiting"
    CUSTOMER_SUPPORT = "customer_support"
    LEGAL_COMPLIANCE = "legal_compliance"
    CONTENT_WRITING = "content_writing"
    HEALTHCARE_RESEARCH = "healthcare_research"
    EDUCATION_TRAINING = "education_training"
    # Fallback
    OTHER = "other"


class LogLevel(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class MessageResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str
