from ..automation.base import BrowserDriver
from .base import StepFailure, Tool, ToolResult, ToolStatus

BASE_URL = "https://app.flowhub.com"
# Confirmed live (2026-12-23): the exact URL from the user's own screenshot
# of app.flowhub.com's Analytics -> Default Reports page. An unauthenticated
# visit here client-side-redirects to /login (confirmed by scraping it
# directly), which is exactly the signal this tool's reused-session check
# below relies on.
ANALYTICS_URL = f"{BASE_URL}/analytics/list/reports/default%20reports"
# Confirmed live (2026-12-23) against the real rendered /login page's HTML
# (a Mantine-based React SPA — no server-rendered markup to guess at).
USERNAME_SELECTOR = "input[name='email']"
PASSWORD_SELECTOR = "input[name='password']"
SUBMIT_SELECTOR = "button[type='submit'][name='submit']"
# Confirmed live (2026-12-23) against a real authenticated screenshot of
# this exact page — the sidebar does NOT show "Default Reports" text at
# all (that was a misread of the original mockup); the reports-list page
# itself has this search input, visible as soon as it renders.
ANALYTICS_PAGE_MARKER_SELECTOR = "input[placeholder='Search by keyword...']"


class FlowhubLoginTool(Tool):
    """Logs into app.flowhub.com with the org's stored credentials and
    navigates to Analytics -> Default Reports. No MFA handling —
    confirmed not required for the real target app, unlike LoginTool's
    DealerCenter flow."""

    name = "FlowhubLoginTool"

    def run(self, driver: BrowserDriver, *, username: str, password: str, **kwargs) -> ToolResult:
        driver.goto(ANALYTICS_URL)

        if driver.wait_visible(ANALYTICS_PAGE_MARKER_SELECTOR, timeout_ms=8000):
            return ToolResult(status=ToolStatus.SUCCESS, data={"reused_session": True})

        # No valid session — the goto above should have redirected to
        # /login (confirmed live behavior for this URL unauthenticated).
        if not driver.wait_visible(USERNAME_SELECTOR, timeout_ms=15000):
            raise StepFailure(self.name, "username field not found on login page")

        driver.fill(USERNAME_SELECTOR, username)
        driver.fill(PASSWORD_SELECTOR, password)
        # Confirmed live (2026-12-23): the real submit button renders
        # disabled="" until Mantine's form validation re-enables it a
        # beat after both fields are filled — a plain click() on it is
        # a silent no-op (no error, nothing submitted), so the next
        # goto just bounces back to /login with no sign anything went
        # wrong. click_submit_near already exists for exactly this
        # (see LoginTool), so reuse it instead of clicking SUBMIT_SELECTOR
        # directly.
        driver.click_submit_near(PASSWORD_SELECTOR)

        # Confirmed live (2026-12-23): Flowhub's own post-login redirect
        # is asynchronous (it lands on /cashier/checkout first, then the
        # login form clears) — navigating to ANALYTICS_URL immediately
        # after the click races that redirect and bounces back to
        # /login. Wait for the real signal (the login form actually
        # gone) before navigating, instead of a blind sleep.
        driver.wait_hidden(USERNAME_SELECTOR, timeout_ms=15000)

        # Login's own post-submit landing page isn't necessarily
        # Analytics -> Default Reports — navigate there explicitly
        # rather than assume.
        driver.goto(ANALYTICS_URL)
        if not driver.wait_visible(ANALYTICS_PAGE_MARKER_SELECTOR, timeout_ms=15000):
            raise StepFailure(self.name, "did not reach the Analytics -> Default Reports page after login")

        return ToolResult(status=ToolStatus.SUCCESS, data={"reused_session": False})
