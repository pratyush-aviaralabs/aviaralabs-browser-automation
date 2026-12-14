from datetime import date, datetime

import pytest

from dealercenter_agent.config import DBConfig
from dealercenter_agent.db.engine import get_engine, get_session_factory
from dealercenter_agent.db.models import (
    Base,
    DealerCenterCredentials,
    Escalation,
    GmailMfaConnection,
    Invoice,
    ROLE_ADMIN,
    ROLE_SUPERADMIN,
    Tenant,
    ToolRun,
    User,
    OAuthAccount,
    Workflow,
    WorkflowRun,
    WorkflowStep,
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


def test_user_round_trip_with_role_and_tenant(db_session):
    tenant = Tenant(name="Tailgate")
    db_session.add(tenant)
    db_session.flush()
    admin = User(
        email="admin@example.com", hashed_password="x",
        is_active=True, is_superuser=False, is_verified=True,
        role=ROLE_ADMIN, tenant_id=tenant.id,
    )
    superadmin = User(
        email="software@aviaralabs.com", hashed_password="x",
        is_active=True, is_superuser=False, is_verified=True,
        role=ROLE_SUPERADMIN, tenant_id=None,
    )
    db_session.add_all([admin, superadmin])
    db_session.commit()

    fetched_admin = db_session.get(User, admin.id)
    fetched_superadmin = db_session.get(User, superadmin.id)
    assert fetched_admin.role == ROLE_ADMIN
    assert fetched_admin.tenant_id == tenant.id
    assert fetched_superadmin.role == ROLE_SUPERADMIN
    assert fetched_superadmin.tenant_id is None


def test_invoice_round_trip_stores_full_vin(db_session):
    tenant = Tenant(name="Tailgate Motor Co")
    db_session.add(tenant)
    db_session.flush()

    inv = Invoice(
        tenant_id=tenant.id,
        invoice_number="110011350",
        vendor_name="Jensen",
        grand_total=250.00,
        invoice_date=date(2026, 11, 17),
        vin="1FTFW1E81NFA12345",
        status="queued",
        payload_json={},
        callback_url="https://example.com/cb",
    )
    db_session.add(inv)
    db_session.commit()

    fetched = db_session.get(Invoice, inv.id)
    assert fetched.vin == "1FTFW1E81NFA12345"
    assert fetched.status == "queued"
    assert fetched.tenant_id == tenant.id


def test_tool_run_zero_llm_cost_by_default(db_session):
    tenant = Tenant(name="T")
    db_session.add(tenant)
    db_session.flush()
    inv = Invoice(
        tenant_id=tenant.id, invoice_number="X", vendor_name="V", grand_total=1,
        invoice_date=date(2026, 1, 1), status="queued", payload_json={},
        callback_url="https://x",
    )
    db_session.add(inv)
    db_session.flush()

    run = ToolRun(
        invoice_id=inv.id, tool_name="LoginTool", input_json={}, output_json={},
        status="success", duration_ms=120,
    )
    db_session.add(run)
    db_session.commit()

    assert db_session.get(ToolRun, run.id).llm_cost_usd == 0


def test_workflow_step_sequence_is_queryable_and_orderable(db_session):
    wf = Workflow(name="dealercenter_cost_add", version=1)
    db_session.add(wf)
    db_session.flush()

    db_session.add_all([
        WorkflowStep(workflow_id=wf.id, step_order=1, tool_name="LoginTool"),
        WorkflowStep(workflow_id=wf.id, step_order=2, tool_name="SearchInvoiceTool"),
    ])
    db_session.commit()

    steps = (
        db_session.query(WorkflowStep)
        .filter_by(workflow_id=wf.id)
        .order_by(WorkflowStep.step_order)
        .all()
    )
    assert [s.tool_name for s in steps] == ["LoginTool", "SearchInvoiceTool"]


def test_workflow_run_tracks_current_step_for_retry(db_session):
    tenant = Tenant(name="T")
    wf = Workflow(name="dealercenter_cost_add", version=1)
    db_session.add_all([tenant, wf])
    db_session.flush()
    inv = Invoice(
        tenant_id=tenant.id, invoice_number="X", vendor_name="V", grand_total=1,
        invoice_date=date(2026, 1, 1), status="processing", payload_json={},
        callback_url="https://x",
    )
    db_session.add(inv)
    db_session.flush()

    run = WorkflowRun(invoice_id=inv.id, workflow_id=wf.id, status="failed", current_step_order=3)
    db_session.add(run)
    db_session.commit()

    fetched = db_session.get(WorkflowRun, run.id)
    assert fetched.current_step_order == 3
    assert fetched.status == "failed"


def test_escalation_links_to_workflow_run(db_session):
    tenant = Tenant(name="T")
    wf = Workflow(name="wf", version=1)
    db_session.add_all([tenant, wf])
    db_session.flush()
    inv = Invoice(
        tenant_id=tenant.id, invoice_number="X", vendor_name="V", grand_total=1,
        invoice_date=date(2026, 1, 1), status="failed", payload_json={},
        callback_url="https://x",
    )
    db_session.add(inv)
    db_session.flush()
    run = WorkflowRun(invoice_id=inv.id, workflow_id=wf.id, status="escalated")
    db_session.add(run)
    db_session.flush()

    esc = Escalation(invoice_id=inv.id, workflow_run_id=run.id, reason="vendor not found")
    db_session.add(esc)
    db_session.commit()

    assert db_session.get(Escalation, esc.id).workflow_run_id == run.id


def test_gmail_mfa_connection_round_trip(db_session):
    conn = GmailMfaConnection(
        connected_email="software@aviaralabs.com",
        access_token="at-1", refresh_token="rt-1",
        token_expires_at=datetime(2026, 12, 10, 12, 0),
    )
    db_session.add(conn)
    db_session.commit()
    fetched = db_session.get(GmailMfaConnection, conn.id)
    assert fetched.connected_email == "software@aviaralabs.com"


def test_dealercenter_credentials_round_trip(db_session):
    creds = DealerCenterCredentials(username="dc-user", password="dc-pass")
    db_session.add(creds)
    db_session.commit()
    fetched = db_session.get(DealerCenterCredentials, creds.id)
    assert fetched.username == "dc-user"
    assert fetched.password == "dc-pass"
