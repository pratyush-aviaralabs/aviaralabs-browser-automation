import queue
import threading

import pytest

from dealercenter_agent.integrations import live_runner as live_runner_module
from dealercenter_agent.tools.base import ToolResult, ToolStatus


def _collect_emit():
    events = []
    return events, events.append


def test_refuses_to_start_when_session_lock_is_held(monkeypatch):
    monkeypatch.setattr(live_runner_module, "try_acquire_session_lock", lambda lock_key=None: None)
    events, emit = _collect_emit()

    live_runner_module.run_flowhub_pipeline(
        run_id=1, date="2026-12-21", store_name="X", report_type="REC", tenant_id=9,
        username="u", password="p",
        webhook_url="https://hook.example.com/x", encrypted_webhook_secret=None,
        emit=emit, commands=queue.Queue(), stop_event=threading.Event(),
    )

    assert any(e.get("type") == "done" for e in events)


def test_runs_tool_chain_and_delivers_webhook_then_enters_interactive_loop(monkeypatch):
    monkeypatch.setattr(live_runner_module, "try_acquire_session_lock", lambda lock_key=None: "tok")
    monkeypatch.setattr(live_runner_module, "release_session_lock", lambda token, lock_key=None: None)
    monkeypatch.setattr(live_runner_module, "create_playwright_driver", lambda **kw: _FakeDriverCtx())
    monkeypatch.setattr(live_runner_module, "_start_screencast", lambda page, emit: "fake_cdp")
    monkeypatch.setattr(live_runner_module.FlowhubLoginTool, "run", lambda self, driver, **kw: ToolResult(status=ToolStatus.SUCCESS, data={}))
    monkeypatch.setattr(live_runner_module.FlowhubAccountingReportTool, "run", lambda self, driver, **kw: ToolResult(status=ToolStatus.SUCCESS, data={"date": "2026-12-21", "CASH": 1.0, "DEBIT": 0.0, "AEROPAY": 1.0}))
    monkeypatch.setattr(live_runner_module.FlowhubCategorySalesDownloadTool, "run", lambda self, driver, **kw: ToolResult(status=ToolStatus.SUCCESS, data={"filename": "r.csv", "csv_bytes": b"a\n"}))
    delivered_calls = []
    monkeypatch.setattr(live_runner_module, "deliver_workflow_webhook", lambda *a, **kw: (delivered_calls.append((a, kw)) or (True, 200)))
    loop_calls = []
    monkeypatch.setattr(live_runner_module, "_interactive_loop", lambda *a, **kw: loop_calls.append((a, kw)))

    events, emit = _collect_emit()
    stop_event = threading.Event()
    stop_event.set()  # interactive loop is faked out, but keep this realistic

    live_runner_module.run_flowhub_pipeline(
        run_id=1, date="2026-12-21", store_name="Strawberry Fields - DTC", report_type="REC", tenant_id=9,
        username="u", password="p",
        webhook_url="https://hook.example.com/x", encrypted_webhook_secret=None,
        emit=emit, commands=queue.Queue(), stop_event=stop_event,
    )

    assert len(delivered_calls) == 1
    assert len(loop_calls) == 1


class _FakeDriverCtx:
    def __enter__(self):
        class _Driver:
            page = object()
        return _Driver()

    def __exit__(self, *a):
        return False
