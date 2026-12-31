import asyncio
from collections.abc import AsyncGenerator
from typing import Any

import pytest
from playwright.async_api import Browser, Page, async_playwright
from pydantic import ValidationError

from app.apply.captcha import (
    BrowserDisconnectedError,
    CaptchaInteractionValidationError,
    detect_captcha,
    execute_captcha_interaction,
    redact_urls,
    sanitize_url,
)
from app.schemas.automation import (
    ALLOWED_INTERACTION_KEYS,
    CaptchaInteractionAction,
    CaptchaInteractionRequest,
    CaptchaProvider,
)


@pytest.fixture
async def browser() -> AsyncGenerator[Browser]:
    async with async_playwright() as pw:
        instance = await pw.chromium.launch(headless=True)
        yield instance
        await instance.close()


@pytest.fixture
async def offline_page(browser: Browser) -> AsyncGenerator[Page]:
    context = await browser.new_context(viewport={"width": 1024, "height": 768})
    external_calls: list[str] = []

    async def _offline_router(route: Any) -> None:
        request_url: str = route.request.url
        if request_url.startswith("https://offline.local/"):
            await route.fulfill(
                status=200, content_type="text/html", body="<html><body></body></html>"
            )
        else:
            external_calls.append(request_url)
            await route.abort()

    await context.route("**/*", _offline_router)
    page = await context.new_page()
    yield page
    # Every non-offline.local request was aborted by _offline_router (never reached network).
    try:
        await context.close()
    except Exception:  # noqa: BLE001, S110 - teardown cleanup
        pass


async def test_recaptcha_active_container_and_no_sitekey_leak(offline_page: Page) -> None:
    await offline_page.goto("https://offline.local/form?token=secret-query#frag")
    await offline_page.set_content(
        """
        <html><body>
          <form>
            <div class="g-recaptcha" data-sitekey="super-secret-sitekey-value"></div>
            <input type="text" name="full_name" />
          </form>
        </body></html>
        """
    )
    result = await detect_captcha(offline_page)
    assert result.provider == CaptchaProvider.RECAPTCHA
    assert result.active_challenge is True
    assert result.has_provider_indicator is True
    assert result.response_token_present is False
    assert "recaptcha_sitekey_container" in result.indicators
    dumped = result.model_dump_json()
    assert "super-secret-sitekey-value" not in dumped
    assert "secret-query" not in dumped


async def test_solved_token_marks_challenge_inactive_and_token_never_exposed(
    offline_page: Page,
) -> None:
    await offline_page.goto("https://offline.local/form")
    await offline_page.set_content(
        """
        <html><body>
          <div class="g-recaptcha" data-sitekey="sitekey-xyz"></div>
          <textarea name="g-recaptcha-response">RAW-CAPTCHA-TOKEN-VALUE</textarea>
        </body></html>
        """
    )
    result = await detect_captcha(offline_page)
    assert result.provider == CaptchaProvider.RECAPTCHA
    assert result.active_challenge is False
    assert result.response_token_present is True
    assert "RAW-CAPTCHA-TOKEN-VALUE" not in result.model_dump_json()
    assert "sitekey-xyz" not in result.model_dump_json()


async def test_hidden_recaptcha_container_is_indicator_not_active(offline_page: Page) -> None:
    await offline_page.goto("https://offline.local/form")
    await offline_page.set_content(
        """
        <html><body>
          <div style="display:none"><div class="g-recaptcha" data-sitekey="abc"></div></div>
        </body></html>
        """
    )
    result = await detect_captcha(offline_page)
    assert result.has_provider_indicator is True
    assert result.active_challenge is False
    assert result.provider == CaptchaProvider.RECAPTCHA


async def test_recaptcha_v3_badge_and_script_alone_not_active_challenge(
    offline_page: Page,
) -> None:
    await offline_page.goto("https://offline.local/form")
    # Script element alone: no provider indicator at all.
    await offline_page.set_content(
        '<html><body><script src="https://www.google.com/recaptcha/api.js"></script>'
        '<input name="email" /></body></html>'
    )
    script_only = await detect_captcha(offline_page)
    assert script_only.active_challenge is False
    assert script_only.has_provider_indicator is False
    assert script_only.provider == CaptchaProvider.NONE

    # Visible v3 badge (collapsed corner badge) must NOT be treated as a challenge widget.
    await offline_page.set_content(
        """
        <html><body>
          <div class="grecaptcha-badge" style="position:fixed;bottom:14px;right:0;width:256px;height:60px">
            <iframe src="https://www.google.com/recaptcha/api2/anchor?ar=1"
                    style="width:256px;height:60px;display:block"></iframe>
          </div>
          <form><input name="first_name" style="width:200px;height:30px" /></form>
        </body></html>
        """
    )
    badge = await detect_captcha(offline_page)
    assert badge.active_challenge is False, badge
    assert badge.response_token_present is False


async def test_unstyled_sitekey_container_matches_greenhouse_fixture(offline_page: Page) -> None:
    # Parity with existing test_phase4 fixture (<div class="g-recaptcha" data-sitekey="abc"></div>).
    await offline_page.goto("https://offline.local/form")
    await offline_page.set_content(
        '<html><body><form><div class="g-recaptcha" data-sitekey="abc"></div>'
        '<input type="text" aria-label="Full Name" /></form></body></html>'
    )
    result = await detect_captcha(offline_page)
    assert result.provider == CaptchaProvider.RECAPTCHA
    assert result.active_challenge is True


async def test_hcaptcha_visible_and_invisible_badge_and_token(offline_page: Page) -> None:
    await offline_page.goto("https://offline.local/form")
    await offline_page.set_content(
        """
        <html><body>
          <div class="h-captcha" data-sitekey="hc-sitekey">
            <iframe src="https://newassets.hcaptcha.com/captcha/v1/123/hcaptcha.html"
                    style="width:300px;height:120px;display:block"></iframe>
          </div>
        </body></html>
        """
    )
    active = await detect_captcha(offline_page)
    assert active.provider == CaptchaProvider.HCAPTCHA
    assert active.active_challenge is True

    await offline_page.set_content(
        """
        <html><body>
          <div class="h-captcha" data-size="invisible" data-sitekey="hc-sitekey">
            <iframe src="https://newassets.hcaptcha.com/captcha/v1/123/hcaptcha.html"
                    style="width:300px;height:120px;display:block"></iframe>
          </div>
          <input type="text" name="q" />
        </body></html>
        """
    )
    invisible = await detect_captcha(offline_page)
    assert invisible.active_challenge is False

    await offline_page.set_content(
        """
        <html><body>
          <div class="h-captcha" data-sitekey="hc-sitekey"></div>
          <textarea name="h-captcha-response">HC-TOKEN</textarea>
        </body></html>
        """
    )
    solved = await detect_captcha(offline_page)
    assert solved.active_challenge is False
    assert solved.response_token_present is True
    assert "HC-TOKEN" not in solved.model_dump_json()


async def test_turnstile_visible_and_token_present(offline_page: Page) -> None:
    await offline_page.goto("https://offline.local/form")
    await offline_page.set_content(
        '<html><body><div class="cf-turnstile" data-sitekey="ts-key"></div></body></html>'
    )
    active = await detect_captcha(offline_page)
    assert active.provider == CaptchaProvider.TURNSTILE
    assert active.active_challenge is True

    await offline_page.set_content(
        '<html><body><div class="cf-turnstile" data-sitekey="ts-key"></div>'
        '<input type="hidden" name="cf-turnstile-response" value="TS-TOKEN" /></body></html>'
    )
    solved = await detect_captcha(offline_page)
    assert solved.active_challenge is False
    assert solved.response_token_present is True


async def test_unknown_captcha_iframe_dialog_and_false_positive_phrase_filter(
    offline_page: Page,
) -> None:
    await offline_page.goto("https://offline.local/form")
    await offline_page.set_content(
        """
        <html><body>
          <iframe src="https://custom-shield.invalid/captcha/challenge"
                  style="width:320px;height:180px;display:block"></iframe>
        </body></html>
        """
    )
    iframe_res = await detect_captcha(offline_page)
    assert iframe_res.provider == CaptchaProvider.UNKNOWN
    assert iframe_res.active_challenge is True
    assert "unknown_captcha_iframe" in iframe_res.indicators

    await offline_page.set_content(
        """
        <html><body>
          <div role="dialog" style="width:400px;height:200px;display:block">
            <h2>Complete the security check</h2><p>Verify you are human</p>
          </div>
        </body></html>
        """
    )
    dialog_res = await detect_captcha(offline_page)
    assert dialog_res.provider == CaptchaProvider.UNKNOWN
    assert dialog_res.active_challenge is True

    # Benign marketing copy mentioning "captcha" or a non-CAPTCHA dialog must not trigger.
    await offline_page.set_content(
        """
        <html><body>
          <div role="dialog" style="width:400px;height:200px;display:block">
            <h2>Confirm your email preferences</h2><p>Choose how we contact you.</p>
          </div>
          <article>captcha integration documentation</article>
        </body></html>
        """
    )
    benign = await detect_captcha(offline_page)
    assert benign.active_challenge is False
    assert benign.provider == CaptchaProvider.NONE


async def test_sanitize_url_and_redact_urls() -> None:
    assert (
        sanitize_url("https://boards.greenhouse.io/acme/jobs/123?gh_jid=123&token=SECRET#section")
        == "https://boards.greenhouse.io/acme/jobs/123"
    )
    assert sanitize_url("not a url :::") == "not a url :::"
    raw = "NetworkError when attempting https://example.test/apply?code=OAUTH_SECRET&x=1#f failed"
    redacted = redact_urls(raw, max_length=200)
    assert "OAUTH_SECRET" not in redacted
    assert "code=" not in redacted
    assert "https://example.test/apply" in redacted
    assert len(redact_urls("x" * 500, max_length=50)) == 50


async def test_interactions_bounds_keys_text_scroll_and_disconnect(
    offline_page: Page,
) -> None:
    await offline_page.goto("https://offline.local/form")
    await offline_page.set_content(
        """
        <html><body style="height:3000px">
          <input id="txt" type="text" style="position:absolute;left:10px;top:10px;width:200px" />
          <button id="btn" style="position:absolute;left:250px;top:10px;width:120px;height:40px"
            onclick="window.clicked = (window.clicked || 0) + 1">Go</button>
        </body></html>
        """
    )
    # Out-of-bounds click rejected.
    with pytest.raises(CaptchaInteractionValidationError):
        await execute_captcha_interaction(
            offline_page,
            CaptchaInteractionRequest(action=CaptchaInteractionAction.CLICK, x=5000, y=10),
        )

    # Click focuses input, then type_text + press_key + click button.
    await execute_captcha_interaction(
        offline_page,
        CaptchaInteractionRequest(action=CaptchaInteractionAction.CLICK, x=40, y=25),
    )
    assert await offline_page.evaluate("document.activeElement && document.activeElement.id") == "txt"
    await execute_captcha_interaction(
        offline_page,
        CaptchaInteractionRequest(action=CaptchaInteractionAction.TYPE_TEXT, text="Hello"),
    )
    assert await offline_page.input_value("#txt") == "Hello"
    await execute_captcha_interaction(
        offline_page,
        CaptchaInteractionRequest(action=CaptchaInteractionAction.PRESS_KEY, key="Backspace"),
    )
    assert await offline_page.input_value("#txt") == "Hell"
    await execute_captcha_interaction(
        offline_page,
        CaptchaInteractionRequest(action=CaptchaInteractionAction.PRESS_KEY, key="Tab"),
    )
    await execute_captcha_interaction(
        offline_page,
        CaptchaInteractionRequest(action=CaptchaInteractionAction.CLICK, x=280, y=30),
    )
    assert await offline_page.evaluate("window.clicked") == 1

    # Scroll interaction.
    await execute_captcha_interaction(
        offline_page,
        CaptchaInteractionRequest(action=CaptchaInteractionAction.SCROLL, delta_y=400),
    )
    await asyncio.sleep(0.1)
    assert await offline_page.evaluate("window.scrollY") > 100

    # Browser close -> BrowserDisconnectedError, never raw Playwright traceback leak.
    await offline_page.context.browser.close()  # type: ignore[union-attr]
    with pytest.raises(BrowserDisconnectedError):
        await detect_captcha(offline_page)
    with pytest.raises(BrowserDisconnectedError):
        await execute_captcha_interaction(
            offline_page,
            CaptchaInteractionRequest(action=CaptchaInteractionAction.CLICK, x=40, y=25),
        )


def test_interaction_schema_strict_validation() -> None:
    assert "Tab" in ALLOWED_INTERACTION_KEYS
    # Disallowed keys rejected by model validator.
    for bad_key in ("F12", "KeyA", "Control", "Meta", "Shift"):
        with pytest.raises(ValidationError):
            CaptchaInteractionRequest(action="press_key", key=bad_key)
    with pytest.raises(ValidationError):
        CaptchaInteractionRequest(action="type_text", text="")
    with pytest.raises(ValidationError):
        CaptchaInteractionRequest(action="type_text", text="x" * 201)
    with pytest.raises(ValidationError):
        CaptchaInteractionRequest(action="type_text", text="bad\x00text")
    with pytest.raises(ValidationError):
        CaptchaInteractionRequest(action="click", x=10)  # missing y
    with pytest.raises(ValidationError):
        CaptchaInteractionRequest(action="scroll", delta_y=50000)  # out of bounds
    with pytest.raises(ValidationError):
        CaptchaInteractionRequest.model_validate({"action": "click", "x": 10, "y": 10, "unexpected": "field"})
    # All whitelisted keys validate cleanly.
    for key in sorted(ALLOWED_INTERACTION_KEYS):
        req = CaptchaInteractionRequest(action="press_key", key=key)
        assert req.key == key
