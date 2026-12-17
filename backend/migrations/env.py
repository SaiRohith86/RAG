"""Alembic environment: migrations run against the app's own database.

The URL comes from backend.app.config.Settings (DATABASE_URL in the
project-root .env, or the environment), normalised exactly as the app
normalises it (postgres:// -> postgresql+psycopg://, empty -> SQLite file).
Fresh installs still work without Alembic: the app creates missing tables
via SQLModel.metadata.create_all() on startup. Alembic is for evolving the
schema of an existing database - see README "Database migrations".
"""
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool
from sqlmodel import SQLModel

from backend.app import models  # noqa: F401  (register tables on metadata)
from backend.app.config import Settings

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = SQLModel.metadata


def _render_item(type_, obj, autogen_context):
    """Autogenerate emits sqlmodel AutoString without its import; add it."""
    if type_ == "type" and obj.__class__.__module__.startswith("sqlmodel"):
        autogen_context.imports.add("import sqlmodel.sql.sqltypes")
    return False


def _database_url() -> str:
    # Fresh Settings() (not the cached get_settings()) so CLI runs and tests
    # honour the current environment.
    return Settings().database_url


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        render_item=_render_item,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = _database_url()
    connectable = engine_from_config(section, prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            render_item=_render_item,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
