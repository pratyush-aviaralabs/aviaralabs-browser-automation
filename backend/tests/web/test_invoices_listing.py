from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from dealercenter_agent.auth.backend import current_active_user
from dealercenter_agent.db.models import Base, Invoice, ROLE_SUPERADMIN, Tenant, User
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
        session.flush()
        session.add_all(
            [
                Invoice(
                    tenant_id=tenant.id,
                    invoice_number="INV-1001",
                    vendor_name="Jensen Tire & Auto",
                    grand_total=100,
                    invoice_date=date(2026, 11, 1),
                    status=s.READY_FOR_PROCESSING,
                    vin="1FTFW1E81NFAG16336",
                    callback_url="https://example.com/callback/1/",
                ),
                Invoice(
                    tenant_id=tenant.id,
                    invoice_number="INV-1002",
                    vendor_name="Omaha Glass",
                    grand_total=250,
                    invoice_date=date(2026, 11, 5),
                    status=s.FAILED,
                    stock_number="22421",
                    failure_category="search.not_found",
                    callback_url="https://example.com/callback/2/",
                ),
                Invoice(
                    tenant_id=tenant.id,
                    invoice_number="INV-1003",
                    vendor_name="Jensen Tire & Auto",
                    grand_total=50,
                    invoice_date=date(2026, 11, 10),
                    status=s.PROCESSED,
                    callback_url="https://example.com/callback/3/",
                ),
                Invoice(
                    tenant_id=tenant.id,
                    invoice_number="INV-1004",
                    vendor_name="Jensen Tire & Auto",
                    grand_total=75,
                    invoice_date=date(2026, 11, 12),
                    status=s.FAILED,
                    failure_category="upload.overlay_blocked",
                    callback_url="https://example.com/callback/4/",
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


def test_list_invoices_defaults_to_newest_first(client):
    resp = client.get("/invoices")
    assert resp.status_code == 200
    numbers = [item["invoice_number"] for item in resp.json()["items"]]
    assert numbers == ["INV-1004", "INV-1003", "INV-1002", "INV-1001"]


def test_list_invoices_search_matches_vendor_name(client):
    resp = client.get("/invoices", params={"search": "Jensen"})
    numbers = {item["invoice_number"] for item in resp.json()["items"]}
    assert numbers == {"INV-1001", "INV-1003", "INV-1004"}


def test_list_invoices_search_matches_vin(client):
    resp = client.get("/invoices", params={"search": "G16336"})
    numbers = {item["invoice_number"] for item in resp.json()["items"]}
    assert numbers == {"INV-1001"}


def test_list_invoices_search_matches_stock_number(client):
    resp = client.get("/invoices", params={"search": "22421"})
    numbers = {item["invoice_number"] for item in resp.json()["items"]}
    assert numbers == {"INV-1002"}


def test_list_invoices_search_matches_invoice_number(client):
    resp = client.get("/invoices", params={"search": "1002"})
    numbers = {item["invoice_number"] for item in resp.json()["items"]}
    assert numbers == {"INV-1002"}


def test_list_invoices_filters_by_status(client):
    resp = client.get("/invoices", params={"status": "FAILED"})
    numbers = {item["invoice_number"] for item in resp.json()["items"]}
    assert numbers == {"INV-1002", "INV-1004"}


def test_list_invoices_filters_by_failure_category(client):
    resp = client.get("/invoices", params={"failure_category": "upload.overlay_blocked"})
    numbers = {item["invoice_number"] for item in resp.json()["items"]}
    assert numbers == {"INV-1004"}


def test_list_invoices_failure_categories_facet_returns_counts(client):
    resp = client.get("/invoices/failure-categories")
    assert resp.status_code == 200
    categories = {row["category"]: row["count"] for row in resp.json()["categories"]}
    assert categories == {"search.not_found": 1, "upload.overlay_blocked": 1}


def test_list_invoices_search_and_status_combine(client):
    resp = client.get("/invoices", params={"search": "Jensen", "status": "PROCESSED"})
    numbers = {item["invoice_number"] for item in resp.json()["items"]}
    assert numbers == {"INV-1003"}


def test_list_invoices_sorts_by_grand_total_ascending(client):
    resp = client.get("/invoices", params={"sort_by": "grand_total", "sort_dir": "asc"})
    numbers = [item["invoice_number"] for item in resp.json()["items"]]
    assert numbers == ["INV-1003", "INV-1004", "INV-1001", "INV-1002"]


def test_list_invoices_sorts_by_vendor_name_descending(client):
    # "Omaha Glass" > "Jensen Tire & Auto" lexicographically — ties
    # within the same vendor break on Invoice.id descending (the
    # endpoint's own secondary sort key).
    resp = client.get("/invoices", params={"sort_by": "vendor_name", "sort_dir": "desc"})
    numbers = [item["invoice_number"] for item in resp.json()["items"]]
    assert numbers == ["INV-1002", "INV-1004", "INV-1003", "INV-1001"]


def test_list_invoices_unknown_sort_by_falls_back_to_invoice_date(client):
    resp = client.get("/invoices", params={"sort_by": "not_a_real_column"})
    assert resp.status_code == 200
    numbers = [item["invoice_number"] for item in resp.json()["items"]]
    assert numbers == ["INV-1004", "INV-1003", "INV-1002", "INV-1001"]
