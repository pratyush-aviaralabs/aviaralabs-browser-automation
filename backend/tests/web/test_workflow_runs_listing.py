from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from dealercenter_agent.db.models import Base, Invoice, Tenant, Workflow, WorkflowRun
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
                    started_at=datetime(2026, 11, 2, 9, 0),
                    finished_at=datetime(2026, 11, 2, 9, 1),
                ),
            ]
        )
        session.commit()

    return TestClient(app_module.app)


def test_list_workflow_runs_defaults_to_newest_first(client):
    resp = client.get("/workflow-runs")
    assert resp.status_code == 200
    numbers = [item["invoice_number"] for item in resp.json()["items"]]
    assert numbers == ["INV-2002", "INV-2001"]


def test_list_workflow_runs_search_matches_invoice_number(client):
    resp = client.get("/workflow-runs", params={"search": "2001"})
    numbers = [item["invoice_number"] for item in resp.json()["items"]]
    assert numbers == ["INV-2001"]


def test_list_workflow_runs_filters_by_status(client):
    resp = client.get("/workflow-runs", params={"status": "failed"})
    numbers = [item["invoice_number"] for item in resp.json()["items"]]
    assert numbers == ["INV-2002"]


def test_list_workflow_runs_sorts_by_started_at_ascending(client):
    resp = client.get("/workflow-runs", params={"sort_by": "started_at", "sort_dir": "asc"})
    numbers = [item["invoice_number"] for item in resp.json()["items"]]
    assert numbers == ["INV-2001", "INV-2002"]


def test_list_workflow_runs_unknown_sort_by_falls_back_to_started_at(client):
    resp = client.get("/workflow-runs", params={"sort_by": "not_a_real_column"})
    assert resp.status_code == 200
    numbers = [item["invoice_number"] for item in resp.json()["items"]]
    assert numbers == ["INV-2002", "INV-2001"]
