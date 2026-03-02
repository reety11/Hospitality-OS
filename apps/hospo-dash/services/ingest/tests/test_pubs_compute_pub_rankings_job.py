from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

import pytest

from ingest.pubs.jobs import compute_pub_rankings
from ingest.pubs.ranking import TARGET_TYPE_OPERATING_INDEPENDENT, TARGET_TYPE_RECENTLY_CLOSED


class _FakeQueryJob:
    def __init__(self, rows: Sequence[Mapping[str, Any]] | None = None) -> None:
        self._rows = list(rows or [])

    def result(self) -> list[Mapping[str, Any]]:
        return list(self._rows)


@dataclass(frozen=True)
class _QueryCall:
    query: str
    location: str


@dataclass(frozen=True)
class _InsertCall:
    table: str
    rows: list[dict[str, Any]]


class _FakeBigQueryClient:
    def __init__(
        self,
        *,
        query_rows_by_pattern: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
        insert_errors: Sequence[dict[str, Any]] | None = None,
    ) -> None:
        self.query_calls: list[_QueryCall] = []
        self.insert_calls: list[_InsertCall] = []
        self._query_rows_by_pattern = {
            pattern: list(rows)
            for pattern, rows in (query_rows_by_pattern or {}).items()
        }
        self._insert_errors = list(insert_errors or [])

    def get_table(self, table_ref: str) -> object:
        return {"table_ref": table_ref}

    def query(self, query: str, *, location: str) -> _FakeQueryJob:
        self.query_calls.append(_QueryCall(query=query, location=location))
        for pattern, rows in self._query_rows_by_pattern.items():
            if pattern in query:
                return _FakeQueryJob(rows)
        return _FakeQueryJob()

    def insert_rows_json(
        self,
        table: str,
        json_rows: Sequence[Mapping[str, Any]],
    ) -> Sequence[dict[str, Any]]:
        rows = [dict(row) for row in json_rows]
        self.insert_calls.append(_InsertCall(table=table, rows=rows))
        return self._insert_errors


def test_compute_pub_rankings_stages_merges_and_refreshes_view(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ensure_calls: list[tuple[str, str]] = []

    def _fake_ensure_tables(client: object, dataset_id: str, bq_location: str) -> None:
        del client
        ensure_calls.append((dataset_id, bq_location))

    monkeypatch.setattr(compute_pub_rankings, "ensure_pubs_tables", _fake_ensure_tables)
    client = _FakeBigQueryClient(
        query_rows_by_pattern={
            "FROM `proj.raw.pubs_premises`": [
                {"premises_id": "prem-1", "status": "closed"},
                {"premises_id": "prem-2", "status": "open"},
            ],
            "FROM `proj.raw.pubs_signals`": [
                {
                    "premises_id": "prem-1",
                    "signal_type": "osm_status",
                    "signal_value": "closed",
                    "numeric_value": None,
                },
                {
                    "premises_id": "prem-1",
                    "signal_type": "licence_status",
                    "signal_value": "revoked",
                    "numeric_value": None,
                },
                {
                    "premises_id": "prem-1",
                    "signal_type": "company_accounts_overdue",
                    "signal_value": "true",
                    "numeric_value": 1.0,
                },
                {
                    "premises_id": "prem-2",
                    "signal_type": "osm_status",
                    "signal_value": "open",
                    "numeric_value": None,
                },
                {
                    "premises_id": "prem-2",
                    "signal_type": "licence_status",
                    "signal_value": "active",
                    "numeric_value": None,
                },
                {
                    "premises_id": "prem-2",
                    "signal_type": "company_sic_pubs",
                    "signal_value": "true",
                    "numeric_value": 1.0,
                },
            ],
            "FROM `proj.raw.pubs_premises_company_links`": [
                {"premises_id": "prem-1"},
            ],
        }
    )

    result = compute_pub_rankings.compute_pub_rankings(
        client=client,
        dataset_id="proj.raw",
        bq_location="EU",
        source_run_id="run-123",
        observed_at=datetime(2026, 2, 24, 18, 0, tzinfo=timezone.utc),
    )

    assert ensure_calls == [("proj.raw", "EU")]
    assert result.source_run_id == "run-123"
    assert result.premises_considered == 2
    assert result.rankings_upserted == 4

    assert len(client.insert_calls) == 1
    insert_call = client.insert_calls[0]
    assert insert_call.table == "proj.raw.pubs_rankings_staging_run_123"

    rows_by_target = {(row["premises_id"], row["target_type"]): row for row in insert_call.rows}
    assert ("prem-1", TARGET_TYPE_RECENTLY_CLOSED) in rows_by_target
    assert ("prem-1", TARGET_TYPE_OPERATING_INDEPENDENT) in rows_by_target
    assert ("prem-2", TARGET_TYPE_RECENTLY_CLOSED) in rows_by_target
    assert ("prem-2", TARGET_TYPE_OPERATING_INDEPENDENT) in rows_by_target

    closed_score = rows_by_target[("prem-1", TARGET_TYPE_RECENTLY_CLOSED)]["score_total"]
    operating_score = rows_by_target[("prem-1", TARGET_TYPE_OPERATING_INDEPENDENT)]["score_total"]
    assert closed_score > operating_score

    all_queries = "\n\n".join(call.query for call in client.query_calls)
    assert (
        "ALTER TABLE `proj.raw.pubs_rankings` "
        "ADD COLUMN IF NOT EXISTS score_components_json JSON" in all_queries
    )
    assert "CREATE TABLE `proj.raw.pubs_rankings_staging_run_123`" in all_queries
    assert "MERGE `proj.raw.pubs_rankings` AS target" in all_queries
    assert "ON target.premises_id = source.premises_id" in all_queries
    assert "AND target.target_type = source.target_type" in all_queries
    assert "AND target.computed_at = source.computed_at" in all_queries
    assert "CREATE OR REPLACE VIEW `proj.raw.pubs_rankings_current` AS" in all_queries
    assert "SELECT premises_id, MAX(computed_at) AS computed_at" in all_queries
    assert "DROP TABLE IF EXISTS `proj.raw.pubs_rankings_staging_run_123`" in all_queries
    assert {call.location for call in client.query_calls} == {"EU"}


def test_compute_pub_rankings_drops_staging_when_insert_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(compute_pub_rankings, "ensure_pubs_tables", lambda *_args, **_kwargs: None)
    client = _FakeBigQueryClient(
        query_rows_by_pattern={
            "FROM `proj.raw.pubs_premises`": [
                {"premises_id": "prem-1", "status": "closed"},
            ],
            "FROM `proj.raw.pubs_signals`": [
                {
                    "premises_id": "prem-1",
                    "signal_type": "osm_status",
                    "signal_value": "closed",
                    "numeric_value": None,
                },
            ],
            "FROM `proj.raw.pubs_premises_company_links`": [],
        },
        insert_errors=[{"index": 0, "errors": ["invalid row"]}],
    )

    with pytest.raises(RuntimeError, match="BigQuery staging insert failed"):
        compute_pub_rankings.compute_pub_rankings(
            client=client,
            dataset_id="proj.raw",
            bq_location="EU",
            source_run_id="run-error",
        )

    assert any(
        "DROP TABLE IF EXISTS `proj.raw.pubs_rankings_staging_run_error`" in call.query
        for call in client.query_calls
    )
