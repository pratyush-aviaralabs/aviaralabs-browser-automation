"""Confirmed live (2026-12-10): a closed/abandoned browser tab left
MfaWaiter.__call__ blocking forever — nobody left to ever submit a
code — which held the cross-process Redis session lock for its full
30-minute TTL, 409ing every other /run, /login/refresh, and
/inspect/start until someone noticed and manually cleared Redis.
MfaWaiter must give up after a bounded wait instead of blocking
forever."""

import pytest

from dealercenter_agent.web import runner


@pytest.fixture(autouse=True)
def _fast_timeout(monkeypatch):
    # Real MFA_WAIT_TIMEOUT_SECONDS is 300s — tests use a tiny value so
    # the timeout path actually runs quickly instead of being skipped.
    monkeypatch.setattr(runner, "MFA_WAIT_TIMEOUT_SECONDS", 0.05)


def test_mfa_waiter_returns_the_submitted_code():
    waiter = runner.MfaWaiter(emit=lambda payload: None)
    waiter.submit_code("123456")

    assert waiter() == "123456"


def test_mfa_waiter_raises_timeout_error_when_no_code_is_ever_submitted():
    waiter = runner.MfaWaiter(emit=lambda payload: None)

    with pytest.raises(TimeoutError):
        waiter()


def test_mfa_waiter_emits_mfa_required_before_waiting():
    events = []
    waiter = runner.MfaWaiter(emit=events.append)
    waiter.submit_code("654321")

    waiter()

    assert {"type": "mfa_required"} in events


def test_mfa_waiter_can_be_reused_for_a_second_prompt_after_a_timeout():
    """A timed-out first attempt must not leave the waiter permanently
    stuck — a later call still works, same instance."""
    waiter = runner.MfaWaiter(emit=lambda payload: None)

    with pytest.raises(TimeoutError):
        waiter()

    waiter.submit_code("999999")
    assert waiter() == "999999"
