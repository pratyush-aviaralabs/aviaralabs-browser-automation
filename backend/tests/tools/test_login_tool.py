import pytest

from dealercenter_agent.tools.base import StepFailure, ToolStatus
from dealercenter_agent.tools.login_tool import MFA_CODE_SELECTOR, LoginTool


def test_login_reuses_valid_saved_session(fake_driver_already_logged_in):
    result = LoginTool().run(
        fake_driver_already_logged_in,
        username="u",
        password="p",
        mfa_code_provider=lambda: "000000",
    )
    assert result.status == ToolStatus.SUCCESS
    assert result.data["reused_session"] is True
    assert fake_driver_already_logged_in.submit_clicks == []


def test_login_detects_mfa_and_uses_provided_code(fake_driver_requires_mfa):
    result = LoginTool().run(
        fake_driver_requires_mfa,
        username="u",
        password="p",
        mfa_code_provider=lambda: "123456",
    )
    assert result.status == ToolStatus.SUCCESS
    assert result.data["reused_session"] is False
    assert fake_driver_requires_mfa.filled[MFA_CODE_SELECTOR] == "123456"


def test_login_raises_step_failure_when_mfa_code_rejected(fake_driver_always_rejects_mfa):
    with pytest.raises(StepFailure) as exc:
        LoginTool().run(
            fake_driver_always_rejects_mfa,
            username="u",
            password="p",
            mfa_code_provider=lambda: "000000",
        )
    assert exc.value.tool_name == "LoginTool"
    assert "rejected" in exc.value.reason


def test_login_does_not_trust_a_pre_redirect_url_read(fake_driver_url_lags_behind_redirect):
    # Must NOT short-circuit to a false SUCCESS off a stale current_url()
    # read taken before waiting for anything — see the fixture's docstring.
    with pytest.raises(StepFailure) as exc:
        LoginTool().run(
            fake_driver_url_lags_behind_redirect,
            username="u",
            password="p",
            mfa_code_provider=lambda: "000000",
        )
    assert "username field not found" in exc.value.reason


def test_login_does_not_trust_current_url_when_it_never_reaches_auth_host(
    fake_driver_stale_session_redirects_through_third_party_domain,
):
    """Confirmed live (2026-12-09): a stale/expired saved session's
    redirect passed through an SSO domain that never contained
    AUTH_HOST, so `AUTH_HOST not in current_url()` wrongly read True
    and the tool declared reused_session=True while sitting on a blank
    login form with no credentials ever filled in. The username field
    being visible must win over any current_url() heuristic."""
    driver = fake_driver_stale_session_redirects_through_third_party_domain
    with pytest.raises(StepFailure):
        LoginTool().run(
            driver,
            username="u",
            password="p",
            mfa_code_provider=lambda: "000000",
        )
    # The real point of this test: it must have actually attempted a
    # real login with real credentials, not short-circuited to a false
    # reused_session=True.
    assert driver.filled["#username"] == "u"
    assert driver.filled["#password"] == "p"


def test_login_raises_step_failure_on_malformed_mfa_code(fake_driver_requires_mfa):
    with pytest.raises(StepFailure) as exc:
        LoginTool().run(
            fake_driver_requires_mfa,
            username="u",
            password="p",
            mfa_code_provider=lambda: "abc",
        )
    assert "invalid MFA code format" in exc.value.reason
