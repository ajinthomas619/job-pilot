from enum import StrEnum


class TokenType(StrEnum):
    ACCESS = "access"
    BEARER = "bearer"


class PreparedAnswerKey(StrEnum):
    EMAIL_SUBJECT = "email_subject"
    EMAIL_BODY = "email_body"
    SUBMISSION_PROOF_KEY = "submission_proof_screenshot_key"
    SUBMISSION_URL = "submission_final_url"
    SUBMISSION_CONFIRMATION = "submission_confirmation"
    SUBMISSION_FILLED_FIELDS = "submission_filled_fields"
    SUBMISSION_MODE = "submission_mode"
    SUBMIT_ATTEMPT_OUTCOME = "submit_attempt_outcome"


class ApplicationEvent(StrEnum):
    JOB_DISCOVERED = "job_discovered"
    HARD_FILTER_FAILED = "hard_filter_failed"
    JOB_MATCHED = "job_matched"
    AUTO_PIPELINE_MATCHED = "auto_pipeline_matched"
    STATUS_CHANGED = "status_changed"
    EMAIL_DRAFT_NEEDS_INPUT = "email_draft_needs_input"
    EMAIL_DRAFTED = "email_drafted"
    MISSING_APPLY_EMAIL = "missing_apply_email"
    AUTO_EMAIL_SUBMITTED = "auto_email_submitted"
    MANUAL_ANSWERS_PREPARED = "manual_answers_prepared"
    AUTO_APPLY_QUEUED_FOR_REVIEW = "auto_apply_queued_for_review"
    CAPTCHA_DETECTED = "captcha_detected"
    CAPTCHA_HANDOFF_STARTED = "captcha_handoff_started"
    CAPTCHA_NOTIFICATION_FAILED = "captcha_notification_failed"
    CAPTCHA_VERIFY_STARTED = "captcha_verify_started"
    CAPTCHA_VERIFY_FAILED = "captcha_verify_failed"
    CAPTCHA_VERIFIED = "captcha_verified"
    CAPTCHA_RESUME_STARTED = "captcha_resume_started"
    CAPTCHA_RESUMED = "captcha_resumed"
    CAPTCHA_EXPIRED = "captcha_expired"
    CAPTCHA_FAILED = "captcha_failed"
    CAPTCHA_INTERRUPTED = "captcha_interrupted"
    SUBMIT_ATTEMPTED = "submit_attempted"
    SUBMIT_VERIFICATION_REQUIRED = "submit_verification_required"
    SUBMIT_ATTEMPT_RESOLVED = "submit_attempt_resolved"


class AutoApplyReason(StrEnum):
    AUTO_APPLY_DISABLED = "auto_apply_disabled"
    ALREADY_SUBMITTED = "already_submitted"
    MANUAL_METHOD_REQUIRES_USER = "manual_method_requires_user"
    MATCH_SCORE_BELOW_THRESHOLD = "match_score_below_threshold"
    MISSING_REQUIRED_FIELDS = "missing_required_fields"
    DUPLICATE_APPLICATION = "duplicate_application"
    SUBMIT_ATTEMPT_UNVERIFIED = "submit_attempt_unverified"
    DAILY_LIMIT_REACHED = "daily_limit_reached"
    ROLE_DOMAIN_EXCLUDED = "role_domain_excluded"
    ROLE_CATEGORY_EXCLUDED = "role_category_excluded"
    ALL_GATES_PASSED = "all_gates_passed"


TECHNOPARK_URL = "https://technopark.in/job-search"
INFOPARK_URL = "https://infopark.in/companies-job"
INFOPARK_PHASE1_URL = "https://infopark.in/companies-job/infopark-kochi-phase-1"
INFOPARK_PHASE2_URL = "https://infopark.in/companies-job/infopark-kochi-phase-2"
INFOPARK_THRISSUR_URL = "https://infopark.in/companies-job/infopark-thrissur"
INFOPARK_CHERTHALA_URL = "https://infopark.in/companies-job/infopark-cherthala"
CYBERPARK_URL = "https://cyberparks.in/careers/"
CUTSHORT_URL = "https://cutshort.io/jobs"
GULFJOBS_URL = "https://www.gulfjobs.com/"
LANDING_JOBS_URL = "https://landing.jobs/api/v1/jobs"
MYCAREERSFUTURE_URL = "https://api.mycareersfuture.gov.sg/v2/jobs?limit=25&page=0"
WORKATSTARTUP_URL = "https://www.workatastartup.com/jobs"
HASJOB_RSS_URL = "https://hasjob.co/feed"
WEWORKREMOTELY_RSS_URL = "https://weworkremotely.com/categories/remote-programming-jobs.rss"
PYTHON_ORG_RSS_URL = "https://www.python.org/jobs/feed/rss/"
JOBSPRESSO_RSS_URL = "https://jobspresso.co/feed/?post_type=job_listing"
REMOTEOK_API_URL = "https://remoteok.com/api"
HIMALAYAS_API_URL = "https://himalayas.app/jobs/api"
WORKING_NOMADS_API_URL = "https://www.workingnomads.com/api/exposed_jobs/"
FREELANCER_API_URL = "https://www.freelancer.com/api/projects/0.1/projects/active/"
HN_ALGOLIA_SEARCH_URL = (
    "https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=1"
)
HN_ALGOLIA_ITEM_URL = "https://hn.algolia.com/api/v1/items"

DEFAULT_COUNTRY_INDIA = "India"
DEFAULT_CURRENCY = "USD"
DEFAULT_SEARCH_QUERY = "software engineer"
