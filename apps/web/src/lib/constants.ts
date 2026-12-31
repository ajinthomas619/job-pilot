import type {
  ApplicationRead,
  ApplyMethod,
  JobSourceType,
  PipelineStatus,
  UserRole,
} from "@/lib/api";

export const PIPELINE_STATUS: Record<Uppercase<PipelineStatus>, PipelineStatus> = {
  DISCOVERED: "discovered",
  MATCHED: "matched",
  DRAFTED: "drafted",
  NEEDS_INPUT: "needs_input",
  NEEDS_VERIFICATION: "needs_verification",
  QUEUED: "queued",
  SUBMITTED: "submitted",
  FAILED: "failed",
  UNKNOWN: "unknown",
};

export function hasUnresolvedSubmitAttempt(
  application: Pick<ApplicationRead, "submit_attempted" | "status" | "submitted_at">
): boolean {
  return Boolean(
    application.submit_attempted &&
    application.status !== PIPELINE_STATUS.SUBMITTED &&
    (application.submitted_at === null || application.submitted_at === undefined)
  );
}

export const APPLY_METHOD: Record<Uppercase<ApplyMethod>, ApplyMethod> = {
  AUTO_EMAIL: "auto_email",
  GOOGLE_FORM: "google_form",
  CAREER_FORM: "career_form",
  MANUAL: "manual",
};

export const USER_ROLE: Record<Uppercase<UserRole>, UserRole> = {
  USER: "user",
  ADMIN: "admin",
};

export const JOB_SOURCE_TYPE: Record<Uppercase<JobSourceType>, JobSourceType> = {
  GREENHOUSE: "greenhouse",
  LEVER: "lever",
  ASHBY: "ashby",
  ADZUNA: "adzuna",
  REMOTIVE: "remotive",
  JOBICY: "jobicy",
  ARBEITNOW: "arbeitnow",
  REMOTEOK: "remoteok",
  HIMALAYAS: "himalayas",
  HN_HIRING: "hn_hiring",
  WORKING_NOMADS: "working_nomads",
  FREELANCER: "freelancer",
  TECHNOPARK: "technopark",
  INFOPARK: "infopark",
  CYBERPARK: "cyberpark",
  PORTAL: "portal",
  IMAP: "imap",
  PASTE: "paste",
};

export const AUTH_PUBLIC_ENDPOINTS = [
  "/api/v1/auth/login",
  "/api/v1/auth/register",
  "/api/v1/auth/refresh",
] as const;

export const REFRESH_ENDPOINT = "/api/v1/auth/refresh";

export const APP_ROUTES = {
  PIPELINE: "/",
  JOBS: "/jobs",
  CAPTCHA: "/captcha",
  TEMPLATES: "/templates",
  PROFILE: "/profile",
  SETTINGS: "/settings",
} as const;
