from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

import pytest

from ingest.pubs.jobs import match_companies
from ingest.pubs.matching.llm_matcher import StubLLMTieBreaker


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


def test_match_companies_stages_and_merges_selected_links(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ensure_calls: list[tuple[str, str]] = []

    def _fake_ensure_tables(client: object, dataset_id: str, bq_location: str) -> None:
        del client
        ensure_calls.append((dataset_id, bq_location))

    monkeypatch.setattr(match_companies, "ensure_pubs_tables", _fake_ensure_tables)
    client = _FakeBigQueryClient(
        query_rows_by_pattern={
            "FROM `proj.raw.pubs_company_candidates`": [
                {
                    "premises_id": "prem-1",
                    "licence_holder_name": "King's Arms Ltd",
                    "company_number": "01234567",
                    "company_name": "KINGS ARMS LTD",
                    "company_status": "active",
                    "address_snippet": "10 Whitehall, SW1A 1AA",
                    "score": 0.91,
                },
                {
                    "premises_id": "prem-1",
                    "licence_holder_name": "King's Arms Ltd",
                    "company_number": "09999999",
                    "company_name": "KINGS ARMS GROUP LTD",
                    "company_status": "active",
                    "address_snippet": "1 Fleet St, EC4Y 1AA",
                    "score": 0.75,
                },
                {
                    "premises_id": "prem-2",
                    "licence_holder_name": "Red Lion Taverns",
                    "company_number": "02222221",
                    "company_name": "RED LION HOLDINGS LTD",
                    "company_status": "active",
                    "address_snippet": "London",
                    "score": 0.84,
                },
                {
                    "premises_id": "prem-2",
                    "licence_holder_name": "Red Lion Taverns",
                    "company_number": "02222222",
                    "company_name": "RED LION TAVERNS LTD",
                    "company_status": "active",
                    "address_snippet": "London",
                    "score": 0.84,
                },
            ]
        }
    )

    result = match_companies.match_companies(
        client=client,
        dataset_id="proj.raw",
        bq_location="EU",
        source_run_id="run-123",
        observed_at=datetime(2026, 2, 24, 16, 0, tzinfo=timezone.utc),
        llm_matching_enabled=True,
        llm_tie_breaker=StubLLMTieBreaker(preferred_company_number="02222222"),
    )

    assert ensure_calls == [("proj.raw", "EU")]
    assert result.source_run_id == "run-123"
    assert result.premises_considered == 2
    assert result.links_upserted == 2
    assert result.no_match_count == 0

    assert len(client.insert_calls) == 1
    insert_call = client.insert_calls[0]
    assert insert_call.table == "proj.raw.pubs_premises_company_links_staging_run_123"

    rows_by_premises = {row["premises_id"]: row for row in insert_call.rows}
    assert rows_by_premises["prem-1"]["company_number"] == "01234567"
    assert rows_by_premises["prem-1"]["match_method"] == "rule_based_threshold"
    assert rows_by_premises["prem-2"]["company_number"] == "02222222"
    assert rows_by_premises["prem-2"]["match_method"] == "llm_tie_breaker"
    assert rows_by_premises["prem-2"]["source_run_id"] == "run-123"

    all_queries = "\n\n".join(call.query for call in client.query_calls)
    assert (
        "ALTER TABLE `proj.raw.pubs_premises_company_links` "
        "ADD COLUMN IF NOT EXISTS match_score FLOAT64" in all_queries
    )
    assert "CREATE TABLE `proj.raw.pubs_premises_company_links_staging_run_123`" in all_queries
    assert "MERGE `proj.raw.pubs_premises_company_links` AS target" in all_queries
    assert "ON target.source_run_id = source.source_run_id" in all_queries
    assert "AND target.premises_id = source.premises_id" in all_queries
    assert "DROP TABLE IF EXISTS `proj.raw.pubs_premises_company_links_staging_run_123`" in all_queries
    assert {call.location for call in client.query_calls} == {"EU"}


def test_match_companies_does_not_write_when_no_candidate_meets_threshold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(match_companies, "ensure_pubs_tables", lambda *_args, **_kwargs: None)
    client = _FakeBigQueryClient(
        query_rows_by_pattern={
            "FROM `proj.raw.pubs_company_candidates`": [
                {
                    "premises_id": "prem-1",
                    "licence_holder_name": "Maybe Match Ltd",
                    "company_number": "05555555",
                    "company_name": "MAYBE MATCH LTD",
                    "company_status": "active",
                    "address_snippet": "London",
                    "score": 0.55,
                }
            ]
        }
    )

    result = match_companies.match_companies(
        client=client,
        dataset_id="proj.raw",
        bq_location="EU",
        source_run_id="run-empty",
        min_match_score=0.7,
    )

    assert result.source_run_id == "run-empty"
    assert result.premises_considered == 1
    assert result.links_upserted == 0
    assert result.no_match_count == 1
    assert client.insert_calls == []
    assert all(
        "MERGE `proj.raw.pubs_premises_company_links` AS target" not in call.query
        for call in client.query_calls
    )
