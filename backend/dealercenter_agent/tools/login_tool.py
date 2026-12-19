import time
from typing import Callable

from ..automation.base import BrowserDriver
from .base import StepFailure, Tool, ToolResult, ToolStatus

BASE_URL = "https://app.dealercenter.net"
AUTH_HOST = "auth.dealercenter.net"
USERNAME_SELECTOR = "#username"
PASSWORD_SELECTOR = "#password"
SEARCH_BOX_SELECTOR = "input[type='search'], input[placeholder*='Search' i]"
MFA_CODE_SELECTOR = (
    "input[name='code'], input[autocomplete='one-time-code'], "
    "input[inputmode='numeric'], input[type='tel']"
)
# Confirmed live (2026-12-09): MFA can first present as SMS. Auth0's
# Universal Login CSS classes are hashed/auto-generated per build (not
# stable to hardcode — confirmed by inspecting the live page), so these
# match on visible text instead, same approach already used elsewhere
# in this codebase (e.g. TRUST_BROWSER_BUTTON_SELECTOR).
SMS_CHALLENGE_TEXT_MARKER = "text message"
TRY_ANOTHER_METHOD_SELECTOR = "a:has-text('Try another method'), button:has-text('Try another method')"
EMAIL_METHOD_OPTION_SELECTOR = "li:has-text('Email'), button:has-text('Email'), [role='button']:has-text('Email')"
MFA_MAX_ATTEMPTS = 2  # initial attempt + 1 retry, matching the POC's behavior


class LoginTool(Tool):
    """Ported from the Playwright POC's proven do_login/handle_mfa control
    flow, with one structural change: it raises StepFailure instead of
    printing and returning False, since that exception is how the
    recovery layer finds out something needs a decision. Session reuse
    (storage_state) is a driver-construction concern, not this Tool's —
    see create_playwright_driver; by the time this runs, `driver` may
    already be carrying a valid, authenticated session."""

    name = "LoginTool"

    def run(
        self,
        driver: BrowserDriver,
        username: str,
        password: str,
        mfa_code_provider: Callable[[], str],
        **kwargs,
    ) -> ToolResult:
        driver.goto(BASE_URL)

        if self._looks_logged_in(driver):
            driver.dismiss_blocking_modals()
            return ToolResult(status=ToolStatus.SUCCESS, data={"reused_session": True})

        if not driver.wait_visible(USERNAME_SELECTOR, timeout_ms=15000):
            raise StepFailure(self.name, "username field not found on login page")

        driver.fill(USERNAME_SELECTOR, username)
        driver.fill(PASSWORD_SELECTOR, password)
        driver.click_submit_near(PASSWORD_SELECTOR)
        self._note_mfa_requested_at(mfa_code_provider)

        if self._looks_like_mfa(driver):
            self._handle_mfa(driver, mfa_code_provider)

        if not self._looks_logged_in(driver):
            raise StepFailure(
                self.name, f"login did not succeed, url={driver.current_url()}"
            )

        driver.dismiss_blocking_modals()
        return ToolResult(status=ToolStatus.SUCCESS, data={"reused_session": False})

    def _looks_logged_in(self, driver: BrowserDriver, timeout_ms: int = 15000) -> bool:
        # Wait for the real signal first. Reading current_url() on the
        # same tick as a goto()/click (no wait in between) can observe the
        # URL BEFORE a client-side redirect has actually happened — that
        # raced here live: current_url() still read app.dealercenter.net
        # for a moment after goto(), got read as "already off the auth
        # host", and returned a false SUCCESS while the browser was still
        # sitting on the login page. wait_visible() polls, so it can't
        # race the redirect the same way a single current_url() read can.
        if driver.wait_visible(SEARCH_BOX_SELECTOR, timeout_ms=timeout_ms):
            return True
        # No search box in time. Confirmed live (2026-12-09): a stale/
        # expired saved session's redirect can pass through an SSO/
        # identity-provider domain that never contains AUTH_HOST at all
        # (not just a temporarily-stale pre-redirect read) — the
        # `AUTH_HOST not in current_url()` check below then reads True
        # forever, wrongly declaring reused_session=True while sitting
        # on a blank, un-logged-in login form with no credentials ever
        # filled in. The username field actually rendering is a far
        # more reliable "we're on the login page" signal than any
        # current_url() heuristic — check it before trusting the URL.
        if driver.wait_visible(USERNAME_SELECTOR, timeout_ms=5000):
            return False
        # Neither signal appeared — genuinely ambiguous page state.
        # Fall back to the URL heuristic as a last resort (a stale
        # selector must not cost a real login — this part of the
        # original fix still holds).
        return AUTH_HOST not in driver.current_url()

    def _note_mfa_requested_at(self, mfa_code_provider: Callable[[], str]) -> None:
        """Confirmed root cause (2026-12-19) of the Gmail MFA provider's
        ~50% TimeoutError rate: DealerCenter can send the MFA email as
        soon as the challenge screen renders — right after this
        submit — not when the provider is actually called later, after
        waiting for the MFA field and checking SMS-vs-email (several
        seconds of variable Playwright overhead). Noting the request
        time here, the earliest point the email could exist, closes
        that race. Checked defensively — not every mfa_code_provider
        (e.g. a plain manual-entry callable) implements this."""
        note = getattr(mfa_code_provider, "note_mfa_requested_at", None)
        if note is not None:
            note(int(time.time() * 1000))

    def _looks_like_mfa(self, driver: BrowserDriver, timeout_ms: int = 10000) -> bool:
        # Same fix: wait for the MFA field to actually appear (or not)
        # rather than reading current_url() immediately after a click.
        return driver.wait_visible(MFA_CODE_SELECTOR, timeout_ms=timeout_ms)

    def _handle_mfa(self, driver: BrowserDriver, mfa_code_provider: Callable[[], str]) -> None:
        if not driver.wait_visible(MFA_CODE_SELECTOR, timeout_ms=10000):
            raise StepFailure(self.name, "MFA code field not found")

        self._switch_to_email_mfa_if_needed(driver)

        for _ in range(MFA_MAX_ATTEMPTS):
            code = mfa_code_provider()
            if not (code.isdigit() and len(code) == 6):
                raise StepFailure(self.name, f"invalid MFA code format: {code!r}")
            driver.fill(MFA_CODE_SELECTOR, code)
            driver.click_submit_near(MFA_CODE_SELECTOR)
            if not self._looks_like_mfa(driver):
                return

        raise StepFailure(self.name, "MFA code rejected after retries")

    def _switch_to_email_mfa_if_needed(self, driver: BrowserDriver) -> None:
        """Email MFA is preferred over SMS — more reliable to automate,
        and this account has hit DealerCenter's SMS rate limit live
        more than once. A no-op (falls through to the plain-SMS flow
        unchanged) whenever the challenge isn't SMS, or SMS->Email
        switching isn't offered at all."""
        if SMS_CHALLENGE_TEXT_MARKER not in driver.get_text("body").lower():
            return

        if not driver.wait_visible(TRY_ANOTHER_METHOD_SELECTOR, timeout_ms=5000):
            return

        driver.click(TRY_ANOTHER_METHOD_SELECTOR)
        if not driver.wait_visible(EMAIL_METHOD_OPTION_SELECTOR, timeout_ms=5000):
            raise StepFailure(self.name, "email MFA method option not found after clicking 'Try another method'")

        driver.click(EMAIL_METHOD_OPTION_SELECTOR)
        if not driver.wait_visible(MFA_CODE_SELECTOR, timeout_ms=10000):
            raise StepFailure(self.name, "MFA code field not found after switching to email method")
