from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from dealercenter_agent.db.models import Base, Integration, IntegrationWorkflow, IntegrationWorkflowSchedule
from dealercenter_agent.integrations import workflow_schedule_tick as tick_module


@pytest.fixture
def session_factory(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(tick_module, "_SESSION_FACTORY", factory)
    return factory


@pytest.fixture
def due_schedule(session_factory):
    with session_factory() as session:
        integration = Integration(tenant_id=5, integration_type="flowhub", display_name="Flowhub", status="connected")
        session.add(integration)
        session.flush()
        workflow = IntegrationWorkflow(
            integration_id=integration.id, workflow_key="accounting_rec", display_name="Accounting (Rec)",
            report_type="REC", store_name="Strawberry Fields - DTC", webhook_url="https://hook.example.com/x", is_active=True,
        )
        session.add(workflow)
        session.flush()
        schedule = IntegrationWorkflowSchedule(
            integration_workflow_id=workflow.id, frequency_unit="DAY", time_of_day="06:00",
            timezone="UTC", is_active=True, next_run_at=datetime(2026, 12, 23, 6, 0, 0),
        )
        session.add(schedule)
        session.commit()
        return schedule.id, workflow.id, integration.tenant_id


def test_due_schedule_fires_enqueues_and_computes_date(monkeypatch, session_factory, due_schedule):
    schedule_id, workflow_id, tenant_id = due_schedule
    enqueued = []
    monkeypatch.setattr(tick_module, "get_flowhub_run_queue", lambda tid: type("Q", (), {"enqueue": lambda self, fn, run_id: enqueued.append((tid, fn, run_id))})())

    fired = tick_module.run_due_integration_workflow_schedules(now=datetime(2026, 12, 23, 6, 30, 0))

    assert fired == [schedule_id]
    assert len(enqueued) == 1
    assert enqueued[0][0] == tenant_id
    assert enqueued[0][1] is tick_module.process_integration_workflow_run

    with session_factory() as session:
        from dealercenter_agent.db.models import IntegrationRun
        run = session.scalars(select(IntegrationRun).where(IntegrationRun.integration_workflow_id == workflow_id)).first()
        assert run is not None
        assert run.status == "running"


def test_not_yet_due_schedule_does_not_fire(monkeypatch, session_factory, due_schedule):
    fired = tick_module.run_due_integration_workflow_schedules(now=datetime(2026, 12, 23, 5, 0, 0))
    assert fired == []
