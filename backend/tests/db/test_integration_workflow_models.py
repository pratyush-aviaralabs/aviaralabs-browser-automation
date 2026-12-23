from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from dealercenter_agent.db.models import (
    Base, Integration, IntegrationRun, IntegrationWorkflow, IntegrationWorkflowSchedule,
)


def test_integration_workflow_round_trips_with_schedule(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    with Session() as session:
        integration = Integration(tenant_id=1, integration_type="flowhub", display_name="Flowhub", status="connected")
        session.add(integration)
        session.flush()

        workflow = IntegrationWorkflow(
            integration_id=integration.id,
            workflow_key="accounting_rec",
            display_name="Accounting (Rec)",
            report_type="REC",
            store_name="Strawberry Fields - DTC",
            webhook_url="https://hook.us2.make.com/u7h3uguvemy0p0ycqoc2gne23kmuibsn",
            is_active=True,
        )
        session.add(workflow)
        session.flush()

        schedule = IntegrationWorkflowSchedule(
            integration_workflow_id=workflow.id,
            frequency_unit="DAY",
            time_of_day="06:00",
            timezone="America/Denver",
            is_active=True,
        )
        session.add(schedule)

        run = IntegrationRun(integration_id=integration.id, status="running", integration_workflow_id=workflow.id)
        session.add(run)
        session.commit()

        assert session.get(IntegrationWorkflow, workflow.id).workflow_key == "accounting_rec"
        assert session.get(IntegrationWorkflowSchedule, schedule.id).integration_workflow_id == workflow.id
        assert session.get(IntegrationRun, run.id).integration_workflow_id == workflow.id


def test_existing_integration_run_without_workflow_still_works(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'test2.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    with Session() as session:
        integration = Integration(tenant_id=1, integration_type="flowhub", display_name="Flowhub", status="connected")
        session.add(integration)
        session.flush()
        run = IntegrationRun(integration_id=integration.id, status="running")
        session.add(run)
        session.commit()
        assert session.get(IntegrationRun, run.id).integration_workflow_id is None
