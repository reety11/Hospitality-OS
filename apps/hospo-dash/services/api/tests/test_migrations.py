import os

import pytest
from sqlalchemy import create_engine, inspect


@pytest.mark.skipif(
    not os.getenv("DATABASE_URL"), reason="DATABASE_URL must be set to run migration tests"
)
def test_alembic_upgrade_creates_core_tables() -> None:
    from alembic.config import Config

    from alembic import command

    cfg = Config("alembic.ini")
    command.upgrade(cfg, "head")

    engine = create_engine(os.environ["DATABASE_URL"])
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())

    assert "tenants" in tables
    assert "sites" in tables
    assert "users" in tables
    assert "memberships" in tables


@pytest.mark.skipif(
    not os.getenv("DATABASE_URL"), reason="DATABASE_URL must be set to run migration tests"
)
def test_alembic_upgrade_creates_integration_tables() -> None:
    from alembic.config import Config

    from alembic import command

    cfg = Config("alembic.ini")
    command.upgrade(cfg, "head")

    engine = create_engine(os.environ["DATABASE_URL"])
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())

    assert "integrations" in tables
    assert "integration_accounts" in tables
    assert "sync_runs" in tables
