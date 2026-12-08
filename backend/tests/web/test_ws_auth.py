import pytest
from fastapi.testclient import TestClient
from fastapi.websockets import WebSocketDisconnect
from fastapi_users.jwt import generate_jwt
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from dealercenter_agent.auth import users as auth_users_module
from dealercenter_agent.auth.backend import get_jwt_strategy
from dealercenter_agent.auth.users import UserManager
from dealercenter_agent.db.models import Base, ROLE_SUPERADMIN, User
from dealercenter_agent.web import app as app_module


@pytest.fixture
def db_session(monkeypatch, tmp_path):
    # Shared file-backed sqlite for the sync side (app.py's _SESSION_FACTORY,
    # untouched by this task) plus the async side the JWT strategy's
    # user-lookup reads through — same reasoning as test_users_router.py.
    db_path = tmp_path / "test.db"
    sync_engine = create_engine(
        f"sqlite:///{db_path}", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(sync_engine)
    SessionFactory = sessionmaker(bind=sync_engine)
    monkeypatch.setattr(app_module, "_SESSION_FACTORY", SessionFactory)

    async_engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    AsyncSessionFactory = async_sessionmaker(bind=async_engine, expire_on_commit=False)
    monkeypatch.setattr(auth_users_module, "_ASYNC_SESSION_FACTORY", AsyncSessionFactory)

    session = SessionFactory()
    yield session
    session.close()


@pytest.fixture
def client(db_session):
    return TestClient(app_module.app)


@pytest.fixture
def valid_token_for_active_user(db_session):
    user = User(
        email="ws-user@test.com", hashed_password="x", is_active=True,
        is_superuser=False, is_verified=True, role=ROLE_SUPERADMIN, tenant_id=None,
    )
    db_session.add(user)
    db_session.commit()
    # JWTStrategy.write_token is `async def` only for interface
    # consistency with other strategies — its body is pure CPU work
    # (generate_jwt), no actual await inside. Calling generate_jwt
    # directly here avoids juggling an event loop in a sync fixture
    # that runs alongside the suite's other pytest-asyncio tests.
    strategy = get_jwt_strategy()
    return generate_jwt(
        {"sub": str(user.id), "aud": strategy.token_audience},
        strategy.encode_key,
        strategy.lifetime_seconds,
        algorithm=strategy.algorithm,
    )


def test_ws_connect_without_token_is_rejected(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/some-run-id"):
            pass


def test_ws_connect_with_invalid_token_is_rejected(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/some-run-id?token=garbage"):
            pass


def test_ws_connect_with_valid_token_is_accepted(client, db_session, valid_token_for_active_user):
    with client.websocket_connect(f"/ws/some-run-id?token={valid_token_for_active_user}"):
        pass  # no exception means the connection was accepted


def test_ws_connect_with_token_for_deactivated_user_is_rejected(client, db_session):
    user = User(
        email="deactivated-ws-user@test.com", hashed_password="x", is_active=False,
        is_superuser=False, is_verified=True, role=ROLE_SUPERADMIN, tenant_id=None,
    )
    db_session.add(user)
    db_session.commit()
    strategy = get_jwt_strategy()
    token = generate_jwt(
        {"sub": str(user.id), "aud": strategy.token_audience},
        strategy.encode_key,
        strategy.lifetime_seconds,
        algorithm=strategy.algorithm,
    )
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/ws/some-run-id?token={token}"):
            pass
