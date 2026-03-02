from __future__ import annotations

from typing import Any, Sequence

from ingest.sync_runs import Connection, Cursor, SyncRunsRepository, truncate_error_summary


class FakeCursor(Cursor):
    def __init__(self, connection: "FakeConnection") -> None:
        self._connection = connection

    def execute(self, sql: str, params: "Sequence[Any]") -> None:
        self._connection.exec_calls.append((sql, params))

        normalized = " ".join(sql.split()).lower()
        if "insert into sync_runs" in normalized:
            self._connection._next_fetchone = ("run-123",)
        else:
            self._connection._next_fetchone = None

    def fetchone(self) -> tuple[str] | None:
        return self._connection._next_fetchone


class FakeConnection(Connection):
    def __init__(self) -> None:
        self.exec_calls: list[tuple[str, Sequence[Any]]] = []
        self.commits = 0
        self._next_fetchone: tuple[str] | None = None

    def cursor(self) -> FakeCursor:
        return FakeCursor(self)

    def commit(self) -> None:
        self.commits += 1


def test_truncate_error_summary() -> None:
    assert truncate_error_summary("hi", max_len=1024) == "hi"
    assert truncate_error_summary("abcd", max_len=3) == "abc"
    assert truncate_error_summary("abcd", max_len=2) == "ab"
    assert truncate_error_summary("abcd", max_len=0) == ""
    assert truncate_error_summary("abcd", max_len=4) == "abcd"
    assert truncate_error_summary("abcdefgh", max_len=6) == "abc..."


def test_sync_runs_status_transitions() -> None:
    conn = FakeConnection()
    repo = SyncRunsRepository(conn)

    record = repo.start_run(integration_id="integration-1")
    assert record.id == "run-123"
    assert conn.commits == 1

    repo.mark_success(sync_run_id=record.id)
    assert conn.commits == 2

    repo.mark_failed(sync_run_id=record.id, error=RuntimeError("boom"))
    assert conn.commits == 3

    normalized_sql = [" ".join(sql.split()).lower() for (sql, _params) in conn.exec_calls]
    assert any("insert into sync_runs" in stmt for stmt in normalized_sql)
    assert sum("update sync_runs" in stmt for stmt in normalized_sql) == 2

    failed_call = conn.exec_calls[-1]
    assert failed_call[1][0] == "failed"
    assert failed_call[1][2] == "boom"
