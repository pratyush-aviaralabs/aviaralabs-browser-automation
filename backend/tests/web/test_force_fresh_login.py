"""BROWSER_FORCE_FRESH_LOGIN — a testing-only escape hatch so
"Login / Refresh Session" can be made to force MFA on every single
click (by ignoring the real saved session and never persisting what it
gets), without disturbing the real .auth_state.json the headless queue
depends on. Scoped to run_login_refresh_session only — run_pipeline and
the headless queue never read this flag."""

import pytest

from dealercenter_agent.web import runner


class _FakeDriver:
    def save_session(self):
        return {"cookies": ["fake"]}

    @property
    def page(self):
        return object()


class _FakeDriverContext:
    def __init__(self, captured, storage_state):
        self._captured = captured
        self._storage_state = storage_state

    def __enter__(self):
        self._captured["storage_state"] = self._storage_state
        return _FakeDriver()

    def __exit__(self, *args):
        return False


@pytest.fixture(autouse=True)
def _common_mocks(monkeypatch):
    monkeypatch.setattr(runner, "try_acquire_session_lock", lambda: "token")
    monkeypatch.setattr(runner, "release_session_lock", lambda token: None)
    monkeypatch.setattr(runner, "_start_screencast", lambda page, emit: None)
    monkeypatch.setattr(runner, "get_dealercenter_credentials", lambda: ("user", "pass"))
    monkeypatch.setattr(runner, "LoginTool", lambda: _StubLoginTool())
    monkeypatch.setattr(runner, "_load_saved_state", lambda: {"cookies": ["real-saved-session"]})


class _StubLoginTool:
    def run(self, driver, **kwargs):
        from dealercenter_agent.tools.base import ToolResult, ToolStatus
        return ToolResult(status=ToolStatus.SUCCESS, data={"reused_session": False})


def test_force_fresh_login_ignores_saved_state_and_skips_save(monkeypatch):
    monkeypatch.setattr(runner, "BrowserConfig", lambda: type("Cfg", (), {"force_fresh_login": True})())
    captured = {}
    monkeypatch.setattr(runner, "create_playwright_driver",
                         lambda **kwargs: _FakeDriverContext(captured, kwargs.get("storage_state")))
    saved = []
    monkeypatch.setattr(runner, "_save_state", lambda state: saved.append(state))

    runner.run_login_refresh_session(emit=lambda p: None, mfa_waiter=lambda: "123456")

    assert captured["storage_state"] is None
    assert saved == []


def test_default_behavior_is_unchanged_when_flag_is_off(monkeypatch):
    monkeypatch.setattr(runner, "BrowserConfig", lambda: type("Cfg", (), {"force_fresh_login": False})())
    captured = {}
    monkeypatch.setattr(runner, "create_playwright_driver",
                         lambda **kwargs: _FakeDriverContext(captured, kwargs.get("storage_state")))
    saved = []
    monkeypatch.setattr(runner, "_save_state", lambda state: saved.append(state))

    runner.run_login_refresh_session(emit=lambda p: None, mfa_waiter=lambda: "123456")

    assert captured["storage_state"] == {"cookies": ["real-saved-session"]}
    assert saved == [{"cookies": ["fake"]}]
