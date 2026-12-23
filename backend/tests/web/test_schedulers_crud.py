import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from dealercenter_agent.auth.backend import current_active_user
from dealercenter_agent.db.models import Base, ROLE_ADMIN, ROLE_SUPERADMIN, Tenant, User
from dealercenter_agent.web import app as app_module
from dealercenter_agent.web import schedulers as schedulers_module


@pytest.fixture
def client(monkeypatch):
    engine = create_engine("sqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    monkeypatch.setattr(schedulers_module, "_SESSION_FACTORY", session_factory)

    active_user = User(
        email="test-active-user@test.com", hashed_password="x", is_active=True,
        is_superuser=False, is_verified=True, role=ROLE_SUPERADMIN, tenant_id=None,
    )
    app_module.app.dependency_overrides[current_active_user] = lambda: active_user

    yield TestClient(app_module.app)
    app_module.app.dependency_overrides.clear()


@pytest.fixture
def two_tenant_clients(monkeypatch):
    engine = create_engine("sqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    monkeypatch.setattr(schedulers_module, "_SESSION_FACTORY", session_factory)

    with session_factory() as session:
        tenant_a = Tenant(name="A")
        tenant_b = Tenant(name="B")
        session.add_all([tenant_a, tenant_b])
        session.commit()
        tenant_a_id, tenant_b_id = tenant_a.id, tenant_b.id

    admin_a = User(
        email="a@test.com", hashed_password="x", is_active=True, is_superuser=False,
        is_verified=True, role=ROLE_ADMIN, tenant_id=tenant_a_id,
    )
    admin_b = User(
        email="b@test.com", hashed_password="x", is_active=True, is_superuser=False,
        is_verified=True, role=ROLE_ADMIN, tenant_id=tenant_b_id,
    )

    def _as(user):
        app_module.app.dependency_overrides[current_active_user] = lambda: user
        return TestClient(app_module.app)

    yield _as, admin_a, admin_b
    app_module.app.dependency_overrides.clear()


DAILY_PAYLOAD = {
    "name": "Hourly sweep",
    "frequency_unit": "DAY",
    "occurrences": [{"time_of_day": "09:00"}, {"time_of_day": "17:00"}],
}


def test_create_scheduler_computes_next_run_at(client):
    resp = client.post("/schedulers", json=DAILY_PAYLOAD)
    assert resp.status_code == 200
    body = resp.json()
    assert body["name"] == "Hourly sweep"
    assert body["is_active"] is True
    assert body["target_status"] == "READY_FOR_PROCESSING"
    assert body["next_run_at"] is not None
    assert len(body["occurrences"]) == 2


def test_create_scheduler_rejects_unknown_frequency_unit(client):
    resp = client.post("/schedulers", json={**DAILY_PAYLOAD, "frequency_unit": "YEAR"})
    assert resp.status_code == 422


def test_create_scheduler_rejects_disallowed_target_status(client):
    resp = client.post("/schedulers", json={**DAILY_PAYLOAD, "target_status": "QUEUED"})
    assert resp.status_code == 422


@pytest.mark.parametrize("target_status", ["FAILED", "PROCESSED_BUT_NEED_TO_VALIDATE"])
def test_create_scheduler_accepts_other_target_statuses(client, target_status):
    resp = client.post("/schedulers", json={**DAILY_PAYLOAD, "target_status": target_status})
    assert resp.status_code == 200
    assert resp.json()["target_status"] == target_status


def test_create_failed_scheduler_with_failure_cutoff_hours(client):
    resp = client.post(
        "/schedulers", json={**DAILY_PAYLOAD, "target_status": "FAILED", "failure_cutoff_hours": 30}
    )
    assert resp.status_code == 200
    assert resp.json()["failure_cutoff_hours"] == 30


def test_create_non_failed_scheduler_ignores_failure_cutoff_hours_silently(client):
    """failure_cutoff_hours only means anything for target_status ==
    FAILED — rather than erroring on a stray value for another target
    status, it's just not persisted, so a plain target_status switch in
    the UI can't be blocked by a leftover cutoff value."""
    resp = client.post(
        "/schedulers",
        json={**DAILY_PAYLOAD, "target_status": "READY_FOR_PROCESSING", "failure_cutoff_hours": 30},
    )
    assert resp.status_code == 200
    assert resp.json()["failure_cutoff_hours"] is None


def test_create_scheduler_rejects_non_positive_failure_cutoff_hours(client):
    resp = client.post(
        "/schedulers", json={**DAILY_PAYLOAD, "target_status": "FAILED", "failure_cutoff_hours": 0}
    )
    assert resp.status_code == 422


def test_update_scheduler_can_set_failure_cutoff_hours(client):
    created = client.post("/schedulers", json={**DAILY_PAYLOAD, "target_status": "FAILED"}).json()
    assert created["failure_cutoff_hours"] is None

    resp = client.patch(f"/schedulers/{created['id']}", json={"failure_cutoff_hours": 48})
    assert resp.status_code == 200
    assert resp.json()["failure_cutoff_hours"] == 48


def test_update_scheduler_clears_failure_cutoff_hours_when_target_status_changes_away_from_failed(client):
    created = client.post(
        "/schedulers", json={**DAILY_PAYLOAD, "target_status": "FAILED", "failure_cutoff_hours": 30}
    ).json()
    assert created["failure_cutoff_hours"] == 30

    resp = client.patch(f"/schedulers/{created['id']}", json={"target_status": "READY_FOR_PROCESSING"})
    assert resp.status_code == 200
    assert resp.json()["failure_cutoff_hours"] is None


def test_create_scheduler_rejects_empty_occurrences(client):
    resp = client.post("/schedulers", json={**DAILY_PAYLOAD, "occurrences": []})
    assert resp.status_code == 422


def test_create_weekly_scheduler_requires_day_of_week(client):
    resp = client.post(
        "/schedulers",
        json={"name": "Weekly", "frequency_unit": "WEEK", "occurrences": [{"time_of_day": "08:00"}]},
    )
    assert resp.status_code == 422


def test_create_monthly_scheduler_requires_day_of_month(client):
    resp = client.post(
        "/schedulers",
        json={"name": "Monthly", "frequency_unit": "MONTH", "occurrences": [{"time_of_day": "08:00"}]},
    )
    assert resp.status_code == 422


def test_list_schedulers_returns_created_ones(client):
    client.post("/schedulers", json=DAILY_PAYLOAD)
    resp = client.get("/schedulers")
    assert resp.status_code == 200
    assert len(resp.json()["items"]) == 1


def test_update_scheduler_can_toggle_active(client):
    created = client.post("/schedulers", json=DAILY_PAYLOAD).json()
    resp = client.patch(f"/schedulers/{created['id']}", json={"is_active": False})
    assert resp.status_code == 200
    body = resp.json()
    assert body["is_active"] is False
    assert body["next_run_at"] is None  # paused schedulers don't have a pending next run


def test_update_scheduler_can_replace_occurrences(client):
    created = client.post("/schedulers", json=DAILY_PAYLOAD).json()
    resp = client.patch(
        f"/schedulers/{created['id']}",
        json={"occurrences": [{"time_of_day": "12:00"}]},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["occurrences"]) == 1
    assert body["occurrences"][0]["time_of_day"] == "12:00"


def test_update_unknown_scheduler_404s(client):
    resp = client.patch("/schedulers/999999", json={"is_active": False})
    assert resp.status_code == 404


def test_delete_scheduler_removes_it_and_its_occurrences(client):
    created = client.post("/schedulers", json=DAILY_PAYLOAD).json()
    resp = client.delete(f"/schedulers/{created['id']}")
    assert resp.status_code == 200
    assert client.get("/schedulers").json()["items"] == []


def test_delete_unknown_scheduler_404s(client):
    resp = client.delete("/schedulers/999999")
    assert resp.status_code == 404


def test_scheduler_runs_endpoint_starts_empty(client):
    created = client.post("/schedulers", json=DAILY_PAYLOAD).json()
    resp = client.get(f"/schedulers/{created['id']}/runs")
    assert resp.status_code == 200
    assert resp.json()["items"] == []


def test_scheduler_runs_endpoint_404s_for_unknown_scheduler(client):
    resp = client.get("/schedulers/999999/runs")
    assert resp.status_code == 404


def test_create_scheduler_rejects_unknown_timezone(client):
    resp = client.post("/schedulers", json={**DAILY_PAYLOAD, "timezone": "Not/AZone"})
    assert resp.status_code == 422


def test_create_scheduler_accepts_valid_us_timezone(client):
    resp = client.post("/schedulers", json={**DAILY_PAYLOAD, "timezone": "America/Chicago"})
    assert resp.status_code == 200
    assert resp.json()["timezone"] == "America/Chicago"


def test_update_scheduler_rejects_unknown_timezone(client):
    created = client.post("/schedulers", json=DAILY_PAYLOAD).json()
    resp = client.patch(f"/schedulers/{created['id']}", json={"timezone": "Not/AZone"})
    assert resp.status_code == 422


def test_an_admins_scheduler_is_created_under_their_own_tenant_not_the_default(two_tenant_clients):
    client_fn, admin_a, admin_b = two_tenant_clients
    created = client_fn(admin_a).post("/schedulers", json=DAILY_PAYLOAD).json()

    # admin_b must not see admin_a's scheduler in their own list
    assert client_fn(admin_b).get("/schedulers").json()["items"] == []
    assert client_fn(admin_a).get("/schedulers").json()["items"][0]["id"] == created["id"]


def test_admin_cannot_update_another_tenants_scheduler(two_tenant_clients):
    client_fn, admin_a, admin_b = two_tenant_clients
    created = client_fn(admin_a).post("/schedulers", json=DAILY_PAYLOAD).json()

    resp = client_fn(admin_b).patch(f"/schedulers/{created['id']}", json={"is_active": False})
    assert resp.status_code == 404


def test_admin_cannot_delete_another_tenants_scheduler(two_tenant_clients):
    client_fn, admin_a, admin_b = two_tenant_clients
    created = client_fn(admin_a).post("/schedulers", json=DAILY_PAYLOAD).json()

    resp = client_fn(admin_b).delete(f"/schedulers/{created['id']}")
    assert resp.status_code == 404
    assert client_fn(admin_a).get("/schedulers").json()["items"][0]["id"] == created["id"]


def test_admin_cannot_view_another_tenants_scheduler_runs(two_tenant_clients):
    client_fn, admin_a, admin_b = two_tenant_clients
    created = client_fn(admin_a).post("/schedulers", json=DAILY_PAYLOAD).json()

    resp = client_fn(admin_b).get(f"/schedulers/{created['id']}/runs")
    assert resp.status_code == 404


def test_timezones_endpoint_lists_utc_first_then_us_zones(client):
    resp = client.get("/timezones")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert items[0] == {"value": "UTC", "label": "UTC"}
    values = {tz["value"] for tz in items}
    assert "America/New_York" in values
    assert "America/Los_Angeles" in values
