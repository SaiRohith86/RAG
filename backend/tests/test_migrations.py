"""Alembic baseline must build exactly the schema the models define.

Fresh installs don't need Alembic (create_all on startup), but the baseline
migration has to match the models or future migrations start from a lie.
"""
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect
from sqlmodel import SQLModel

from backend.app import models  # noqa: F401  (register tables)
from backend.app.config import ROOT_DIR


def test_baseline_migration_matches_models(monkeypatch, tmp_path):
    db = tmp_path / "migrated.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db}")
    cfg = Config(str(ROOT_DIR / "alembic.ini"))
    command.upgrade(cfg, "head")
    tables = set(inspect(create_engine(f"sqlite:///{db}")).get_table_names())
    assert tables - {"alembic_version"} == set(SQLModel.metadata.tables)
    command.downgrade(cfg, "base")
    tables = set(inspect(create_engine(f"sqlite:///{db}")).get_table_names())
    assert tables == {"alembic_version"}
