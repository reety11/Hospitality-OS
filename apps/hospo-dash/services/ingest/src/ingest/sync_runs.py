from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol, Sequence


@dataclass(frozen=True)
class SyncRunRecord:
    id: str


def utc_now() -> datetime:
    return datetime.now(tz=timezone.utc)


def truncate_error_summary(message: str, *, max_len: int = 1024) -> str:
    if max_len <= 0:
        return ""
    if len(message) <= max_len:
        return message
    if max_len <= 3:
        return message[:max_len]
    return message[: max_len - 3] + "..."


class Cursor(Protocol):
    def execute(self, sql: str, params: Sequence[Any]) -> None: ...

    def fetchone(self) -> Sequence[Any] | None: ...


class Connection(Protocol):
    def cursor(self) -> Cursor: ...

    def commit(self) -> None: ...


class SyncRunsRepository:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def start_run(self, *, integration_id: str) -> SyncRunRecord:
        started_at = utc_now()

        cursor = self._connection.cursor()
        cursor.execute(
            """
            INSERT INTO sync_runs (
              integration_id,
              started_at,
              status,
              finished_at,
              error_summary,
              created_at,
              updated_at
            )
            VALUES (%s, %s, %s, NULL, NULL, %s, %s)
            RETURNING id
            """,
            (integration_id, started_at, "running", started_at, started_at),
        )
        row = cursor.fetchone()
        if row is None or row[0] is None:
            raise RuntimeError("sync_runs insert did not return an id")

        self._connection.commit()
        return SyncRunRecord(id=str(row[0]))

    def mark_success(self, *, sync_run_id: str) -> None:
        finished_at = utc_now()
        cursor = self._connection.cursor()
        cursor.execute(
            """
            UPDATE sync_runs
            SET status = %s,
                finished_at = %s,
                error_summary = NULL,
                updated_at = %s
            WHERE id = %s
            """,
            ("success", finished_at, finished_at, sync_run_id),
        )
        self._connection.commit()

    def mark_failed(self, *, sync_run_id: str, error: Exception) -> None:
        finished_at = utc_now()
        summary = truncate_error_summary(str(error), max_len=1024)

        cursor = self._connection.cursor()
        cursor.execute(
            """
            UPDATE sync_runs
            SET status = %s,
                finished_at = %s,
                error_summary = %s,
                updated_at = %s
            WHERE id = %s
            """,
            ("failed", finished_at, summary, finished_at, sync_run_id),
        )
        self._connection.commit()
