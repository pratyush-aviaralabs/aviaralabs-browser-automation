from sqlalchemy import Engine, create_engine
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session, sessionmaker

from ..config import DBConfig

# A bare "postgresql://"/"mysql://" scheme (what Supabase and most hosted
# DBs hand you) resolves to psycopg2/MySQLdb by default — neither is in
# requirements.txt (we use psycopg3 + PyMySQL instead). Pin the driver
# explicitly here, once, so the app and Alembic can't disagree on it.
_DRIVER_OVERRIDES = {
    "postgresql://": "postgresql+psycopg://",
    "mysql://": "mysql+pymysql://",
}


def normalize_database_url(url: str) -> str:
    for bare_scheme, explicit_scheme in _DRIVER_OVERRIDES.items():
        if url.startswith(bare_scheme):
            return explicit_scheme + url[len(bare_scheme):]
    return url


def _async_database_url(url: str) -> str:
    # psycopg3 (already our only Postgres driver) supports async under
    # the SAME "postgresql+psycopg://" scheme — create_async_engine picks
    # the async half of the dialect automatically, no URL change needed.
    # SQLite's sync driver can't run async at all, so its async callers
    # (fastapi-users' SQLAlchemyUserDatabase needs an AsyncSession — see
    # auth/users.py's get_user_db docstring for why) need aiosqlite
    # instead — every sqlite caller here is a ":memory:" test fixture.
    if url.startswith("sqlite://"):
        return "sqlite+aiosqlite://" + url[len("sqlite://"):]
    return url


def _schema_connect_args(cfg: DBConfig, url: str) -> dict:
    # SQLite has no Postgres-style schema concept — "aviaralabs-relay"
    # would be interpreted as an attached-database name and error with
    # "unknown database". Every sqlite caller is a test fixture using
    # ":memory:" anyway, where schema isolation is meaningless.
    if not cfg.database_schema or url.startswith("sqlite"):
        return {}
    # Sets the actual Postgres session search_path at connect time
    # (quoted — the schema name contains a hyphen) rather than a
    # SQLAlchemy-level schema_translate_map: the translate map only
    # rewrites compiled Core/ORM statements, so Alembic's own
    # inspector-based reflection (which queries system catalogs
    # directly, following search_path) would still see the OTHER
    # app's tables sitting in `public`. A real search_path fixes
    # both paths identically, with zero change to any model's
    # __tablename__/ForeignKey string. See DBConfig.database_schema's
    # docstring for why this exists at all.
    return {"options": f'-c search_path="{cfg.database_schema}"'}


# Confirmed required (2026-11-18), found via a burst load test: SQLAlchemy's
# default pool (pool_size=5 + max_overflow=10 = 15 connections) is sized
# per ENGINE — and this app builds a separate engine per module
# (app.py, webhooks.py, ingestion/jobs.py each call get_session_factory
# independently). The Supabase project's pooler (session mode) caps the
# WHOLE PROJECT at 15 concurrent connections regardless of how many of
# our own engines ask for them, so two or three engines at the default
# size blow straight through that ceiling under any real concurrency.
# Capped small enough that web process (2 engines) + worker (1 engine)
# together stay well under 15, leaving headroom for migrations/ad-hoc
# queries run alongside a live test.
_POOL_SIZE = 2
_MAX_OVERFLOW = 1


def get_engine(cfg: DBConfig) -> Engine:
    url = normalize_database_url(cfg.database_url)
    connect_args = _schema_connect_args(cfg, url)

    if url.startswith("sqlite"):
        # SQLite's pool classes (StaticPool/NullPool/SingletonThreadPool)
        # don't accept pool_size/max_overflow — only real DB backends do.
        return create_engine(url, connect_args=connect_args)
    return create_engine(
        url, pool_size=_POOL_SIZE, max_overflow=_MAX_OVERFLOW, connect_args=connect_args
    )


def get_session_factory(cfg: DBConfig) -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(cfg))


def get_async_engine(cfg: DBConfig) -> AsyncEngine:
    """Async counterpart to get_engine — exists only for fastapi-users'
    SQLAlchemyUserDatabase, which (as of fastapi-users-db-sqlalchemy 7.x)
    requires an AsyncSession. Every other part of this app stays on the
    sync engine above; this is deliberately narrow, not a migration of
    the whole app to async."""
    url = _async_database_url(normalize_database_url(cfg.database_url))
    connect_args = _schema_connect_args(cfg, url)

    if url.startswith("sqlite"):
        return create_async_engine(url, connect_args=connect_args)
    return create_async_engine(
        url, pool_size=_POOL_SIZE, max_overflow=_MAX_OVERFLOW, connect_args=connect_args
    )


def get_async_session_factory(cfg: DBConfig) -> async_sessionmaker[AsyncSession]:
    # expire_on_commit=False: fastapi_users_db_sqlalchemy's own
    # add_oauth_account() commits and returns the User without a
    # follow-up refresh — under the default expire_on_commit=True, any
    # attribute access on that returned object (even .id) needs an
    # implicit lazy-load, which raises MissingGreenlet outside an
    # awaited context. This is the documented workaround for async
    # SQLAlchemy sessions used with libraries that don't refresh after
    # their own commits.
    return async_sessionmaker(bind=get_async_engine(cfg), expire_on_commit=False)
