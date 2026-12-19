from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from dealercenter_agent.auth.backend import current_active_user
from dealercenter_agent.db.models import Base, Invoice, ROLE_SUPERADMIN, Tenant, User, Workflow, WorkflowRun
from dealercenter_agent.ingestion import status as s
from dealercenter_agent.web import app as app_module


@pytest.fixture
def client(monkeypatch):
    engine = create_engine("sqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    monkeypatch.setattr(app_module, "_SESSION_FACTORY", session_factory)

    with session_factory() as session:
        tenant = Tenant(name="Dev Dealer")
        session.add(tenant)
        workflow = Workflow(name="CostAdd pipeline")
        session.add(workflow)
        session.flush()

        invoice_a = Invoice(
            tenant_id=tenant.id,
            invoice_number="INV-2001",
            vendor_name="Jensen Tire & Auto",
            grand_total=100,
            invoice_date=date(2026, 11, 1),
            status=s.PROCESSED,
            callback_url="https://example.com/callback/a/",
        )
        invoice_b = Invoice(
            tenant_id=tenant.id,
            invoice_number="INV-2002",
            vendor_name="Omaha Glass",
            grand_total=250,
            invoice_date=date(2026, 11, 5),
            status=s.FAILED,
            callback_url="https://example.com/callback/b/",
        )
        session.add_all([invoice_a, invoice_b])
        session.flush()

        session.add_all(
            [
                WorkflowRun(
                    invoice_id=invoice_a.id,
                    workflow_id=workflow.id,
                    status="success",
                    started_at=datetime(2026, 11, 1, 9, 0),
                    finished_at=datetime(2026, 11, 1, 9, 1),
                ),
                WorkflowRun(
                    invoice_id=invoice_b.id,
                    workflow_id=workflow.id,
                    status="failed",
                    failure_category="upload.overlay_blocked",
                    started_at=datetime(2026, 11, 2, 9, 0),
                    finished_at=datetime(2026, 11, 2, 9, 1),
                ),
            ]
        )
        session.commit()

    active_user = User(
        email="test-active-user@test.com", hashed_password="x", is_active=True,
        is_superuser=False, is_verified=True, role=ROLE_SUPERADMIN, tenant_id=None,
    )
    app_module.app.dependency_overrides[current_active_user] = lambda: active_user

    yield TestClient(app_module.app)
    app_module.app.dependency_overrides.clear()


def test_list_workflow_runs_defaults_to_newest_first(client):
    resp = client.get("/workflow-runs")
    assert resp.status_code == 200
    numbers = [item["invoice_number"] for item in resp.json()["items"]]
    assert numbers == ["INV-2002", "INV-2001"]


def test_list_workflow_runs_includes_invoice_id_for_quick_jump_to_live_run(client):
    # Confirmed required (2026-12-15): the Workflow Runs page links each
    # row to Live Run (?invoice_id=...) for a one-click retry/view, same
    # as Invoices already does — needs invoice_id in the response to
    # build that link at all.
    resp = client.get("/workflow-runs")
    items = resp.json()["items"]
    assert len(items) == 2
    assert all("invoice_id" in item for item in items)
    assert all(isinstance(item["invoice_id"], int) for item in items)


def test_list_workflow_runs_search_matches_invoice_number(client):
    resp = client.get("/workflow-runs", params={"search": "2001"})
    numbers = [item["invoice_number"] for item in resp.json()["items"]]
    assert numbers == ["INV-2001"]


def test_list_workflow_runs_filters_by_status(client):
    resp = client.get("/workflow-runs", params={"status": "failed"})
    numbers = [item["invoice_number"] for item in resp.json()["items"]]
    assert numbers == ["INV-2002"]


def test_list_workflow_runs_filters_by_failure_category(client):
    resp = client.get("/workflow-runs", params={"failure_category": "upload.overlay_blocked"})
    numbers = [item["invoice_number"] for item in resp.json()["items"]]
    assert numbers == ["INV-2002"]


def test_list_workflow_runs_failure_categories_facet_returns_counts(client):
    resp = client.get("/workflow-runs/failure-categories")
    assert resp.status_code == 200
    categories = {row["category"]: row["count"] for row in resp.json()["categories"]}
    assert categories == {"upload.overlay_blocked": 1}


def test_list_workflow_runs_sorts_by_started_at_ascending(client):
    resp = client.get("/workflow-runs", params={"sort_by": "started_at", "sort_dir": "asc"})
    numbers = [item["invoice_number"] for item in resp.json()["items"]]
    assert numbers == ["INV-2001", "INV-2002"]


def test_list_workflow_runs_unknown_sort_by_falls_back_to_started_at(client):
    resp = client.get("/workflow-runs", params={"sort_by": "not_a_real_column"})
    assert resp.status_code == 200
    numbers = [item["invoice_number"] for item in resp.json()["items"]]
    assert numbers == ["INV-2002", "INV-2001"]
