import os

from pydantic import BaseModel
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine


class DbHealthResult(BaseModel):
    status: str


def _database_url() -> str:
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL is not set")
    return database_url


def _engine() -> Engine:
    return create_engine(_database_url(), pool_pre_ping=True)


def get_engine() -> Engine:
    return _engine()


def check_db_health() -> DbHealthResult:
    engine = _engine()
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return DbHealthResult(status="ok")
