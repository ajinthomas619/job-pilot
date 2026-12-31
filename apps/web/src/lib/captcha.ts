import {
  type AutomationSessionRead,
  type AutomationSessionState,
  type CaptchaProvider,
  zAutomationSessionRead,
} from "@/lib/api";

const BASE_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export const TERMINAL_SESSION_STATES: ReadonlySet<AutomationSessionState> = new Set([
  "completed",
  "failed",
  "expired",
  "interrupted",
]);

export const SESSION_STATE_ORDER: AutomationSessionState[] = [
  "waiting_for_captcha",
  "verifying",
  "resuming",
  "pending",
  "running",
  "completed",
  "failed",
  "expired",
  "interrupted",
];

export const SESSION_STATE_LABELS: Record<AutomationSessionState, string> = {
  pending: "Pending handoff",
  running: "Running",
  waiting_for_captcha: "Waiting for you",
  verifying: "Verifying",
  resuming: "Resuming workflow",
  completed: "Completed",
  failed: "Failed",
  expired: "Expired",
  interrupted: "Interrupted",
};

export const SESSION_STATE_BADGE_CLASSES: Record<AutomationSessionState, string> = {
  pending: "border-zinc-700 bg-zinc-900 text-zinc-300",
  running: "border-sky-800 bg-sky-950/70 text-sky-300",
  waiting_for_captcha: "border-amber-700/80 bg-amber-950/70 text-amber-300",
  verifying: "border-sky-700/80 bg-sky-950/80 text-sky-200",
  resuming: "border-sky-700/80 bg-sky-950/80 text-sky-200",
  completed: "border-emerald-800 bg-emerald-950/70 text-emerald-300",
  failed: "border-rose-800 bg-rose-950/70 text-rose-300",
  expired: "border-orange-800/80 bg-orange-950/60 text-orange-300",
  interrupted: "border-zinc-700 bg-zinc-900 text-zinc-300",
};

export const PROVIDER_LABELS: Record<CaptchaProvider, string> = {
  recaptcha: "reCAPTCHA",
  hcaptcha: "hCaptcha",
  turnstile: "Turnstile",
  unknown: "Unclassified challenge",
  none: "None reported",
};

const STAGE_LABELS: Record<string, string> = {
  pre_fill: "Before form fill",
  pre_submit: "Before form submission",
  post_submit: "After form submission",
};

const FAILURE_CATEGORY_DESCRIPTIONS: Record<string, string> = {
  captcha_challenge_still_active:
    "The CAPTCHA challenge is still active on the page. Complete it fully before verifying again.",
  form_usable_after_captcha: "CAPTCHA cleared and the form is usable.",
  form_not_usable_after_captcha:
    "The CAPTCHA widget disappeared, but the form is not yet ready to submit. Check required fields or errors in the browser image.",
  post_submit_confirmation_verified: "Post-submission confirmation was verified.",
  post_submit_confirmation_missing:
    "Submission ran, but no confirmation page or message was detected yet. Review the page before retrying.",
  max_verification_attempts_exceeded:
    "Maximum verification attempts were exhausted without a successful check. Start a new form run.",
  verification_timeout:
    "The verification window expired before a valid completion. This session will never auto-resume.",
  user_cancelled: "Cancelled by you. The preserved browser session was closed without submitting.",
  captcha_reappeared:
    "A CAPTCHA challenge reappeared after resumption. Automation stopped safely instead of looping.",
  resume_timeout: "The resumed workflow timed out. Start a new form run to retry.",
  resume_failed: "The resumed workflow encountered an error after verification.",
  browser_disconnected:
    "The live browser disconnected (it may have been closed or crashed). Sessions never resume on a new browser.",
  page_closed: "The browser page was closed. The workflow cannot continue on this session.",
  owner_heartbeat_stale:
    "The worker hosting the browser stopped responding. The session was marked interrupted.",
  workflow_interrupted: "The hosting workflow was interrupted or cancelled.",
  database_unreachable: "The database could not be reached to continue coordinating the session.",
};

export function isSessionTerminal(
  state: AutomationSessionState | undefined
): state is "completed" | "failed" | "expired" | "interrupted" {
  return state !== undefined && TERMINAL_SESSION_STATES.has(state);
}

export function describeFailureCategory(category: string | null): string | null {
  if (!category) return null;
  return (
    FAILURE_CATEGORY_DESCRIPTIONS[category] ??
    category.replaceAll("_", " ").replace(/^./, (ch) => ch.toUpperCase())
  );
}

export function describeStage(stage: string): string {
  return STAGE_LABELS[stage] ?? stage.replaceAll("_", " ");
}

export function formatRemainingSeconds(totalSeconds: number): string {
  const safe = Math.max(0, Math.floor(totalSeconds));
  const hours = Math.floor(safe / 3600);
  const minutes = Math.floor((safe % 3600) / 60);
  const seconds = safe % 60;
  if (hours > 0) {
    return `${hours}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
  }
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
}

export function remainingSecondsUntil(expiresAt: string, nowMs: number): number {
  const expiryMs = Date.parse(expiresAt);
  if (Number.isNaN(expiryMs)) return 0;
  return Math.max(0, Math.ceil((expiryMs - nowMs) / 1000));
}

export function formatDateTime(iso: string | null): string {
  if (!iso) return "—";
  const ms = Date.parse(iso);
  if (Number.isNaN(ms)) return iso;
  return new Date(ms).toLocaleString();
}

export function buildCaptchaWsUrl(sessionId: string): string {
  const base =
    BASE_URL.startsWith("http://") || BASE_URL.startsWith("https://")
      ? BASE_URL
      : typeof window !== "undefined"
        ? `${window.location.protocol}//${window.location.host}`
        : "http://localhost:8000";
  const wsBase = base.replace(/^http:\/\//i, "ws://").replace(/^https:\/\//i, "wss://");
  return `${wsBase.replace(/\/+$/, "")}/api/v1/automation-sessions/${encodeURIComponent(sessionId)}/ws`;
}

export function blobToDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error ?? new Error("Failed to read image"));
    reader.readAsDataURL(blob);
  });
}

export function extractApiErrorMessage(error: unknown, fallback: string): string {
  if (error instanceof Error && error.message) {
    return error.message;
  }
  if (typeof error === "object" && error !== null && "detail" in error) {
    const detail = (error as { detail?: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) {
      return detail;
    }
    if (Array.isArray(detail)) {
      const messages = detail
        .map((item) => {
          if (typeof item === "object" && item !== null && "msg" in item) {
            const msg = (item as { msg?: unknown }).msg;
            return typeof msg === "string" ? msg : null;
          }
          return null;
        })
        .filter((msg): msg is string => msg !== null);
      if (messages.length > 0) {
        return messages.join("; ");
      }
    }
  }
  return fallback;
}

export type CaptchaWsServerMessage =
  | { type: "state"; session: AutomationSessionRead }
  | { type: "frame"; data: string; width: number; height: number }
  | { type: "pong" }
  | { type: "ack"; command: string }
  | { type: "error"; code: string; message: string };

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function parseCaptchaWsMessage(raw: string): CaptchaWsServerMessage | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!isRecord(parsed) || typeof parsed.type !== "string") return null;

  switch (parsed.type) {
    case "state": {
      const result = zAutomationSessionRead.safeParse(parsed.session);
      if (!result.success) return null;
      return { type: "state", session: result.data };
    }
    case "frame":
      if (
        typeof parsed.data === "string" &&
        typeof parsed.width === "number" &&
        typeof parsed.height === "number"
      ) {
        return { type: "frame", data: parsed.data, width: parsed.width, height: parsed.height };
      }
      return null;
    case "pong":
      return { type: "pong" };
    case "ack":
      return {
        type: "ack",
        command: typeof parsed.command === "string" ? parsed.command : "command",
      };
    case "error":
      return {
        type: "error",
        code: typeof parsed.code === "string" ? parsed.code : "unknown",
        message: typeof parsed.message === "string" ? parsed.message : "Command failed",
      };
    default:
      return null;
  }
}
