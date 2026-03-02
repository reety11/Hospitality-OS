from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

import pytest

import ingest.pubs.jobs.find_company_candidates as find_company_candidates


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


def test_score_rule_based_boosts_name_postcode_and_active_status() -> None:
    score = find_company_candidates._score_rule_based(
        licence_holder_name="King's Arms Ltd",
        candidate_company_name="KINGS ARMS LTD",
        premises_postcode="sw1a1aa",
        company_postcode="SW1A 1AA",
        candidate_company_status="active",
    )

    assert score.name_similarity == pytest.approx(1.0)
    assert score.postcode_match is True
    assert score.score == pytest.approx(1.0)


def test_score_rule_based_is_lower_without_postcode_match() -> None:
    score = find_company_candidates._score_rule_based(
        licence_holder_name="The Red Lion Taverns",
        candidate_company_name="RED LION TAVERNS LTD",
        premises_postcode="E1 6AN",
        company_postcode="SE1 2AA",
        candidate_company_status="dissolved",
    )

    assert score.postcode_match is False
    assert score.score == pytest.approx(0.45)


def test_find_company_candidates_stages_and_merges_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ensure_calls: list[tuple[str, str]] = []

    def _fake_ensure_tables(client: object, dataset_id: str, bq_location: str) -> None:
        del client
        ensure_calls.append((dataset_id, bq_location))

    monkeypatch.setattr(find_company_candidates, "ensure_pubs_tables", _fake_ensure_tables)

    client = _FakeBigQueryClient(
        query_rows_by_pattern={
            "WITH latest_licensing AS": [
                {
                    "premises_id": "prem-1",
                    "licence_holder_name": "King's Arms Ltd",
                    "premises_postcode": "SW1A 1AA",
                },
                {
                    "premises_id": "prem-2",
                    "licence_holder_name": "Red Lion Taverns",
                    "premises_postcode": "E1 6AN",
                },
            ]
        }
    )

    search_calls: list[str] = []
    profile_calls: list[str] = []

    def _fake_search_companies(query: str) -> Mapping[str, Any]:
        search_calls.append(query)
        if query == "King's Arms Ltd":
            return {
                "items": [
                    {
                        "company_number": "01234567",
                        "title": "KING'S ARMS LTD",
                        "company_status": "active",
                        "address_snippet": "10 Whitehall, London, SW1A 1AA",
                    },
                    {
                        "company_number": "09999999",
                        "title": "KINGS ARMS HOLDINGS LTD",
                        "company_status": "active",
                    },
                ]
            }
        if query == "Red Lion Taverns":
            return {
                "items": [
                    {
                        "company_number": "02222222",
                        "title": "RED LION TAVERNS LTD",
                        "company_status": "active",
                    }
                ]
            }
        return {"items": []}

    def _fake_get_company_profile(company_number: str) -> Mapping[str, Any]:
        profile_calls.append(company_number)
        if company_number == "01234567":
            return {
                "company_number": "01234567",
                "company_name": "KING'S ARMS LTD",
                "company_status": "active",
                "registered_office_address": {"postal_code": "SW1A 1AA"},
            }
        if company_number == "09999999":
            return {
                "company_number": "09999999",
                "company_name": "KINGS ARMS HOLDINGS LTD",
                "company_status": "active",
                "registered_office_address": {
                    "address_line_1": "1 Fleet St",
                    "locality": "London",
                    "postal_code": "EC4Y 1AA",
                },
            }
        if company_number == "02222222":
            return {
                "company_number": "02222222",
                "company_name": "RED LION TAVERNS LTD",
                "company_status": "active",
                "registered_office_address": {"postal_code": "E1 6AN"},
            }
        raise AssertionError(f"unexpected profile lookup: {company_number}")

    result = find_company_candidates.find_company_candidates(
        client=client,
        dataset_id="proj.raw",
        bq_location="EU",
        source_run_id="run-123",
        observed_at=datetime(2026, 2, 24, 15, 0, tzinfo=timezone.utc),
        search_companies_fn=_fake_search_companies,
        get_company_profile_fn=_fake_get_company_profile,
        max_candidates_per_premises=3,
    )

    assert ensure_calls == [("proj.raw", "EU")]
    assert result.source_run_id == "run-123"
    assert result.premises_considered == 2
    assert result.candidate_rows_upserted == 3
    assert search_calls == ["King's Arms Ltd", "Red Lion Taverns"]
    assert profile_calls == ["01234567", "09999999", "02222222"]

    assert len(client.insert_calls) == 1
    insert_call = client.insert_calls[0]
    assert insert_call.table == "proj.raw.pubs_company_candidates_staging_run_123"

    rows_by_company = {row["candidate_company_number"]: row for row in insert_call.rows}
    assert rows_by_company["01234567"]["premises_id"] == "prem-1"
    assert rows_by_company["01234567"]["candidate_score_rule_based"] == pytest.approx(1.0)
    assert rows_by_company["01234567"]["source_run_id"] == "run-123"
    assert rows_by_company["01234567"]["match_method"] == "rule_based"
    assert rows_by_company["02222222"]["premises_id"] == "prem-2"
    assert rows_by_company["02222222"]["candidate_score_rule_based"] == pytest.approx(0.8125)
    assert rows_by_company["09999999"]["candidate_score_rule_based"] < 1.0
    assert rows_by_company["09999999"]["candidate_address_snippet"] == "1 Fleet St, London, EC4Y 1AA"

    all_queries = "\n\n".join(call.query for call in client.query_calls)
    assert "ALTER TABLE `proj.raw.pubs_company_candidates` ADD COLUMN IF NOT EXISTS source_run_id STRING" in all_queries
    assert "CREATE TABLE `proj.raw.pubs_company_candidates_staging_run_123`" in all_queries
    assert "MERGE `proj.raw.pubs_company_candidates` AS target" in all_queries
    assert "ON target.source_run_id = source.source_run_id" in all_queries
    assert "AND target.premises_id = source.premises_id" in all_queries
    assert "AND target.candidate_company_number = source.candidate_company_number" in all_queries
    assert "DROP TABLE IF EXISTS `proj.raw.pubs_company_candidates_staging_run_123`" in all_queries
    assert {call.location for call in client.query_calls} == {"EU"}


def test_find_company_candidates_drops_staging_when_insert_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(find_company_candidates, "ensure_pubs_tables", lambda *_args, **_kwargs: None)

    client = _FakeBigQueryClient(
        query_rows_by_pattern={
            "WITH latest_licensing AS": [
                {
                    "premises_id": "prem-1",
                    "licence_holder_name": "King's Arms Ltd",
                    "premises_postcode": "SW1A 1AA",
                }
            ]
        },
        insert_errors=[{"index": 0, "errors": ["invalid row"]}],
    )

    with pytest.raises(RuntimeError, match="BigQuery staging insert failed"):
        find_company_candidates.find_company_candidates(
            client=client,
            dataset_id="proj.raw",
            bq_location="EU",
            source_run_id="run-error",
            search_companies_fn=lambda _query: {
                "items": [
                    {
                        "company_number": "01234567",
                        "title": "KINGS ARMS LTD",
                        "company_status": "active",
                    }
                ]
            },
            get_company_profile_fn=lambda _company_number: {
                "company_name": "KINGS ARMS LTD",
                "company_status": "active",
                "registered_office_address": {"postal_code": "SW1A 1AA"},
            },
        )

    assert any(
        "DROP TABLE IF EXISTS `proj.raw.pubs_company_candidates_staging_run_error`" in call.query
        for call in client.query_calls
    )
