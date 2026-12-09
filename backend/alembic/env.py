import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dealercenter_agent.config import DBConfig  # noqa: E402
from dealercenter_agent.db.engine import get_engine, normalize_database_url  # noqa: E402
from dealercenter_agent.db.models import Base  # noqa: E402

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# DATABASE_URL always comes from .env via DBConfig, never from alembic.ini
# — one source of truth, same one the app itself reads. ConfigParser (which
# backs Alembic's Config object) treats a bare "%" as interpolation syntax,
# which breaks on a URL-encoded password (e.g. "%40" for "@") — escape it.
db_url = normalize_database_url(DBConfig().database_url).replace("%", "%%")
config.set_main_option("sqlalchemy.url", db_url)

target_metadata = Base.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    Builds the engine via db/engine.py's own get_engine() — the same
    function the app uses — rather than a second, separately-configured
    engine_from_config() call, so a connect-time detail like the
    search_path override below (see DBConfig.database_schema's
    docstring) can't silently diverge between the app and its
    migrations.
    """
    cfg = DBConfig()
    connectable = get_engine(cfg)

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            # `or None` — a falsy-but-not-None value (an unset env var
            # reads as "", not None) makes Alembic treat the version
            # table as schema-qualified anyway, producing a mismatch
            # against the real unscoped alembic_version table and a
            # DuplicateTable error on the next migration run.
            version_table_schema=cfg.database_schema or None,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
