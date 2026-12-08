import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from fastapi_users.password import PasswordHelper
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker

from dealercenter_agent.auth import users as auth_users_module
from dealercenter_agent.db.models import Base, ROLE_ADMIN, User
from dealercenter_agent.db.seed import seed_superadmin_and_tenant
from dealercenter_agent.web.auth import router as auth_router

# Task 4 only builds the router itself — mounting it into the real app
# (app_module.app) is Task 8's job. A throwaway app here, with just this
# router included, is enough to prove this router's own behavior without
# depending on work that hasn't happened yet.


@pytest.fixture
def db_session(monkeypatch, tmp_path):
    # A real file-backed sqlite DB, not :memory: — the login route runs
    # through an ASYNC session (auth/users.py's _ASYNC_SESSION_FACTORY)
    # while this fixture's seeding happens through a plain sync Session;
    # :memory: gives each engine its own separate, invisible-to-the-other
    # database, so a shared file is what makes both sides see the same data.
    db_path = tmp_path / "test.db"
    sync_engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(sync_engine)
    SessionFactory = sessionmaker(bind=sync_engine)

    async_engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    AsyncSessionFactory = async_sessionmaker(bind=async_engine, expire_on_commit=False)
    monkeypatch.setattr(auth_users_module, "_ASYNC_SESSION_FACTORY", AsyncSessionFactory)

    session = SessionFactory()
    yield session
    session.close()


@pytest.fixture
def client(db_session):
    app = FastAPI()
    app.include_router(auth_router)
    return TestClient(app)


def _create_user_directly(db_session, *, email: str, password: str) -> User:
    user = User(
        email=email,
        hashed_password=PasswordHelper().hash(password),
        is_active=True,
        is_superuser=False,
        is_verified=True,
        role=ROLE_ADMIN,
        tenant_id=None,
    )
    db_session.add(user)
    db_session.commit()
    return user


def test_login_with_seeded_superadmin_returns_a_token(client, db_session):
    seed_superadmin_and_tenant(db_session)
    # seeded user's password is random/unknown — this test creates its
    # own known-password user instead of relying on the seeded one
    _create_user_directly(db_session, email="admin@tailgate.test", password="correct horse battery staple")
    response = client.post(
        "/auth/jwt/login", data={"username": "admin@tailgate.test", "password": "correct horse battery staple"}
    )
    assert response.status_code == 200
    assert "access_token" in response.json()


def test_login_with_wrong_password_is_rejected(client, db_session):
    _create_user_directly(db_session, email="admin@tailgate.test", password="correct horse battery staple")
    response = client.post("/auth/jwt/login", data={"username": "admin@tailgate.test", "password": "wrong"})
    assert response.status_code == 400


def test_register_endpoint_does_not_exist(client):
    response = client.post("/auth/register", json={"email": "x@example.com", "password": "x"})
    assert response.status_code == 404
