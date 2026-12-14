import pytest

from dealercenter_agent.config import DBConfig
from dealercenter_agent.db.dealer_credentials import get_dealercenter_credentials
from dealercenter_agent.db.engine import get_engine, get_session_factory
from dealercenter_agent.db.models import Base, DealerCenterCredentials


@pytest.fixture
def db_session_factory():
    cfg = DBConfig(_env_file=None, database_url="sqlite:///:memory:")
    engine = get_engine(cfg)
    Base.metadata.create_all(engine)
    SessionFactory = get_session_factory(cfg)
    SessionFactory.configure(bind=engine)
    return SessionFactory


def test_returns_env_vars_when_no_row_exists(db_session_factory, monkeypatch):
    monkeypatch.setenv("DEALER_CENTER_USERNAME", "env-user")
    monkeypatch.setenv("DEALER_CENTER_PASSWORD", "env-pass")
    assert get_dealercenter_credentials(db_session_factory) == ("env-user", "env-pass")


def test_returns_db_row_when_present(db_session_factory):
    with db_session_factory() as session:
        session.add(DealerCenterCredentials(username="db-user", password="db-pass"))
        session.commit()
    assert get_dealercenter_credentials(db_session_factory) == ("db-user", "db-pass")


def test_db_row_takes_precedence_over_env_vars(db_session_factory, monkeypatch):
    monkeypatch.setenv("DEALER_CENTER_USERNAME", "env-user")
    monkeypatch.setenv("DEALER_CENTER_PASSWORD", "env-pass")
    with db_session_factory() as session:
        session.add(DealerCenterCredentials(username="db-user", password="db-pass"))
        session.commit()
    assert get_dealercenter_credentials(db_session_factory) == ("db-user", "db-pass")
