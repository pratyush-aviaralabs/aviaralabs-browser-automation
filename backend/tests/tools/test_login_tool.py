import pytest

from dealercenter_agent.tools.base import StepFailure, ToolStatus
from dealercenter_agent.tools.login_tool import (
    EMAIL_METHOD_OPTION_SELECTOR,
    MFA_CODE_SELECTOR,
    TRY_ANOTHER_METHOD_SELECTOR,
    LoginTool,
)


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


def test_login_switches_from_sms_to_email_mfa_when_offered(fake_driver_mfa_switches_sms_to_email):
    """Confirmed live (2026-12-09): MFA can first present as SMS. The
    tool must click through "Try another method" -> "Email" and wait
    for the email challenge's code field before filling in the
    provided code, rather than trying to fill a code into the SMS
    screen."""
    driver = fake_driver_mfa_switches_sms_to_email
    result = LoginTool().run(
        driver,
        username="u",
        password="p",
        mfa_code_provider=lambda: "123456",
    )
    assert result.status == ToolStatus.SUCCESS
    assert result.data["reused_session"] is False
    assert driver.clicks.index(TRY_ANOTHER_METHOD_SELECTOR) < driver.clicks.index(EMAIL_METHOD_OPTION_SELECTOR)
    assert driver.filled[MFA_CODE_SELECTOR] == "123456"


def test_login_falls_back_to_sms_when_no_method_switch_offered(
    fake_driver_mfa_sms_with_no_method_switch_offered,
):
    """Some accounts may not offer SMS->Email switching at all — the
    tool must fall through to the existing plain-SMS flow instead of
    erroring."""
    driver = fake_driver_mfa_sms_with_no_method_switch_offered
    result = LoginTool().run(
        driver,
        username="u",
        password="p",
        mfa_code_provider=lambda: "123456",
    )
    assert result.status == ToolStatus.SUCCESS
    assert TRY_ANOTHER_METHOD_SELECTOR not in driver.clicks
    assert EMAIL_METHOD_OPTION_SELECTOR not in driver.clicks
    assert driver.filled[MFA_CODE_SELECTOR] == "123456"


def test_login_notes_mfa_request_time_right_after_submitting_credentials(fake_driver_requires_mfa):
    """Confirmed root cause (2026-12-19) of the Gmail MFA provider's
    ~50% TimeoutError rate: DealerCenter sends the MFA email as soon as
    the challenge screen renders, but the provider only noted a
    reference time once it was actually called — after waiting for the
    MFA field and checking SMS-vs-email, which can take several
    seconds, long enough for an already-delivered email to look stale.
    Noting the request time immediately after submitting credentials
    (the earliest point DealerCenter could have sent the email) closes
    that race, via any mfa_code_provider that implements
    note_mfa_requested_at (checked defensively — plain callables, like
    most of this file's fixtures, don't need it)."""
    calls = []

    class RecordingProvider:
        def note_mfa_requested_at(self, timestamp_ms):
            calls.append(timestamp_ms)

        def __call__(self):
            return "123456"

    LoginTool().run(
        fake_driver_requires_mfa,
        username="u",
        password="p",
        mfa_code_provider=RecordingProvider(),
    )

    assert len(calls) == 1


def test_login_raises_step_failure_on_malformed_mfa_code(fake_driver_requires_mfa):
    with pytest.raises(StepFailure) as exc:
        LoginTool().run(
            fake_driver_requires_mfa,
            username="u",
            password="p",
            mfa_code_provider=lambda: "abc",
        )
    assert "invalid MFA code format" in exc.value.reason
