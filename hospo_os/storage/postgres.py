from __future__ import annotations

import os
import re
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable, Mapping, Sequence

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from hospo_os.storage.serialization import dataclass_from_json, to_jsonable

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _quote_ident(name: str) -> str:
    if not _IDENT_RE.match(name):
        raise ValueError(f"Invalid SQL identifier: {name}")
    return f'"{name}"'


@dataclass(frozen=True)
class PostgresSettings:
    dsn: str | None
    host: str | None
    port: int
    database: str | None
    user: str | None
    password: str | None
    sslmode: str | None
    pool_min: int
    pool_max: int

    @classmethod
    def from_env(cls) -> "PostgresSettings":
        dsn = os.environ.get("HOSPO_DB_DSN")
        host = os.environ.get("HOSPO_DB_HOST")
        port = int(os.environ.get("HOSPO_DB_PORT", "5432"))
        database = os.environ.get("HOSPO_DB_NAME")
        user = os.environ.get("HOSPO_DB_USER")
        password = os.environ.get("HOSPO_DB_PASSWORD")
        sslmode = os.environ.get("HOSPO_DB_SSLMODE", "require")
        pool_min = int(os.environ.get("HOSPO_DB_POOL_MIN", "1"))
        pool_max = int(os.environ.get("HOSPO_DB_POOL_MAX", "5"))
        return cls(
            dsn=dsn,
            host=host,
            port=port,
            database=database,
            user=user,
            password=password,
            sslmode=sslmode,
            pool_min=pool_min,
            pool_max=pool_max,
        )

    def build_dsn(self) -> str:
        if self.dsn:
            return self.dsn
        parts = []
        if self.host:
            parts.append(f"host={self.host}")
        if self.port:
            parts.append(f"port={self.port}")
        if self.database:
            parts.append(f"dbname={self.database}")
        if self.user:
            parts.append(f"user={self.user}")
        if self.password:
            parts.append(f"password={self.password}")
        if self.sslmode:
            parts.append(f"sslmode={self.sslmode}")
        if not parts:
            raise ValueError("Postgres settings are empty; set HOSPO_DB_DSN or HOSPO_DB_HOST")
        return " ".join(parts)


class PostgresClient:
    def __init__(self, settings: PostgresSettings) -> None:
        self._settings = settings
        self._pool = ConnectionPool(
            conninfo=settings.build_dsn(),
            min_size=max(1, settings.pool_min),
            max_size=max(1, settings.pool_max),
        )

    @classmethod
    def from_env(cls) -> "PostgresClient":
        return cls(PostgresSettings.from_env())

    @contextmanager
    def connection(self) -> Iterable[psycopg.Connection]:
        with self._pool.connection() as conn:
            yield conn

    @contextmanager
    def transaction(self) -> Iterable[psycopg.Connection]:
        with self._pool.connection() as conn:
            conn.autocommit = False
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def execute(self, sql: str, params: Sequence[Any] | None = None) -> None:
        with self.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params or ())
            conn.commit()

    def fetch_one(self, sql: str, params: Sequence[Any] | None = None) -> dict | None:
        with self.connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(sql, params or ())
                return cur.fetchone()

    def fetch_all(self, sql: str, params: Sequence[Any] | None = None) -> list[dict]:
        with self.connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(sql, params or ())
                return list(cur.fetchall())

    def close(self) -> None:
        self._pool.close()


def _normalize_column_value(value: Any) -> Any:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat()
        except Exception:
            pass
    if isinstance(value, (list, dict, tuple)):
        return str(value)
    return str(value)


class PostgresJsonStore:
    def __init__(
        self,
        *,
        client: PostgresClient,
        table: str,
        record_type: type[Any],
        key_fields: Sequence[str],
        column_fields: Sequence[str] | None = None,
        index_groups: Sequence[Sequence[str]] | None = None,
    ) -> None:
        self._client = client
        self._table = table
        self._record_type = record_type
        self._key_fields = tuple(key_fields)
        extra_columns = tuple(column_fields or ())
        self._column_fields = tuple(dict.fromkeys((*self._key_fields, *extra_columns)))
        self._index_groups = [tuple(group) for group in (index_groups or [])]
        self._ensure_table()

    def _ensure_table(self) -> None:
        column_defs = []
        for field in self._column_fields:
            required = field in self._key_fields
            null_flag = " NOT NULL" if required else ""
            column_defs.append(f"{_quote_ident(field)} text{null_flag}")
        column_defs.append("data jsonb NOT NULL")
        column_defs.append("created_at timestamptz NOT NULL DEFAULT now()")
        column_defs.append("updated_at timestamptz NOT NULL DEFAULT now()")
        pk_cols = ", ".join(_quote_ident(field) for field in self._key_fields)
        sql = (
            f"CREATE TABLE IF NOT EXISTS {_quote_ident(self._table)} ("
            f"{', '.join(column_defs)}, PRIMARY KEY ({pk_cols}))"
        )
        self._client.execute(sql)
        for group in self._index_groups:
            if not group:
                continue
            index_name = f"{self._table}_{'_'.join(group)}_idx"
            cols = ", ".join(_quote_ident(field) for field in group)
            idx_sql = (
                f"CREATE INDEX IF NOT EXISTS {_quote_ident(index_name)} "
                f"ON {_quote_ident(self._table)} ({cols})"
            )
            self._client.execute(idx_sql)

    def _encode(self, record: Any) -> Jsonb:
        return Jsonb(to_jsonable(record))

    def _decode(self, payload: Mapping[str, Any]) -> Any:
        return dataclass_from_json(payload, self._record_type)

    def _column_values(self, record: Any) -> dict[str, Any]:
        values: dict[str, Any] = {}
        for field in self._column_fields:
            values[field] = _normalize_column_value(getattr(record, field, None))
        return values

    def upsert(self, record: Any, *, column_overrides: Mapping[str, Any] | None = None) -> Any:
        with self._client.connection() as conn:
            self.upsert_with_connection(conn, record, column_overrides=column_overrides)
            conn.commit()
        return record

    def upsert_with_connection(
        self,
        conn: psycopg.Connection,
        record: Any,
        *,
        column_overrides: Mapping[str, Any] | None = None,
    ) -> None:
        columns = list(self._column_fields) + ["data"]
        column_values = self._column_values(record)
        if column_overrides:
            for key, value in column_overrides.items():
                column_values[key] = _normalize_column_value(value)
        values = [column_values[field] for field in self._column_fields]
        values.append(self._encode(record))
        placeholders = ", ".join(["%s"] * len(columns))
        insert_cols = ", ".join(_quote_ident(col) for col in columns)
        conflict = ", ".join(_quote_ident(col) for col in self._key_fields)
        update_cols = [
            f"{_quote_ident(col)} = EXCLUDED.{_quote_ident(col)}"
            for col in self._column_fields
            if col not in self._key_fields
        ]
        update_cols.append("data = EXCLUDED.data")
        update_cols.append("updated_at = now()")
        sql = (
            f"INSERT INTO {_quote_ident(self._table)} ({insert_cols}) "
            f"VALUES ({placeholders}) "
            f"ON CONFLICT ({conflict}) DO UPDATE SET {', '.join(update_cols)}"
        )
        with conn.cursor() as cur:
            cur.execute(sql, values)

    def insert_if_absent(
        self, record: Any, *, column_overrides: Mapping[str, Any] | None = None
    ) -> tuple[Any, bool]:
        columns = list(self._column_fields) + ["data"]
        column_values = self._column_values(record)
        if column_overrides:
            for key, value in column_overrides.items():
                column_values[key] = _normalize_column_value(value)
        values = [column_values[field] for field in self._column_fields]
        values.append(self._encode(record))
        placeholders = ", ".join(["%s"] * len(columns))
        insert_cols = ", ".join(_quote_ident(col) for col in columns)
        conflict = ", ".join(_quote_ident(col) for col in self._key_fields)
        sql = (
            f"INSERT INTO {_quote_ident(self._table)} ({insert_cols}) "
            f"VALUES ({placeholders}) ON CONFLICT ({conflict}) DO NOTHING"
        )
        with self._client.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, values)
                inserted = cur.rowcount == 1
            conn.commit()
        if inserted:
            return record, True
        key_values = {field: column_values[field] for field in self._key_fields}
        existing = self.get(key_values)
        return existing, False

    def get(self, key: Mapping[str, Any]) -> Any | None:
        where, params = self._build_where(key)
        sql = f"SELECT data FROM {_quote_ident(self._table)} WHERE {where} LIMIT 1"
        row = self._client.fetch_one(sql, params)
        if not row:
            return None
        return self._decode(row["data"])

    def delete(self, key: Mapping[str, Any]) -> bool:
        where, params = self._build_where(key)
        sql = f"DELETE FROM {_quote_ident(self._table)} WHERE {where}"
        with self._client.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                deleted = cur.rowcount > 0
            conn.commit()
        return deleted

    def list_all(self) -> list[Any]:
        sql = f"SELECT data FROM {_quote_ident(self._table)}"
        rows = self._client.fetch_all(sql)
        return [self._decode(row["data"]) for row in rows]

    def list_by(self, filters: Mapping[str, Any]) -> list[Any]:
        where, params = self._build_where(filters)
        sql = f"SELECT data FROM {_quote_ident(self._table)} WHERE {where}"
        rows = self._client.fetch_all(sql, params)
        return [self._decode(row["data"]) for row in rows]

    def find_one(self, filters: Mapping[str, Any]) -> Any | None:
        where, params = self._build_where(filters)
        sql = f"SELECT data FROM {_quote_ident(self._table)} WHERE {where} LIMIT 1"
        row = self._client.fetch_one(sql, params)
        if not row:
            return None
        return self._decode(row["data"])

    def _build_where(self, filters: Mapping[str, Any]) -> tuple[str, list[Any]]:
        clauses = []
        params: list[Any] = []
        for field, raw in filters.items():
            if raw is None:
                clauses.append(f"{_quote_ident(field)} IS NULL")
                continue
            clauses.append(f"{_quote_ident(field)} = %s")
            params.append(_normalize_column_value(raw))
        if not clauses:
            raise ValueError("Filters required for query")
        return " AND ".join(clauses), params


class PostgresAppendStore:
    def __init__(self, *, client: PostgresClient, table: str) -> None:
        self._client = client
        self._table = table
        self._ensure_table()

    def _ensure_table(self) -> None:
        sql = (
            f"CREATE TABLE IF NOT EXISTS {_quote_ident(self._table)} ("
            "id BIGSERIAL PRIMARY KEY, "
            "tenant_id text, "
            "created_at timestamptz NOT NULL DEFAULT now(), "
            "data jsonb NOT NULL)"
        )
        self._client.execute(sql)

    def append(self, *, tenant_id: str | None, created_at: datetime | None, data: Any) -> None:
        payload = Jsonb(to_jsonable(data))
        if created_at is None:
            sql = f"INSERT INTO {_quote_ident(self._table)} (tenant_id, data) " "VALUES (%s, %s)"
            params = (tenant_id, payload)
        else:
            sql = (
                f"INSERT INTO {_quote_ident(self._table)} (tenant_id, created_at, data) "
                "VALUES (%s, %s, %s)"
            )
            params = (tenant_id, created_at, payload)
        self._client.execute(sql, params)

    def list_all(self) -> list[dict]:
        sql = f"SELECT data FROM {_quote_ident(self._table)} ORDER BY created_at ASC"
        return self._client.fetch_all(sql)
