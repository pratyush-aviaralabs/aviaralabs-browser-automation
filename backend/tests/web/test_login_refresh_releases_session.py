"""Confirmed live (2026-12-10): /login/refresh's background thread had
no interactive loop and never set its own RunState.stop_event — the
in-process "only one session at a time" guard (_active_session_running
in app.py) only clears on a clean WebSocket disconnect with zero
remaining clients, which never happened here (the page can navigate
away, lose its tab, or simply never send a close frame). Once that
happened once, _ACTIVE_RUN_ID stayed "active" forever, and every
subsequent /login/refresh (and /run, /inspect/start) 409'd with "A
session is already active" until the process was restarted.
_run_login_refresh_and_release must release the guard itself the
moment the login/refresh thread actually finishes, independent of
whatever the client's WebSocket does."""

from dealercenter_agent.web import app as app_module
from dealercenter_agent.web import run_state as run_state_module


def test_run_login_refresh_and_release_sets_stop_event_on_success(monkeypatch):
    monkeypatch.setattr(app_module, "run_login_refresh_session", lambda emit, mfa_waiter: None)
    run_id = "run-1"
    state = run_state_module.RunState()
    run_state_module.RUNS[run_id] = state
    run_state_module.claim_active_run(run_id)

    app_module._run_login_refresh_and_release(run_id, lambda payload: None, mfa_waiter=lambda: "")

    assert state.stop_event.is_set()
    assert run_state_module.active_session_running() is False


def test_run_login_refresh_and_release_sets_stop_event_even_on_failure(monkeypatch):
    def _boom(emit, mfa_waiter):
        raise RuntimeError("login blew up")

    monkeypatch.setattr(app_module, "run_login_refresh_session", _boom)
    run_id = "run-2"
    state = run_state_module.RunState()
    run_state_module.RUNS[run_id] = state
    run_state_module.claim_active_run(run_id)

    try:
        app_module._run_login_refresh_and_release(run_id, lambda payload: None, mfa_waiter=lambda: "")
    except RuntimeError:
        pass

    assert state.stop_event.is_set()
    assert run_state_module.active_session_running() is False
