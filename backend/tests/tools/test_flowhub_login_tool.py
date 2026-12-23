import pytest

from dealercenter_agent.tools.base import StepFailure, ToolStatus
from dealercenter_agent.tools.flowhub_login_tool import (
    ANALYTICS_PAGE_MARKER_SELECTOR,
    PASSWORD_SELECTOR,
    USERNAME_SELECTOR,
    FlowhubLoginTool,
)

from ..fakes import FakeBrowserDriver


@pytest.fixture
def fake_flowhub_driver_already_logged_in() -> FakeBrowserDriver:
    driver = FakeBrowserDriver()
    driver.on_wait_visible = lambda sel, t: sel == ANALYTICS_PAGE_MARKER_SELECTOR
    return driver


@pytest.fixture
def fake_flowhub_driver_needs_login() -> FakeBrowserDriver:
    """Models the real race confirmed live (2026-12-23): right after
    click_submit_near, Flowhub's own post-login redirect is still in
    flight (it lands on /cashier/checkout first, then the login form
    itself goes away) — the Analytics marker must NOT appear visible
    until the tool has actually waited for the login page to clear."""
    driver = FakeBrowserDriver()
    state = {"submitted": False, "left_login_page": False}

    def on_wait_visible(selector, timeout_ms):
        if selector == ANALYTICS_PAGE_MARKER_SELECTOR:
            return state["left_login_page"]
        if selector == USERNAME_SELECTOR:
            return not state["left_login_page"]
        return False

    def on_click_submit_near(field_selector):
        state["submitted"] = True

    def on_wait_hidden(selector, timeout_ms):
        if selector == USERNAME_SELECTOR and state["submitted"]:
            state["left_login_page"] = True
            return True
        return False

    driver.on_wait_visible = on_wait_visible
    driver.on_click_submit_near = on_click_submit_near
    driver.on_wait_hidden = on_wait_hidden
    return driver


@pytest.fixture
def fake_flowhub_driver_login_fails() -> FakeBrowserDriver:
    driver = FakeBrowserDriver()

    def on_wait_visible(selector, timeout_ms):
        return selector == USERNAME_SELECTOR

    driver.on_wait_visible = on_wait_visible
    return driver


def test_reuses_valid_saved_session(fake_flowhub_driver_already_logged_in):
    result = FlowhubLoginTool().run(fake_flowhub_driver_already_logged_in, username="u", password="p")
    assert result.status == ToolStatus.SUCCESS
    assert result.data["reused_session"] is True
    assert fake_flowhub_driver_already_logged_in.filled == {}


def test_fresh_login_fills_credentials_clicks_submit_and_reaches_analytics(fake_flowhub_driver_needs_login):
    result = FlowhubLoginTool().run(fake_flowhub_driver_needs_login, username="u@acme.com", password="p")
    assert result.status == ToolStatus.SUCCESS
    assert result.data["reused_session"] is False
    assert fake_flowhub_driver_needs_login.filled[USERNAME_SELECTOR] == "u@acme.com"
    assert fake_flowhub_driver_needs_login.filled[PASSWORD_SELECTOR] == "p"
    assert fake_flowhub_driver_needs_login.submit_clicks == [PASSWORD_SELECTOR]


def test_raises_step_failure_when_analytics_page_never_appears(fake_flowhub_driver_login_fails):
    with pytest.raises(StepFailure) as exc:
        FlowhubLoginTool().run(fake_flowhub_driver_login_fails, username="u", password="wrong")
    assert exc.value.tool_name == "FlowhubLoginTool"
