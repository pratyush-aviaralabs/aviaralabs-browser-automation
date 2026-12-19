"""GmailThenManualMfaProvider is the mfa_code_provider LoginTool
actually receives for every live run — tries the connected Gmail inbox
first, automatically, falling back to the human-typed MfaWaiter only
if Gmail doesn't produce a code in time."""

import pytest

from dealercenter_agent.web import runner
from dealercenter_agent.web.runner import MfaWaiter


def test_emits_checking_gmail_before_attempting_gmail(monkeypatch):
    events = []
    monkeypatch.setattr(runner, "GmailMfaCodeProvider", lambda emit, **k: (lambda: "123456"))
    manual = MfaWaiter(emit=lambda p: None)
    provider = runner.GmailThenManualMfaProvider(emit=events.append, manual_waiter=manual)

    provider()

    assert {"type": "mfa_checking_gmail"} in events


def test_falls_back_to_manual_waiter_on_gmail_timeout(monkeypatch):
    events = []
    monkeypatch.setattr(runner, "GmailMfaCodeProvider", lambda emit, **k: (lambda: (_ for _ in ()).throw(TimeoutError())))
    manual = MfaWaiter(emit=events.append)
    manual.submit_code("654321")
    provider = runner.GmailThenManualMfaProvider(emit=events.append, manual_waiter=manual)

    assert provider() == "654321"
    assert {"type": "mfa_checking_gmail"} in events


def test_falls_back_to_manual_waiter_on_any_gmail_error(monkeypatch):
    """Not just TimeoutError — a revoked/expired Gmail connection raises
    an OAuth error from the refresh call, and that must not crash the
    whole login attempt when a human is right there to type the code."""
    monkeypatch.setattr(runner, "GmailMfaCodeProvider", lambda emit, **k: (lambda: (_ for _ in ()).throw(RuntimeError("refresh failed"))))
    manual = MfaWaiter(emit=lambda p: None)
    manual.submit_code("999000")
    provider = runner.GmailThenManualMfaProvider(emit=lambda p: None, manual_waiter=manual)

    assert provider() == "999000"


def test_returns_gmail_code_directly_when_it_succeeds(monkeypatch):
    monkeypatch.setattr(runner, "GmailMfaCodeProvider", lambda emit, **k: (lambda: "111222"))
    manual = MfaWaiter(emit=lambda p: None)
    provider = runner.GmailThenManualMfaProvider(emit=lambda p: None, manual_waiter=manual)

    assert provider() == "111222"


def test_forwards_note_mfa_requested_at_to_the_wrapped_gmail_provider(monkeypatch):
    """LoginTool calls note_mfa_requested_at() on whatever mfa_code_provider
    it was given, right after submitting credentials — this wrapper must
    pass that through to the real GmailMfaCodeProvider underneath, or the
    staleness-race fix never actually applies to live runs."""
    calls = []

    class FakeGmailProvider:
        def note_mfa_requested_at(self, timestamp_ms):
            calls.append(timestamp_ms)

        def __call__(self):
            return "123456"

    monkeypatch.setattr(runner, "GmailMfaCodeProvider", lambda emit, **k: FakeGmailProvider())
    manual = MfaWaiter(emit=lambda p: None)
    provider = runner.GmailThenManualMfaProvider(emit=lambda p: None, manual_waiter=manual)

    provider.note_mfa_requested_at(1234)

    assert calls == [1234]
