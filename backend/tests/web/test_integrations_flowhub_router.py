import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from dealercenter_agent.auth.backend import current_active_user
from dealercenter_agent.db.models import Base, ROLE_ADMIN, ROLE_SUPERADMIN, Integration, IntegrationCredential, IntegrationRun, IntegrationRunStep, IntegrationWorkflow, Tenant, User
from dealercenter_agent.utils.crypto import encrypt_secret
from dealercenter_agent.web import integrations_flowhub as integrations_flowhub_module
from dealercenter_agent.web import run_state as run_state_module
from dealercenter_agent.web.integrations_flowhub import router as integrations_flowhub_router


@pytest.fixture
def db_session(monkeypatch, tmp_path):
    db_path = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine)
    monkeypatch.setattr(integrations_flowhub_module, "_SESSION_FACTORY", SessionFactory)

    session = SessionFactory()
    yield session
    session.close()


@pytest.fixture
def app():
    app = FastAPI()
    app.include_router(integrations_flowhub_router)
    # Flowhub Live Run (added later in this file) shares the
    # module-global run_state._ACTIVE_RUN_ID/RUNS with every other
    # test here — reset around each test so one test's claimed run
    # doesn't leak into the next and spuriously 409.
    run_state_module._ACTIVE_RUN_ID = None
    run_state_module.RUNS.clear()
    yield app
    app.dependency_overrides.clear()
    run_state_module._ACTIVE_RUN_ID = None
    run_state_module.RUNS.clear()


@pytest.fixture
def client(app, db_session):
    return TestClient(app)


def _make_tenant(db_session, name="Org") -> Tenant:
    tenant = Tenant(name=name)
    db_session.add(tenant)
    db_session.flush()
    db_session.commit()
    return tenant


def _make_admin(db_session, tenant_id: int, email="admin@test.com") -> User:
    user = User(email=email, hashed_password="x", is_active=True, is_superuser=False, is_verified=True, role=ROLE_ADMIN, tenant_id=tenant_id)
    db_session.add(user)
    db_session.flush()
    db_session.commit()
    return user


def _make_superadmin(db_session, *, last_used_tenant_id: int | None = None, email="super@test.com") -> User:
    user = User(
        email=email, hashed_password="x", is_active=True, is_superuser=False, is_verified=True,
        role=ROLE_SUPERADMIN, tenant_id=None, last_used_tenant_id=last_used_tenant_id,
    )
    db_session.add(user)
    db_session.flush()
    db_session.commit()
    return user


def _acting_as(app, user: User) -> None:
    user_id = user.id

    def _load_current_user() -> User:
        with integrations_flowhub_module._SESSION_FACTORY() as session:
            return session.get(User, user_id)

    app.dependency_overrides[current_active_user] = _load_current_user


def test_status_defaults_to_not_configured_for_fresh_tenant(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant.id)
    _acting_as(app, admin)

    resp = client.get("/integrations/flowhub/status")
    assert resp.status_code == 200
    assert resp.json() == {"configured": False, "webhook_configured": False, "username": None}


def test_posting_credentials_twice_updates_not_duplicates(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant.id)
    _acting_as(app, admin)

    client.post("/integrations/flowhub/credentials", json={"username": "a@acme.com", "password": "p1"})
    client.post("/integrations/flowhub/credentials", json={"username": "a@acme.com", "password": "p2"})

    rows = db_session.query(Integration).filter_by(integration_type="flowhub").all()
    assert len(rows) == 1

    status = client.get("/integrations/flowhub/status").json()
    assert status["configured"] is True
    assert status["username"] == "a@acme.com"


def test_admin_cannot_see_another_tenants_flowhub_status(app, client, db_session):
    tenant_a = _make_tenant(db_session, "A")
    tenant_b = _make_tenant(db_session, "B")
    admin_a = _make_admin(db_session, tenant_a.id, email="a@test.com")
    admin_b = _make_admin(db_session, tenant_b.id, email="b@test.com")

    _acting_as(app, admin_b)
    client.post("/integrations/flowhub/credentials", json={"username": "b@acme.com", "password": "p"})

    _acting_as(app, admin_a)
    resp = client.get("/integrations/flowhub/status")
    assert resp.json()["configured"] is False


def test_run_endpoint_requires_configured_credentials(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant.id)
    _acting_as(app, admin)

    resp = client.post("/integrations/flowhub/run", json={})
    assert resp.status_code == 400


def test_superadmin_with_no_acting_org_gets_a_clear_400_not_a_crash(app, client, db_session):
    _make_superadmin(db_session, last_used_tenant_id=None)
    superadmin = db_session.query(User).filter_by(role=ROLE_SUPERADMIN).first()
    _acting_as(app, superadmin)

    resp = client.get("/integrations/flowhub/status")
    assert resp.status_code == 400
    assert "organization" in resp.json()["detail"].lower()


def test_superadmin_acting_as_an_org_uses_that_orgs_flowhub_integration(app, client, db_session):
    tenant = _make_tenant(db_session)
    superadmin = _make_superadmin(db_session, last_used_tenant_id=tenant.id)
    _acting_as(app, superadmin)

    resp = client.post("/integrations/flowhub/credentials", json={"username": "a@acme.com", "password": "p"})
    assert resp.status_code == 200

    rows = db_session.query(Integration).filter_by(tenant_id=tenant.id, integration_type="flowhub").all()
    assert len(rows) == 1


def test_webhook_config_round_trips(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant.id)
    _acting_as(app, admin)

    resp = client.post("/integrations/flowhub/webhook", json={"url": "https://acme.example/hook", "signing_secret": "s3cret"})
    assert resp.status_code == 200

    status = client.get("/integrations/flowhub/status").json()
    assert status["webhook_configured"] is True


def test_live_run_404s_when_no_matching_workflow_configured(app, client, db_session):
    admin = _make_admin(db_session, tenant_id=_make_tenant(db_session).id)
    _acting_as(app, admin)
    response = client.post("/integrations/flowhub/live-run", json={"date": "2026-12-21", "store_name": "X", "report_type": "REC"})
    assert response.status_code == 404


def test_live_run_starts_a_thread_and_returns_a_run_id(app, client, db_session, monkeypatch):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant.id)
    integration = Integration(tenant_id=tenant.id, integration_type="flowhub", display_name="Flowhub", status="connected")
    db_session.add(integration)
    db_session.flush()
    workflow = IntegrationWorkflow(
        integration_id=integration.id, workflow_key="accounting_rec", display_name="d",
        report_type="REC", store_name="X", webhook_url="https://hook.example.com/x", is_active=True,
    )
    cred = IntegrationCredential(integration_id=integration.id, username="u@acme.com", encrypted_password=encrypt_secret("p"))
    db_session.add_all([workflow, cred])
    db_session.commit()

    _acting_as(app, admin)
    started = []
    monkeypatch.setattr("dealercenter_agent.web.integrations_flowhub.threading.Thread", lambda target, kwargs, daemon: started.append(kwargs) or _NoopThread())

    response = client.post("/integrations/flowhub/live-run", json={"date": "2026-12-21", "store_name": "X", "report_type": "REC"})

    assert response.status_code == 200
    assert "run_id" in response.json()
    assert started[0]["report_type"] == "REC"


def test_live_run_requires_configured_credentials(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant.id)
    integration = Integration(tenant_id=tenant.id, integration_type="flowhub", display_name="Flowhub", status="connected")
    db_session.add(integration)
    db_session.flush()
    workflow = IntegrationWorkflow(
        integration_id=integration.id, workflow_key="accounting_rec", display_name="d",
        report_type="REC", store_name="X", webhook_url="https://hook.example.com/x", is_active=True,
    )
    db_session.add(workflow)
    db_session.commit()

    _acting_as(app, admin)
    response = client.post("/integrations/flowhub/live-run", json={"date": "2026-12-21", "store_name": "X", "report_type": "REC"})
    assert response.status_code == 400


class _NoopThread:
    def start(self):
        pass


def test_workflow_upsert_creates_then_updates(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant_id=tenant.id)
    _acting_as(app, admin)

    create = client.put(
        "/integrations/flowhub/workflows/accounting_rec",
        json={"store_name": "Strawberry Fields - DTC", "webhook_url": "https://hook.example.com/a"},
    )
    assert create.status_code == 200

    listed = client.get("/integrations/flowhub/workflows").json()
    assert listed[0]["workflow_key"] == "accounting_rec"
    assert listed[0]["report_type"] == "REC"

    update = client.put(
        "/integrations/flowhub/workflows/accounting_rec",
        json={"store_name": "Strawberry Fields - DTC", "webhook_url": "https://hook.example.com/b", "signing_secret": "s3cret"},
    )
    assert update.status_code == 200
    listed2 = client.get("/integrations/flowhub/workflows").json()
    assert listed2[0]["webhook_url"] == "https://hook.example.com/b"


def test_workflow_upsert_rejects_unknown_workflow_key(app, client, db_session):
    admin = _make_admin(db_session, tenant_id=_make_tenant(db_session).id)
    _acting_as(app, admin)
    response = client.put("/integrations/flowhub/workflows/not_a_real_key", json={"store_name": "X", "webhook_url": "https://hook.example.com/a"})
    assert response.status_code == 422


def test_schedule_upsert_sets_next_run_at(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant_id=tenant.id)
    _acting_as(app, admin)
    client.put("/integrations/flowhub/workflows/accounting_med", json={"store_name": "X", "webhook_url": "https://hook.example.com/a"})

    response = client.put(
        "/integrations/flowhub/workflows/accounting_med/schedule",
        json={"frequency_unit": "DAY", "time_of_day": "06:00", "timezone": "America/Denver"},
    )
    assert response.status_code == 200
    assert response.json()["next_run_at"] is not None


def test_list_workflows_includes_schedule_so_the_integrations_page_can_show_it(app, client, db_session):
    # Confirmed live (2026-12-24): a schedule set directly in the DB (or
    # via the schedule PUT) never showed up on the Integrations page —
    # the Rec/Med Time of Day and Timezone fields rendered blank even
    # though the schedule was real and the scheduler tick was honoring
    # it, because this list endpoint never returned schedule fields at
    # all for the frontend to populate the form with.
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant_id=tenant.id)
    _acting_as(app, admin)
    client.put("/integrations/flowhub/workflows/accounting_rec", json={"store_name": "X", "webhook_url": "https://hook.example.com/a"})

    before = client.get("/integrations/flowhub/workflows").json()
    rec_before = next(w for w in before if w["workflow_key"] == "accounting_rec")
    assert rec_before["schedule"] is None

    client.put(
        "/integrations/flowhub/workflows/accounting_rec/schedule",
        json={"frequency_unit": "DAY", "time_of_day": "09:45", "timezone": "Asia/Kolkata"},
    )

    after = client.get("/integrations/flowhub/workflows").json()
    rec_after = next(w for w in after if w["workflow_key"] == "accounting_rec")
    assert rec_after["schedule"]["time_of_day"] == "09:45"
    assert rec_after["schedule"]["timezone"] == "Asia/Kolkata"
    assert rec_after["schedule"]["next_run_at"] is not None


def test_list_runs_includes_workflow_identity_or_none_for_connectivity_checks(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant_id=tenant.id)
    _acting_as(app, admin)
    client.put("/integrations/flowhub/workflows/accounting_rec", json={"store_name": "X", "webhook_url": "https://hook.example.com/a"})
    integration = db_session.scalars(select(Integration).where(Integration.tenant_id == tenant.id, Integration.integration_type == "flowhub")).first()
    workflow = db_session.scalars(select(IntegrationWorkflow).where(IntegrationWorkflow.integration_id == integration.id)).first()
    db_session.add(IntegrationRun(integration_id=integration.id, status="success", integration_workflow_id=workflow.id))
    db_session.add(IntegrationRun(integration_id=integration.id, status="success", integration_workflow_id=None))
    db_session.commit()

    items = client.get("/integrations/flowhub/runs").json()
    workflow_run = next(i for i in items if i["workflow_key"] == "accounting_rec")
    assert workflow_run["display_name"] == "Accounting (Rec)"
    connectivity_run = next(i for i in items if i["workflow_key"] is None)
    assert connectivity_run["display_name"] is None


def test_run_detail_returns_ordered_steps(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant_id=tenant.id)
    _acting_as(app, admin)
    integration = Integration(tenant_id=tenant.id, integration_type="flowhub", display_name="Flowhub", status="connected")
    db_session.add(integration)
    db_session.flush()
    run = IntegrationRun(integration_id=integration.id, status="success")
    db_session.add(run)
    db_session.flush()
    db_session.add(IntegrationRunStep(integration_run_id=run.id, step_order=1, tool_name="FlowhubLoginTool", status="success", output_json={}, duration_ms=100))
    db_session.add(IntegrationRunStep(integration_run_id=run.id, step_order=2, tool_name="FlowhubAccountingReportTool", status="success", output_json={"CASH": 1.0}, duration_ms=200))
    db_session.commit()

    detail = client.get(f"/integrations/flowhub/runs/{run.id}").json()
    assert [s["tool_name"] for s in detail["steps"]] == ["FlowhubLoginTool", "FlowhubAccountingReportTool"]
    assert detail["steps"][1]["output_json"] == {"CASH": 1.0}


def test_run_detail_handles_a_run_with_no_persisted_steps(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant_id=tenant.id)
    _acting_as(app, admin)
    integration = Integration(tenant_id=tenant.id, integration_type="flowhub", display_name="Flowhub", status="connected")
    db_session.add(integration)
    db_session.flush()
    run = IntegrationRun(integration_id=integration.id, status="success")
    db_session.add(run)
    db_session.commit()

    detail = client.get(f"/integrations/flowhub/runs/{run.id}").json()
    assert detail["steps"] == []


def test_run_detail_404s_for_a_run_belonging_to_another_tenant(app, client, db_session):
    other_tenant = _make_tenant(db_session, name="Other")
    other_integration = Integration(tenant_id=other_tenant.id, integration_type="flowhub", display_name="Flowhub", status="connected")
    db_session.add(other_integration)
    db_session.flush()
    other_run = IntegrationRun(integration_id=other_integration.id, status="success")
    db_session.add(other_run)
    db_session.commit()

    admin = _make_admin(db_session, tenant_id=_make_tenant(db_session).id)
    _acting_as(app, admin)
    response = client.get(f"/integrations/flowhub/runs/{other_run.id}")
    assert response.status_code == 404


def test_schedule_pause_toggles_only_the_schedule_not_the_workflow(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant_id=tenant.id)
    _acting_as(app, admin)
    client.put("/integrations/flowhub/workflows/accounting_med", json={"store_name": "X", "webhook_url": "https://hook.example.com/a"})
    client.put("/integrations/flowhub/workflows/accounting_med/schedule", json={"frequency_unit": "DAY", "time_of_day": "06:00", "timezone": "UTC"})

    response = client.patch("/integrations/flowhub/workflows/accounting_med/schedule", json={"is_active": False})
    assert response.status_code == 200
    assert response.json()["is_active"] is False

    listed = client.get("/integrations/flowhub/workflows").json()
    med = next(w for w in listed if w["workflow_key"] == "accounting_med")
    assert med["schedule"]["is_active"] is False
    assert med["is_active"] is True


def test_schedule_pause_404s_when_no_schedule_exists_yet(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant_id=tenant.id)
    _acting_as(app, admin)
    client.put("/integrations/flowhub/workflows/accounting_med", json={"store_name": "X", "webhook_url": "https://hook.example.com/a"})
    response = client.patch("/integrations/flowhub/workflows/accounting_med/schedule", json={"is_active": False})
    assert response.status_code == 404
