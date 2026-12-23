import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from dealercenter_agent.db.models import AuthSession, Base, Integration, IntegrationCredential, IntegrationRun, IntegrationRunStep, IntegrationWorkflow, OutboundWebhook, Tenant
from dealercenter_agent.integrations import jobs
from dealercenter_agent.tools.base import StepFailure, ToolResult, ToolStatus
from dealercenter_agent.utils.crypto import encrypt_secret


def test_queue_name_is_deterministic_per_tenant(monkeypatch):
    import fakeredis

    from dealercenter_agent.queue import connection as connection_module
    from dealercenter_agent.queue.connection import get_flowhub_run_queue

    monkeypatch.setattr(connection_module, "_redis_conn", fakeredis.FakeStrictRedis())
    monkeypatch.setattr(connection_module, "_flowhub_run_queues", {})

    queue_a = get_flowhub_run_queue(42)
    assert queue_a.name == "flowhub_run_42"
    assert get_flowhub_run_queue(42) is queue_a


class _FakeDriverContext:
    def __init__(self, driver):
        self.driver = driver

    def __enter__(self):
        return self.driver

    def __exit__(self, *args):
        return False


class _FakeFlowhubTool:
    result: ToolResult | None = None
    error: Exception | None = None

    def run(self, *args, **kwargs):
        if self.error is not None:
            raise self.error
        return self.result


def _make_tool_class(result=None, error=None):
    return type("_FakeFlowhubTool", (_FakeFlowhubTool,), {"result": result, "error": error})


class _FakeDriver:
    def save_session(self) -> dict:
        return {"cookies": ["new-session"]}


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    monkeypatch.setattr(jobs, "_SESSION_FACTORY", session_factory)
    monkeypatch.setattr(jobs, "create_playwright_driver", lambda **kwargs: _FakeDriverContext(_FakeDriver()))
    monkeypatch.setenv("INTEGRATION_CREDENTIAL_KEY", "mUQxv2u5XsBOT_yfwB0qaZ8_1dCn-mhXwLDbGq6qnF0=")
    return session_factory


def _make_run(session_factory) -> tuple[int, int]:
    with session_factory() as session:
        tenant = Tenant(name="Acme")
        session.add(tenant)
        session.flush()
        integration = Integration(tenant_id=tenant.id, integration_type="flowhub", display_name="Flowhub", status="connected")
        session.add(integration)
        session.flush()
        cred = IntegrationCredential(integration_id=integration.id, username="u@acme.com", encrypted_password=encrypt_secret("p"))
        webhook = OutboundWebhook(integration_id=integration.id, url="https://acme.example/hook", is_active=True)
        session.add_all([cred, webhook])
        run = IntegrationRun(integration_id=integration.id, status="running")
        session.add(run)
        session.commit()
        return run.id, tenant.id


def test_process_integration_run_success_path(monkeypatch, db):
    run_id, tenant_id = _make_run(db)
    monkeypatch.setattr(jobs, "FlowhubLoginTool", _make_tool_class(ToolResult(status=ToolStatus.SUCCESS, data={"reused_session": False})))
    delivered = []
    monkeypatch.setattr(jobs, "deliver_webhook_result", lambda run, webhook, integration_type: delivered.append(run.id))

    jobs.process_integration_run(run_id)

    with db() as session:
        run = session.get(IntegrationRun, run_id)
        assert run.status == "success"
        assert run.finished_at is not None
        steps = session.scalars(select(IntegrationRunStep).where(IntegrationRunStep.integration_run_id == run_id)).all()
        assert len(steps) == 1
        assert steps[0].tool_name == "FlowhubLoginTool"
        assert steps[0].status == "success"
        auth_session = session.scalars(select(AuthSession).where(AuthSession.tenant_id == tenant_id)).first()
        assert auth_session is not None
        assert auth_session.storage_state_json == {"cookies": ["new-session"]}

    assert delivered == [run_id]


def test_process_integration_run_failure_path_records_reason(monkeypatch, db):
    run_id, _ = _make_run(db)
    monkeypatch.setattr(jobs, "FlowhubLoginTool", _make_tool_class(error=StepFailure("FlowhubLoginTool", "login failed")))
    monkeypatch.setattr(jobs, "deliver_webhook_result", lambda run, webhook, integration_type: None)

    jobs.process_integration_run(run_id)

    with db() as session:
        run = session.get(IntegrationRun, run_id)
        assert run.status == "failed"
        assert run.failure_reason == "login failed"
        steps = session.scalars(select(IntegrationRunStep).where(IntegrationRunStep.integration_run_id == run_id)).all()
        assert steps[0].status == "failed"


def _make_workflow_run(session_factory) -> int:
    with session_factory() as session:
        tenant = Tenant(name="Acme")
        session.add(tenant)
        session.flush()
        integration = Integration(tenant_id=tenant.id, integration_type="flowhub", display_name="Flowhub", status="connected")
        session.add(integration)
        session.flush()
        cred = IntegrationCredential(integration_id=integration.id, username="u@acme.com", encrypted_password=encrypt_secret("p"))
        workflow = IntegrationWorkflow(
            integration_id=integration.id, workflow_key="accounting_rec", display_name="Accounting (Rec)",
            report_type="REC", store_name="Strawberry Fields - DTC", webhook_url="https://hook.example.com/x", is_active=True,
        )
        session.add_all([cred, workflow])
        session.flush()
        run = IntegrationRun(integration_id=integration.id, status="running", integration_workflow_id=workflow.id)
        session.add(run)
        session.commit()
        return run.id


def test_process_integration_workflow_run_runs_tools_and_delivers_webhook(monkeypatch, db):
    run_id = _make_workflow_run(db)
    monkeypatch.setattr(jobs, "FlowhubLoginTool", _make_tool_class(ToolResult(status=ToolStatus.SUCCESS, data={})))
    monkeypatch.setattr(
        jobs, "FlowhubAccountingReportTool",
        _make_tool_class(ToolResult(status=ToolStatus.SUCCESS, data={"date": "2026-12-21", "CASH": 1.0, "DEBIT": 0.0, "AEROPAY": 1.0})),
    )
    monkeypatch.setattr(
        jobs, "FlowhubCategorySalesDownloadTool",
        _make_tool_class(ToolResult(status=ToolStatus.SUCCESS, data={"filename": "r.csv", "csv_bytes": b"a,b\n"})),
    )
    delivered_calls = []
    monkeypatch.setattr(jobs, "deliver_workflow_webhook", lambda *a, **kw: (delivered_calls.append((a, kw)) or (True, 200)))

    jobs.process_integration_workflow_run(run_id)

    with db() as session:
        finished = session.get(IntegrationRun, run_id)
        assert finished.status == "success"
        assert finished.webhook_delivered is True
        assert finished.webhook_response_status == 200
        steps = session.scalars(
            select(IntegrationRunStep).where(IntegrationRunStep.integration_run_id == run_id).order_by(IntegrationRunStep.step_order)
        ).all()
        assert [s.tool_name for s in steps] == ["FlowhubLoginTool", "FlowhubAccountingReportTool", "FlowhubCategorySalesDownloadTool"]
        assert steps[2].output_json == {"filename": "r.csv", "csv_bytes_length": 4}
    assert len(delivered_calls) == 1


def test_process_integration_workflow_run_failure_path_records_reason(monkeypatch, db):
    run_id = _make_workflow_run(db)
    monkeypatch.setattr(jobs, "FlowhubLoginTool", _make_tool_class(ToolResult(status=ToolStatus.SUCCESS, data={})))
    monkeypatch.setattr(
        jobs, "FlowhubAccountingReportTool",
        _make_tool_class(error=StepFailure("FlowhubAccountingReportTool", "detail table never appeared")),
    )
    delivered_calls = []
    monkeypatch.setattr(jobs, "deliver_workflow_webhook", lambda *a, **kw: (delivered_calls.append((a, kw)) or (True, 200)))

    jobs.process_integration_workflow_run(run_id)

    with db() as session:
        finished = session.get(IntegrationRun, run_id)
        assert finished.status == "failed"
        assert finished.failure_reason == "detail table never appeared"
    assert delivered_calls == []
