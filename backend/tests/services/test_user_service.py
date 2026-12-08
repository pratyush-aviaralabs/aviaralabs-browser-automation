import pytest

from dealercenter_agent.config import DBConfig
from dealercenter_agent.db.engine import get_engine, get_session_factory
from dealercenter_agent.db.models import Base, ROLE_ADMIN, ROLE_SUPERADMIN, Tenant, User
from dealercenter_agent.services.user_service import (
    LastSuperadminError,
    PermissionDeniedError,
    create_user,
    delete_user,
    update_user,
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


def _make_tenant(db_session, name="Org") -> Tenant:
    tenant = Tenant(name=name)
    db_session.add(tenant)
    db_session.flush()
    return tenant


def _make_user(db_session, *, role: str, tenant_id: int | None, email: str = "user@test.com") -> User:
    user = User(
        email=email, hashed_password="x", is_active=True,
        is_superuser=False, is_verified=True, role=role, tenant_id=tenant_id,
    )
    db_session.add(user)
    db_session.flush()
    return user


def test_superadmin_can_create_admin_in_any_org(db_session):
    superadmin = _make_user(db_session, role=ROLE_SUPERADMIN, tenant_id=None, email="super@test.com")
    org = _make_tenant(db_session)
    created = create_user(
        db_session, actor=superadmin, email="new@test.com", initial_password="pw",
        role=ROLE_ADMIN, tenant_id=org.id,
    )
    assert created.role == ROLE_ADMIN
    assert created.tenant_id == org.id


def test_superadmin_can_create_superadmin(db_session):
    superadmin = _make_user(db_session, role=ROLE_SUPERADMIN, tenant_id=None, email="super@test.com")
    created = create_user(
        db_session, actor=superadmin, email="new-super@test.com", initial_password="pw",
        role=ROLE_SUPERADMIN, tenant_id=None,
    )
    assert created.role == ROLE_SUPERADMIN
    assert created.tenant_id is None


def test_admin_can_create_admin_in_own_org(db_session):
    org = _make_tenant(db_session)
    admin = _make_user(db_session, role=ROLE_ADMIN, tenant_id=org.id, email="admin@test.com")
    created = create_user(
        db_session, actor=admin, email="new@test.com", initial_password="pw",
        role=ROLE_ADMIN, tenant_id=org.id,
    )
    assert created.role == ROLE_ADMIN
    assert created.tenant_id == org.id


def test_admin_cannot_create_superadmin(db_session):
    org = _make_tenant(db_session)
    admin = _make_user(db_session, role=ROLE_ADMIN, tenant_id=org.id, email="admin@test.com")
    with pytest.raises(PermissionDeniedError):
        create_user(
            db_session, actor=admin, email="x@test.com", initial_password="pw",
            role=ROLE_SUPERADMIN, tenant_id=None,
        )


def test_admin_cannot_create_admin_in_another_org(db_session):
    org_a = _make_tenant(db_session, name="Org A")
    org_b = _make_tenant(db_session, name="Org B")
    admin_in_org_a = _make_user(db_session, role=ROLE_ADMIN, tenant_id=org_a.id, email="admin-a@test.com")
    with pytest.raises(PermissionDeniedError):
        create_user(
            db_session, actor=admin_in_org_a, email="x@test.com", initial_password="pw",
            role=ROLE_ADMIN, tenant_id=org_b.id,
        )


def test_admin_cannot_update_a_superadmin(db_session):
    org = _make_tenant(db_session)
    admin = _make_user(db_session, role=ROLE_ADMIN, tenant_id=org.id, email="admin@test.com")
    superadmin = _make_user(db_session, role=ROLE_SUPERADMIN, tenant_id=None, email="super@test.com")
    with pytest.raises(PermissionDeniedError):
        update_user(db_session, actor=admin, target_user_id=superadmin.id, is_active=False)


def test_admin_cannot_promote_another_admin_to_superadmin(db_session):
    org = _make_tenant(db_session)
    admin = _make_user(db_session, role=ROLE_ADMIN, tenant_id=org.id, email="admin@test.com")
    other_admin = _make_user(db_session, role=ROLE_ADMIN, tenant_id=org.id, email="other-admin@test.com")
    with pytest.raises(PermissionDeniedError):
        update_user(db_session, actor=admin, target_user_id=other_admin.id, role=ROLE_SUPERADMIN)


def test_admin_cannot_promote_self_to_superadmin(db_session):
    org = _make_tenant(db_session)
    admin = _make_user(db_session, role=ROLE_ADMIN, tenant_id=org.id, email="admin@test.com")
    with pytest.raises(PermissionDeniedError):
        update_user(db_session, actor=admin, target_user_id=admin.id, role=ROLE_SUPERADMIN)


def test_admin_cannot_move_a_user_to_another_org(db_session):
    org_a = _make_tenant(db_session, name="Org A")
    org_b = _make_tenant(db_session, name="Org B")
    admin = _make_user(db_session, role=ROLE_ADMIN, tenant_id=org_a.id, email="admin@test.com")
    other_admin = _make_user(db_session, role=ROLE_ADMIN, tenant_id=org_a.id, email="other-admin@test.com")
    with pytest.raises(PermissionDeniedError):
        update_user(db_session, actor=admin, target_user_id=other_admin.id, tenant_id=org_b.id)


def test_admin_cannot_delete_a_superadmin(db_session):
    org = _make_tenant(db_session)
    admin = _make_user(db_session, role=ROLE_ADMIN, tenant_id=org.id, email="admin@test.com")
    superadmin = _make_user(db_session, role=ROLE_SUPERADMIN, tenant_id=None, email="super@test.com")
    with pytest.raises(PermissionDeniedError):
        delete_user(db_session, actor=admin, target_user_id=superadmin.id)


def test_admin_cannot_act_on_user_in_another_org(db_session):
    org_a = _make_tenant(db_session, name="Org A")
    org_b = _make_tenant(db_session, name="Org B")
    admin_in_org_a = _make_user(db_session, role=ROLE_ADMIN, tenant_id=org_a.id, email="admin-a@test.com")
    admin_in_org_b = _make_user(db_session, role=ROLE_ADMIN, tenant_id=org_b.id, email="admin-b@test.com")
    with pytest.raises(PermissionDeniedError):
        update_user(db_session, actor=admin_in_org_a, target_user_id=admin_in_org_b.id, is_active=False)


def test_deleting_the_last_superadmin_is_rejected(db_session):
    the_only_superadmin = _make_user(db_session, role=ROLE_SUPERADMIN, tenant_id=None, email="super@test.com")
    with pytest.raises(LastSuperadminError):
        delete_user(db_session, actor=the_only_superadmin, target_user_id=the_only_superadmin.id)


def test_demoting_the_last_superadmin_to_admin_is_rejected(db_session):
    the_only_superadmin = _make_user(db_session, role=ROLE_SUPERADMIN, tenant_id=None, email="super@test.com")
    some_org = _make_tenant(db_session)
    with pytest.raises(LastSuperadminError):
        update_user(
            db_session, actor=the_only_superadmin, target_user_id=the_only_superadmin.id,
            role=ROLE_ADMIN, tenant_id=some_org.id,
        )


def test_deleting_a_superadmin_when_another_remains_succeeds(db_session):
    superadmin_a = _make_user(db_session, role=ROLE_SUPERADMIN, tenant_id=None, email="super-a@test.com")
    superadmin_b = _make_user(db_session, role=ROLE_SUPERADMIN, tenant_id=None, email="super-b@test.com")
    delete_user(db_session, actor=superadmin_a, target_user_id=superadmin_b.id)
    assert db_session.get(User, superadmin_b.id) is None
