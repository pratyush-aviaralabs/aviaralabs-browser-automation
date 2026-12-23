import pytest

from dealercenter_agent.config import DBConfig
from dealercenter_agent.db.engine import get_engine, get_session_factory
from dealercenter_agent.db.models import (
    Base,
    Integration,
    IntegrationCredential,
    IntegrationRun,
    IntegrationRunStep,
    OutboundWebhook,
    Tenant,
)


@pytest.fixture
def db_session():
    cfg = DBConfig(_env_file=None, database_url="sqlite:///:memory:")
    engine = get_engine(cfg)
    Base.metadata.create_all(engine)
    SessionFactory = get_session_factory(cfg)
    SessionFactory.configure(bind=engine)
    session = SessionFactory()
    yield session
    session.close()


def test_integration_and_children_persist_and_relate(db_session):
    tenant = Tenant(name="Acme")
    db_session.add(tenant)
    db_session.flush()

    integration = Integration(
        tenant_id=tenant.id, integration_type="flowhub", display_name="Flowhub", status="connected"
    )
    db_session.add(integration)
    db_session.flush()

    cred = IntegrationCredential(integration_id=integration.id, username="u@acme.com", encrypted_password="ciphertext")
    webhook = OutboundWebhook(integration_id=integration.id, url="https://acme.example/hook", is_active=True)
    db_session.add_all([cred, webhook])
    db_session.flush()

    run = IntegrationRun(integration_id=integration.id, status="running")
    db_session.add(run)
    db_session.flush()

    step = IntegrationRunStep(
        integration_run_id=run.id, step_order=1, tool_name="FlowhubLoginTool", status="success", output_json={}
    )
    db_session.add(step)
    db_session.commit()

    assert db_session.get(IntegrationCredential, cred.id).integration_id == integration.id
    assert db_session.get(OutboundWebhook, webhook.id).integration_id == integration.id
    assert db_session.get(IntegrationRunStep, step.id).integration_run_id == run.id


def test_integration_type_is_unique_per_tenant(db_session):
    tenant = Tenant(name="Acme")
    db_session.add(tenant)
    db_session.flush()

    db_session.add(Integration(tenant_id=tenant.id, integration_type="flowhub", display_name="Flowhub", status="connected"))
    db_session.commit()

    db_session.add(Integration(tenant_id=tenant.id, integration_type="flowhub", display_name="Flowhub", status="connected"))
    with pytest.raises(Exception):
        db_session.commit()
