import asyncio
import re
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page
from pydantic import BaseModel, ConfigDict

from app.core.config import get_settings
from app.schemas.automation import (
    ALLOWED_INTERACTION_KEYS,
    CaptchaInteractionAction,
    CaptchaInteractionRequest,
    CaptchaProvider,
)

_URL_RE = re.compile(r"(?:https?|wss?)://[^\s\"'<>)\]]+", re.IGNORECASE)
_DISCONNECT_MARKERS = (
    "target closed",
    "browser closed",
    "browser has been closed",
    "connection closed",
    "browser disconnected",
    "page closed",
    "has been closed",
)

PostSubmitInspector = Callable[[Page, str], Awaitable[tuple[bool, str]]]


class CaptchaError(Exception):
    """Base class for CAPTCHA handoff and automation session domain errors."""


class CaptchaDetectionError(CaptchaError):
    """Raised when CAPTCHA DOM inspection fails without a browser disconnect."""


class CaptchaInteractionError(CaptchaError):
    """Raised when an authorized user input action cannot be dispatched."""


class CaptchaInteractionValidationError(CaptchaInteractionError):
    """Raised when user interaction parameters fail validation (e.g. out-of-bounds click)."""


class BrowserDisconnectedError(CaptchaError):
    """Raised when the browser disconnects or the page closes unexpectedly."""


class CaptchaStillActiveError(CaptchaError):
    """Raised when a CAPTCHA challenge remains active during verification or resume."""


class InvalidStateTransitionError(CaptchaError):
    """Raised when a workflow transition violates the state machine contract."""


class ConcurrentSessionUpdateError(InvalidStateTransitionError):
    """Raised when a compare-and-swap update loses a concurrent race."""


class CaptchaRateLimitError(CaptchaError):
    """Raised when user input or screenshot requests exceed the per-session rate."""

    def __init__(self, retry_after_seconds: float, message: str = "Rate limit exceeded") -> None:
        super().__init__(message)
        self.retry_after_seconds = max(0.05, retry_after_seconds)


class CaptchaCapacityError(CaptchaError):
    """Raised when the local process already hosts the maximum allowed sessions."""


class CaptchaRelayError(CaptchaError):
    """Raised when cross-process Redis command relay fails or times out."""


class CaptchaDetectionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: CaptchaProvider
    has_provider_indicator: bool
    active_challenge: bool
    response_token_present: bool = False
    indicators: list[str]


class CaptchaValidationOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool
    reason: str
    provider: CaptchaProvider
    active_challenge: bool
    details: dict[str, Any]


def sanitize_url(raw_url: str) -> str:
    """Strip query string and fragment so tokens/PII in URLs never enter logs or state."""
    try:
        parts = urlsplit(raw_url)
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    except ValueError:
        return ""


def redact_urls(text: str, max_length: int = 300) -> str:
    def _replace(match: re.Match[str]) -> str:
        return sanitize_url(match.group(0))

    cleaned = _URL_RE.sub(_replace, text)
    cleaned = " ".join(cleaned.split())
    return cleaned[:max_length]


def ensure_page_alive(page: Page) -> None:
    if page.is_closed():
        raise BrowserDisconnectedError("Page is closed")
    browser = page.context.browser
    if browser is not None and not browser.is_connected():
        raise BrowserDisconnectedError("Browser disconnected")


def _translate_playwright_error(exc: PlaywrightError, context_label: str) -> CaptchaError:
    lowered = str(exc).lower()
    if any(marker in lowered for marker in _DISCONNECT_MARKERS):
        return BrowserDisconnectedError(f"Browser or page closed during {context_label}")
    safe_detail = redact_urls(str(exc), max_length=200)
    return CaptchaDetectionError(f"{context_label} failed: {safe_detail}")


_DETECT_JS = r"""
() => {
  const rectOf = (el) => el.getBoundingClientRect();
  const styleHidden = (el) => {
    let cur = el;
    while (cur && cur.nodeType === 1) {
      const st = window.getComputedStyle(cur);
      if (st.display === 'none' || st.visibility === 'hidden' || st.visibility === 'collapse') {
        return true;
      }
      if (cur.hasAttribute('hidden')) return true;
      cur = cur.parentElement;
    }
    return false;
  };
  const visibleBox = (el, minW, minH, allowFlat = false) => {
    if (!el || styleHidden(el)) return false;
    const r = rectOf(el);
    if (r.left < -5000 || r.top < -5000) return false;
    if (r.right < 0 || r.bottom < 0) return false;
    if (allowFlat) return r.width > 0 && r.height >= minH;
    return r.width >= minW && r.height >= minH;
  };
  const anyVisible = (els, minW, minH, allowFlat = false) => {
    for (const el of els) if (visibleBox(el, minW, minH, allowFlat)) return true;
    return false;
  };
  const srcOf = (el) => (el.getAttribute('src') || '').toLowerCase();
  const nonEmpty = (selectors) => {
    for (const sel of selectors) {
      const nodes = Array.from(document.querySelectorAll(sel));
      for (const n of nodes) {
        if (typeof n.value === 'string' && n.value.length > 0) return true;
      }
    }
    return false;
  };

  const rcContainers = Array.from(document.querySelectorAll('.g-recaptcha[data-sitekey], [data-sitekey].g-recaptcha, [data-sitekey][data-callback].g-recaptcha'));
  const rcIframes = Array.from(document.querySelectorAll("iframe[src*='recaptcha']"));
  const rcAnchorIframes = rcIframes.filter((el) => !srcOf(el).includes('bframe') && !el.closest('.grecaptcha-badge'));
  const rcOverlayIframes = rcIframes.filter((el) => srcOf(el).includes('bframe'));
  const rcToken = nonEmpty(["textarea[name='g-recaptcha-response']", "#g-recaptcha-response", "input[name='g-recaptcha-response']"]);
  const rcWidgetVisible = anyVisible(rcContainers, 1, 0, true) || anyVisible(rcAnchorIframes, 20, 20);
  const rcOverlayVisible = anyVisible(rcOverlayIframes, 50, 50);

  const hcContainers = Array.from(document.querySelectorAll('.h-captcha[data-sitekey], [data-sitekey].h-captcha'));
  const hcIframes = Array.from(document.querySelectorAll("iframe[src*='hcaptcha']"));
  const hcToken = nonEmpty(["textarea[name='h-captcha-response']", "input[name='h-captcha-response']"]);
  const hcCheckboxContainers = hcContainers.filter((el) => (el.getAttribute('data-size') || '').toLowerCase() !== 'invisible');
  const hcBadgeIframes = new Set(hcContainers.filter((el) => (el.getAttribute('data-size') || '').toLowerCase() === 'invisible').flatMap((el) => Array.from(el.querySelectorAll('iframe'))));
  const hcVisibleIframes = hcIframes.filter((el) => !hcBadgeIframes.has(el) && !el.closest('[data-size="invisible"]'));
  const hcWidgetVisible = anyVisible(hcCheckboxContainers, 1, 0, true) || anyVisible(hcVisibleIframes, 20, 20);
  const hcOverlayVisible = anyVisible(hcIframes, 200, 150);

  const tsContainers = Array.from(document.querySelectorAll('.cf-turnstile[data-sitekey], [data-sitekey].cf-turnstile'));
  const tsIframes = Array.from(document.querySelectorAll("iframe[src*='challenges.cloudflare.com']"));
  const tsScripts = Array.from(document.querySelectorAll("script[src*='challenges.cloudflare.com']")).length > 0;
  const tsToken = nonEmpty(["input[name='cf-turnstile-response']", "textarea[name='cf-turnstile-response']"]);
  const tsWidgetVisible = anyVisible(tsContainers, 1, 0, true) || anyVisible(tsIframes, 20, 20);
  const tsOverlayVisible = anyVisible(tsIframes, 200, 150);

  const unknownIframes = Array.from(document.querySelectorAll("iframe[src*='captcha' i], iframe[src*='challenge' i]"))
    .filter((el) => {
      const s = srcOf(el);
      return !s.includes('recaptcha') && !s.includes('hcaptcha') && !s.includes('challenges.cloudflare.com');
    });
  const unknownIframeVisible = anyVisible(unknownIframes, 20, 20);

  const unknownContainers = Array.from(document.querySelectorAll("[data-captcha], .captcha-challenge"))
    .filter((el) => !el.classList.contains('g-recaptcha') && !el.classList.contains('h-captcha') && !el.classList.contains('cf-turnstile'));
  const unknownContainerVisible = anyVisible(unknownContainers, 40, 20);

  const dialogNodes = Array.from(document.querySelectorAll("[role='alertdialog'], [role='dialog'], #challenge-form, .challenge-overlay"));
  const phrases = ['verify you are human', 'confirm you are human', "i'm not a robot", 'complete the security check'];
  const unknownDialogVisible = dialogNodes.some((el) => {
    if (!visibleBox(el, 40, 20)) return false;
    const txt = (el.innerText || '').toLowerCase();
    return phrases.some((p) => txt.includes(p));
  });

  const title = (document.title || '').toLowerCase();
  const titleChallenge = title.includes('just a moment') || title.includes('security check') || title.includes('attention required');
  const challengeFormVisible = anyVisible(Array.from(document.querySelectorAll('#challenge-form')), 40, 20);

  const indicators = new Set();
  if (rcContainers.length > 0) indicators.add('recaptcha_sitekey_container');
  if (rcIframes.length > 0) indicators.add('recaptcha_iframe');
  if (hcContainers.length > 0) indicators.add('hcaptcha_sitekey_container');
  if (hcIframes.length > 0) indicators.add('hcaptcha_iframe');
  if (tsContainers.length > 0) indicators.add('turnstile_sitekey_container');
  if (tsIframes.length > 0 || tsScripts) indicators.add('turnstile_iframe_or_script');
  if (unknownIframeVisible) indicators.add('unknown_captcha_iframe');
  if (unknownContainerVisible) indicators.add('unknown_captcha_container');
  if (unknownDialogVisible) indicators.add('unknown_challenge_dialog');
  if (titleChallenge && challengeFormVisible) indicators.add('challenge_interstitial_title');

  const rcIndicator = rcContainers.length > 0 || rcIframes.length > 0;
  const hcIndicator = hcContainers.length > 0 || hcIframes.length > 0;
  const tsIndicator = tsContainers.length > 0 || tsIframes.length > 0 || tsScripts;
  const anyKnownToken = rcToken || hcToken || tsToken;
  const unknownActive = unknownIframeVisible || (!anyKnownToken && (unknownContainerVisible || unknownDialogVisible || (titleChallenge && challengeFormVisible)));

  const rcActive = rcOverlayVisible || (rcWidgetVisible && !rcToken);
  const hcActive = hcOverlayVisible || (hcWidgetVisible && !hcToken);
  const tsActive = tsOverlayVisible || (tsWidgetVisible && !tsToken);

  let provider = 'none';
  if (rcActive) provider = 'recaptcha';
  else if (hcActive) provider = 'hcaptcha';
  else if (tsActive) provider = 'turnstile';
  else if (unknownActive) provider = 'unknown';
  else if (rcIndicator) provider = 'recaptcha';
  else if (hcIndicator) provider = 'hcaptcha';
  else if (tsIndicator) provider = 'turnstile';
  else if (unknownIframes.length > 0 || unknownContainers.length > 0) provider = 'unknown';

  const active = rcActive || hcActive || tsActive || unknownActive;
  const hasIndicator = rcIndicator || hcIndicator || tsIndicator || unknownActive || unknownIframes.length > 0;
  const tokenPresent = provider === 'recaptcha' ? rcToken : provider === 'hcaptcha' ? hcToken : provider === 'turnstile' ? tsToken : false;

  return {
    provider,
    has_provider_indicator: hasIndicator,
    active_challenge: active,
    response_token_present: tokenPresent,
    indicators: Array.from(indicators),
  };
}
"""

_FORM_USABILITY_JS = r"""
() => {
  const isVisible = (el) => {
    let cur = el;
    while (cur && cur.nodeType === 1) {
      const st = window.getComputedStyle(cur);
      if (st.display === 'none' || st.visibility === 'hidden' || st.visibility === 'collapse') return false;
      if (cur.hasAttribute('hidden')) return false;
      cur = cur.parentElement;
    }
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const captchaResponseNames = new Set(['g-recaptcha-response', 'h-captcha-response', 'cf-turnstile-response']);
  const controls = Array.from(document.querySelectorAll("input:not([type='hidden']):not([type='submit']):not([type='button']), textarea, select"))
    .filter((el) => !captchaResponseNames.has(el.getAttribute('name') || '') && !el.disabled && isVisible(el));
  const buttons = Array.from(document.querySelectorAll("button, input[type='submit']"))
    .filter((el) => !el.disabled && isVisible(el));
  return { visible_form_controls: controls.length, visible_buttons: buttons.length };
}
"""


async def detect_captcha(page: Page) -> CaptchaDetectionResult:
    """Classify CAPTCHA provider and active challenge state from one sanitized DOM snapshot.

    Only structural indicator categories and boolean token-presence flags leave the browser;
    raw response tokens, cookies, sitekeys, and field values are never read or returned.
    """
    ensure_page_alive(page)
    settings = get_settings()
    try:
        raw: dict[str, Any] = await asyncio.wait_for(
            page.evaluate(_DETECT_JS),
            timeout=max(2.0, settings.captcha_command_timeout_seconds),
        )
    except TimeoutError as exc:
        raise CaptchaDetectionError("CAPTCHA detection timed out") from exc
    except PlaywrightError as exc:
        translated = _translate_playwright_error(exc, "CAPTCHA detection")
        raise translated from exc

    try:
        return CaptchaDetectionResult.model_validate(raw)
    except ValueError as exc:
        raise CaptchaDetectionError("Unexpected CAPTCHA detector payload shape") from exc


async def validate_application_condition(
    page: Page,
    stage: str,
    submit_selector: str,
    target_url: str,
    inspect_post_submit: PostSubmitInspector,
) -> CaptchaValidationOutcome:
    """Independent post-verification validation beyond CAPTCHA disappearance.

    pre_fill / pre_submit: challenge must be inactive AND the application form controls or
        submit action must remain visible, enabled, and usable on the page.
    post_submit: challenge must be inactive AND positive business submission confirmation
        (confirmation content or navigation without validation errors) must be present.
    """
    if stage not in ("pre_fill", "pre_submit", "post_submit"):
        raise CaptchaDetectionError(f"Unsupported checkpoint stage: {stage}")

    detection = await detect_captcha(page)
    if detection.active_challenge:
        return CaptchaValidationOutcome(
            ok=False,
            reason="captcha_challenge_still_active",
            provider=detection.provider,
            active_challenge=True,
            details={"indicators": detection.indicators},
        )

    if stage == "post_submit":
        try:
            verified, summary = await inspect_post_submit(page, target_url)
        except PlaywrightError as exc:
            translated = _translate_playwright_error(exc, "post-submit inspection")
            raise translated from exc
        return CaptchaValidationOutcome(
            ok=verified,
            reason=(
                "post_submit_confirmation_verified" if verified else "post_submit_confirmation_missing"
            ),
            provider=detection.provider,
            active_challenge=False,
            details={"confirmation_summary": redact_urls(summary, max_length=200)},
        )

    settings = get_settings()
    try:
        usability: dict[str, Any] = await asyncio.wait_for(
            page.evaluate(_FORM_USABILITY_JS),
            timeout=max(2.0, settings.captcha_command_timeout_seconds),
        )
        submit_loc = page.locator(submit_selector)
        submit_available = False
        if await submit_loc.count() > 0:
            submit_available = await submit_loc.first.is_visible() and await submit_loc.first.is_enabled()
    except PlaywrightError as exc:
        translated = _translate_playwright_error(exc, "form usability validation")
        raise translated from exc

    visible_controls = int(usability.get("visible_form_controls", 0))
    visible_buttons = int(usability.get("visible_buttons", 0))
    ok = visible_controls > 0 or submit_available
    return CaptchaValidationOutcome(
        ok=ok,
        reason="form_usable_after_captcha" if ok else "form_not_usable_after_captcha",
        provider=detection.provider,
        active_challenge=False,
        details={
            "visible_form_controls": visible_controls,
            "visible_buttons": visible_buttons,
            "submit_available": submit_available,
            "response_token_present": detection.response_token_present,
        },
    )


async def execute_captcha_interaction(page: Page, request: CaptchaInteractionRequest) -> None:
    """Dispatch bounded, user-authorized mouse/keyboard actions to the preserved page."""
    ensure_page_alive(page)
    try:
        if request.action == CaptchaInteractionAction.CLICK:
            assert request.x is not None and request.y is not None
            viewport = page.viewport_size or {"width": 1280, "height": 720}
            width = viewport["width"]
            height = viewport["height"]
            if not (0 <= request.x < width and 0 <= request.y < height):
                raise CaptchaInteractionValidationError(
                    f"Click coordinates ({request.x:.0f}, {request.y:.0f}) outside viewport {width}x{height}"
                )
            await page.mouse.click(float(request.x), float(request.y), delay=30)
        elif request.action == CaptchaInteractionAction.TYPE_TEXT:
            assert request.text is not None
            await page.keyboard.type(request.text, delay=15)
        elif request.action == CaptchaInteractionAction.PRESS_KEY:
            assert request.key is not None
            if request.key not in ALLOWED_INTERACTION_KEYS:
                raise CaptchaInteractionError("Key is not allowed")
            await page.keyboard.press(request.key)
        elif request.action == CaptchaInteractionAction.SCROLL:
            await page.mouse.wheel(request.delta_x or 0.0, request.delta_y or 0.0)
        else:
            raise CaptchaInteractionError("Unsupported interaction action")
    except CaptchaInteractionError:
        raise
    except PlaywrightError as exc:
        lowered = str(exc).lower()
        if any(marker in lowered for marker in _DISCONNECT_MARKERS):
            raise BrowserDisconnectedError("Browser closed during interaction") from exc
        raise CaptchaInteractionError(
            f"Interaction failed: {redact_urls(str(exc), max_length=160)}"
        ) from exc
