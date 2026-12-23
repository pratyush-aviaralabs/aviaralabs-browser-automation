import json
import queue
import threading

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from dealercenter_agent.db.models import Base, Integration, IntegrationRun
from dealercenter_agent.integrations import live_runner as live_runner_module
from dealercenter_agent.tools.base import StepFailure, ToolResult, ToolStatus


def _collect_emit():
    events = []
    return events, events.append


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    monkeypatch.setattr(live_runner_module, "_SESSION_FACTORY", session_factory)
    return session_factory


def _make_run(session_factory) -> int:
    with session_factory() as session:
        integration = Integration(tenant_id=9, integration_type="flowhub", display_name="Flowhub", status="connected")
        session.add(integration)
        session.flush()
        run = IntegrationRun(integration_id=integration.id, status="running")
        session.add(run)
        session.commit()
        return run.id


def test_refuses_to_start_when_session_lock_is_held(monkeypatch, db):
    run_id = _make_run(db)
    monkeypatch.setattr(live_runner_module, "try_acquire_session_lock", lambda lock_key=None: None)
    events, emit = _collect_emit()

    live_runner_module.run_flowhub_pipeline(
        run_id=run_id, date="2026-12-21", store_name="X", report_type="REC", tenant_id=9,
        username="u", password="p",
        webhook_url="https://hook.example.com/x", encrypted_webhook_secret=None,
        emit=emit, commands=queue.Queue(), stop_event=threading.Event(),
    )

    assert any(e.get("type") == "done" for e in events)

    with db() as session:
        run = session.get(IntegrationRun, run_id)
        assert run.status == "failed"
        assert run.failure_reason is not None


def test_runs_tool_chain_and_delivers_webhook_then_enters_interactive_loop(monkeypatch, db):
    run_id = _make_run(db)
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
        run_id=run_id, date="2026-12-21", store_name="Strawberry Fields - DTC", report_type="REC", tenant_id=9,
        username="u", password="p",
        webhook_url="https://hook.example.com/x", encrypted_webhook_secret=None,
        emit=emit, commands=queue.Queue(), stop_event=stop_event,
    )

    assert len(delivered_calls) == 1
    assert len(loop_calls) == 1

    # Confirmed live (2026-12-24): a hand-built log dict for
    # WebhookDelivery omitted "ts", which the frontend needs to render
    # a real time instead of "[Invalid Date]" — must go through the
    # shared _log() helper like every other step, not a raw emit().
    webhook_log = next(e for e in events if e.get("tool") == "WebhookDelivery")
    assert "ts" in webhook_log and webhook_log["ts"] is not None

    # Confirmed live (2026-12-24): FlowhubCategorySalesDownloadTool's
    # result.data carries raw csv_bytes, which websockets.send_json()
    # can't JSON-encode — _safe_send's blanket except swallowed the
    # resulting TypeError, so the Live Run UI silently never showed a
    # log line for this step at all, even though the download succeeded.
    # Every logged event must be JSON-serializable so that failure mode
    # can't recur, and the UI needs a way to confirm the download
    # actually happened (filename + size) instead of raw bytes.
    csv_log = next(e for e in events if e.get("tool") == "FlowhubCategorySalesDownloadTool")
    json.dumps(csv_log)
    assert csv_log["status"] == "success"
    assert csv_log["data"]["filename"] == "r.csv"
    assert csv_log["data"]["csv_size_bytes"] == 2
    assert "csv_bytes" not in csv_log["data"]

    # The two report types (Rec/Med) use different webhook URLs — the
    # Live Run log should show which one a delivery actually went to.
    assert webhook_log["data"]["webhook_url"] == "https://hook.example.com/x"

    with db() as session:
        run = session.get(IntegrationRun, run_id)
        assert run.status == "success"
        assert run.webhook_delivered is True
        assert run.webhook_response_status == 200


def test_login_failure_marks_integration_run_failed_with_reason(monkeypatch, db):
    run_id = _make_run(db)
    monkeypatch.setattr(live_runner_module, "try_acquire_session_lock", lambda lock_key=None: "tok")
    monkeypatch.setattr(live_runner_module, "release_session_lock", lambda token, lock_key=None: None)
    monkeypatch.setattr(live_runner_module, "create_playwright_driver", lambda **kw: _FakeDriverCtx())
    monkeypatch.setattr(live_runner_module, "_start_screencast", lambda page, emit: "fake_cdp")

    def _boom(self, driver, **kw):
        raise StepFailure("FlowhubLoginTool", "did not reach the Analytics page after login")

    monkeypatch.setattr(live_runner_module.FlowhubLoginTool, "run", _boom)
    loop_calls = []
    monkeypatch.setattr(live_runner_module, "_interactive_loop", lambda *a, **kw: loop_calls.append((a, kw)))

    events, emit = _collect_emit()

    live_runner_module.run_flowhub_pipeline(
        run_id=run_id, date="2026-12-21", store_name="X", report_type="REC", tenant_id=9,
        username="u", password="p",
        webhook_url="https://hook.example.com/x", encrypted_webhook_secret=None,
        emit=emit, commands=queue.Queue(), stop_event=threading.Event(),
    )

    assert loop_calls == []
    with db() as session:
        run = session.get(IntegrationRun, run_id)
        assert run.status == "failed"
        assert "Analytics" in run.failure_reason


class _FakeDriverCtx:
    def __enter__(self):
        class _Driver:
            page = object()
        return _Driver()

    def __exit__(self, *a):
        return False
