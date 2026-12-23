from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from dealercenter_agent.auth.backend import current_active_user
from dealercenter_agent.db.models import Base, ROLE_ADMIN, Invoice, Tenant, User, Workflow, WorkflowRun
from dealercenter_agent.ingestion import status as s
from dealercenter_agent.web import app as app_module


@pytest.fixture
def two_tenant_setup(monkeypatch):
    engine = create_engine("sqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    monkeypatch.setattr(app_module, "_SESSION_FACTORY", session_factory)

    with session_factory() as session:
        tenant_a = Tenant(name="A")
        tenant_b = Tenant(name="B")
        session.add_all([tenant_a, tenant_b])
        workflow = Workflow(name="CostAdd pipeline")
        session.add(workflow)
        session.flush()

        invoice_a = Invoice(
            tenant_id=tenant_a.id,
            invoice_number="INV-A-1",
            vendor_name="Org A Vendor",
            grand_total=100,
            invoice_date=date(2026, 11, 1),
            status=s.READY_FOR_PROCESSING,
            failure_category=None,
            callback_url="https://example.com/callback/a/",
        )
        invoice_b = Invoice(
            tenant_id=tenant_b.id,
            invoice_number="INV-B-1",
            vendor_name="Org B Vendor",
            grand_total=200,
            invoice_date=date(2026, 11, 2),
            status=s.FAILED,
            failure_category="search.not_found",
            callback_url="https://example.com/callback/b/",
        )
        session.add_all([invoice_a, invoice_b])
        session.flush()

        run_b = WorkflowRun(invoice_id=invoice_b.id, workflow_id=workflow.id, status="failed", failure_category="search.not_found")
        session.add(run_b)
        session.commit()

        tenant_a_id, tenant_b_id = tenant_a.id, tenant_b.id
        invoice_a_id, invoice_b_id = invoice_a.id, invoice_b.id
        run_b_id = run_b.id

    admin_a = User(
        email="a@test.com", hashed_password="x", is_active=True, is_superuser=False,
        is_verified=True, role=ROLE_ADMIN, tenant_id=tenant_a_id,
    )

    def _as(user):
        app_module.app.dependency_overrides[current_active_user] = lambda: user
        return TestClient(app_module.app)

    yield _as, admin_a, invoice_a_id, invoice_b_id, run_b_id
    app_module.app.dependency_overrides.clear()


def test_admin_only_lists_their_own_tenants_invoices(two_tenant_setup):
    client_fn, admin_a, invoice_a_id, invoice_b_id, run_b_id = two_tenant_setup
    resp = client_fn(admin_a).get("/invoices")
    numbers = {item["invoice_number"] for item in resp.json()["items"]}
    assert numbers == {"INV-A-1"}


def test_admin_cannot_fetch_another_tenants_invoice_detail(two_tenant_setup):
    client_fn, admin_a, invoice_a_id, invoice_b_id, run_b_id = two_tenant_setup
    resp = client_fn(admin_a).get(f"/invoices/{invoice_b_id}")
    assert resp.status_code == 404


def test_admin_cannot_bulk_run_another_tenants_invoice(two_tenant_setup):
    client_fn, admin_a, invoice_a_id, invoice_b_id, run_b_id = two_tenant_setup
    resp = client_fn(admin_a).post("/invoices/bulk-run", json={"invoice_ids": [invoice_b_id]})
    assert resp.status_code == 200
    body = resp.json()
    assert body["queued"] == []
    assert body["skipped"][0]["id"] == invoice_b_id


def test_admin_cannot_sync_callback_another_tenants_invoice(two_tenant_setup):
    client_fn, admin_a, invoice_a_id, invoice_b_id, run_b_id = two_tenant_setup
    resp = client_fn(admin_a).post(f"/invoices/{invoice_b_id}/sync-callback")
    assert resp.status_code == 404


def test_admin_only_sees_their_own_tenants_failure_categories(two_tenant_setup):
    client_fn, admin_a, invoice_a_id, invoice_b_id, run_b_id = two_tenant_setup
    resp = client_fn(admin_a).get("/invoices/failure-categories")
    assert resp.json()["categories"] == []


def test_admin_only_lists_their_own_tenants_workflow_runs(two_tenant_setup):
    client_fn, admin_a, invoice_a_id, invoice_b_id, run_b_id = two_tenant_setup
    resp = client_fn(admin_a).get("/workflow-runs")
    assert resp.json()["items"] == []


def test_admin_cannot_fetch_another_tenants_workflow_run_detail(two_tenant_setup):
    client_fn, admin_a, invoice_a_id, invoice_b_id, run_b_id = two_tenant_setup
    resp = client_fn(admin_a).get(f"/workflow-runs/{run_b_id}")
    assert resp.status_code == 404


def test_admin_only_sees_their_own_tenants_workflow_run_failure_categories(two_tenant_setup):
    client_fn, admin_a, invoice_a_id, invoice_b_id, run_b_id = two_tenant_setup
    resp = client_fn(admin_a).get("/workflow-runs/failure-categories")
    assert resp.json()["categories"] == []
