import pytest

from dealercenter_agent.config import DBConfig
from dealercenter_agent.db.engine import get_engine, get_session_factory
from dealercenter_agent.db.models import Base, ROLE_SUPERADMIN, Tenant, User
from dealercenter_agent.db.seed import seed_superadmin_and_tenant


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


def test_seed_creates_tailgate_tenant_when_none_exists(db_session):
    seed_superadmin_and_tenant(db_session)
    tenants = db_session.query(Tenant).all()
    assert len(tenants) == 1
    assert tenants[0].name == "Tailgate"


def test_seed_leaves_existing_tenant_untouched(db_session):
    existing = Tenant(name="Default Tenant")
    db_session.add(existing)
    db_session.commit()

    seed_superadmin_and_tenant(db_session)

    tenants = db_session.query(Tenant).all()
    assert len(tenants) == 1
    assert tenants[0].name == "Default Tenant"


def test_seed_creates_superadmin_with_no_tenant(db_session):
    seed_superadmin_and_tenant(db_session)
    user = db_session.query(User).filter_by(email="software@aviaralabs.com").one()
    assert user.role == ROLE_SUPERADMIN
    assert user.tenant_id is None
    assert user.is_active is True


def test_seed_is_idempotent(db_session):
    seed_superadmin_and_tenant(db_session)
    seed_superadmin_and_tenant(db_session)
    assert db_session.query(User).filter_by(email="software@aviaralabs.com").count() == 1
    assert db_session.query(Tenant).count() == 1
