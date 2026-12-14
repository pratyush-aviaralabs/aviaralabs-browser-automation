import pytest
import pytest_asyncio
from fastapi import HTTPException
from fastapi_users.jwt import generate_jwt
from fastapi_users_db_sqlalchemy import SQLAlchemyUserDatabase

from dealercenter_agent.auth.backend import (
    get_jwt_strategy,
    require_admin_or_above,
    require_superadmin,
    require_superadmin_via_query_token,
)
from dealercenter_agent.auth.users import InvalidOAuthLoginError, UserManager
from dealercenter_agent.config import DBConfig
from dealercenter_agent.db.engine import get_async_engine, get_async_session_factory
from dealercenter_agent.db.models import Base, OAuthAccount, ROLE_ADMIN, ROLE_SUPERADMIN, Tenant, User


@pytest_asyncio.fixture
async def db_session():
    cfg = DBConfig(_env_file=None, database_url="sqlite:///:memory:")
    engine = get_async_engine(cfg)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    SessionFactory = get_async_session_factory(cfg)
    SessionFactory.configure(bind=engine)
    async with SessionFactory() as session:
        yield session


def _make_user(role: str) -> User:
    return User(
        email="x@example.com", hashed_password="x",
        is_active=True, is_superuser=False, is_verified=True,
        role=role, tenant_id=None,
    )


def test_require_admin_or_above_accepts_admin():
    user = _make_user(role=ROLE_ADMIN)
    assert require_admin_or_above(user) is user


def test_require_admin_or_above_accepts_superadmin():
    user = _make_user(role=ROLE_SUPERADMIN)
    assert require_admin_or_above(user) is user


def test_require_admin_or_above_rejects_unknown_role():
    user = _make_user(role="something_else")
    with pytest.raises(HTTPException) as exc:
        require_admin_or_above(user)
    assert exc.value.status_code == 403


def test_require_superadmin_rejects_admin():
    user = _make_user(role=ROLE_ADMIN)
    with pytest.raises(HTTPException) as exc:
        require_superadmin(user)
    assert exc.value.status_code == 403


def test_require_superadmin_accepts_superadmin():
    user = _make_user(role=ROLE_SUPERADMIN)
    assert require_superadmin(user) is user


def _token_for(user: User) -> str:
    strategy = get_jwt_strategy()
    return generate_jwt(
        {"sub": str(user.id), "aud": strategy.token_audience},
        strategy.encode_key,
        strategy.lifetime_seconds,
        algorithm=strategy.algorithm,
    )


@pytest.mark.asyncio
async def test_require_superadmin_via_query_token_accepts_a_valid_superadmin_token(db_session):
    user = User(
        email="super@example.com", hashed_password="x", is_active=True,
        is_superuser=False, is_verified=True, role=ROLE_SUPERADMIN, tenant_id=None,
    )
    db_session.add(user)
    await db_session.flush()
    user_id = user.id
    await db_session.commit()

    user_db = SQLAlchemyUserDatabase(db_session, User, oauth_account_table=OAuthAccount)
    manager = UserManager(user_db)
    resolved = await require_superadmin_via_query_token(_token_for(user), manager)
    assert resolved.id == user_id


@pytest.mark.asyncio
async def test_require_superadmin_via_query_token_rejects_an_admin_token(db_session):
    tenant = Tenant(name="Org")
    db_session.add(tenant)
    await db_session.flush()
    user = User(
        email="admin@example.com", hashed_password="x", is_active=True,
        is_superuser=False, is_verified=True, role=ROLE_ADMIN, tenant_id=tenant.id,
    )
    db_session.add(user)
    await db_session.flush()
    await db_session.commit()

    user_db = SQLAlchemyUserDatabase(db_session, User, oauth_account_table=OAuthAccount)
    manager = UserManager(user_db)
    with pytest.raises(HTTPException) as exc:
        await require_superadmin_via_query_token(_token_for(user), manager)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_require_superadmin_via_query_token_rejects_garbage(db_session):
    user_db = SQLAlchemyUserDatabase(db_session, User, oauth_account_table=OAuthAccount)
    manager = UserManager(user_db)
    with pytest.raises(HTTPException) as exc:
        await require_superadmin_via_query_token("not-a-real-token", manager)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_oauth_callback_rejects_unknown_email(db_session):
    user_db = SQLAlchemyUserDatabase(db_session, User, oauth_account_table=OAuthAccount)
    manager = UserManager(user_db)
    with pytest.raises(InvalidOAuthLoginError):
        await manager.oauth_callback(
            oauth_name="google", access_token="t", account_id="123",
            account_email="nobody@example.com", expires_at=None, refresh_token=None,
        )


@pytest.mark.asyncio
async def test_oauth_callback_links_existing_user_by_email(db_session):
    tenant = Tenant(name="Tailgate")
    db_session.add(tenant)
    await db_session.flush()
    existing = User(
        email="admin@tailgate.test", hashed_password="x", is_active=True,
        is_superuser=False, is_verified=True, role=ROLE_ADMIN, tenant_id=tenant.id,
    )
    db_session.add(existing)
    await db_session.flush()
    existing_id = existing.id  # captured before commit expires `existing`
    await db_session.commit()

    user_db = SQLAlchemyUserDatabase(db_session, User, oauth_account_table=OAuthAccount)
    manager = UserManager(user_db)
    linked = await manager.oauth_callback(
        oauth_name="google", access_token="t", account_id="123",
        account_email="admin@tailgate.test", expires_at=None, refresh_token=None,
    )
    assert linked.id == existing_id
