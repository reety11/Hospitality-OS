from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

import pytest

from ingest.pubs.jobs import derive_planning_signals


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


def test_match_signal_keywords_extracts_snippets_for_both_signal_types() -> None:
    description = (
        "Change of use from public house to mixed-use scheme, including demolition "
        "and redevelopment of rear pub extensions."
    )
    matches = derive_planning_signals._match_signal_keywords(description)

    assert {match.signal_type for match in matches} == {
        "planning_change_of_use_pub",
        "planning_redevelopment_risk",
    }
    snippets = [match.match_snippet.lower() for match in matches]
    assert any("change of use" in snippet for snippet in snippets)
    assert any("demolition" in snippet or "redevelopment" in snippet for snippet in snippets)


def test_derive_planning_signals_detects_keywords_and_joins_conservatively(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ensure_calls: list[tuple[str, str]] = []

    def _fake_ensure_tables(client: object, dataset_id: str, bq_location: str) -> None:
        del client
        ensure_calls.append((dataset_id, bq_location))

    monkeypatch.setattr(derive_planning_signals, "ensure_pubs_tables", _fake_ensure_tables)

    client = _FakeBigQueryClient(
        query_rows_by_pattern={
            "FROM `proj.raw.pubs_premises`": [
                {
                    "premises_id": "prem-1",
                    "address_full": "10 High Street, London",
                    "postcode": "SW1A1AA",
                },
                {
                    "premises_id": "prem-2",
                    "address_full": "22 Brewery Road, London",
                    "postcode": "E1 1AA",
                },
            ],
            "FROM `proj.raw.pubs_raw_planning`": [
                {
                    "source_id": "london_datahub_csv",
                    "source_record_id": "camden-1001",
                    "application_ref": "2026/00123/FUL",
                    "application_description": "Change of use from public house to flats.",
                    "application_address": "10 HIGH STREET",
                    "postcode": "SW1A 1AA",
                    "application_status": "Decided",
                    "application_decision": "Refused",
                    "application_date": "2026-01-03",
                    "ingested_at": "2026-02-24T10:00:00Z",
                },
                {
                    "source_id": "london_datahub_csv",
                    "source_record_id": "camden-1002",
                    "application_ref": "2026/00456/FUL",
                    "application_description": "Demolition and redevelopment of existing pub.",
                    "application_address": "22 Brewery Road",
                    "postcode": "E1 1AA",
                    "application_status": "Submitted",
                    "application_decision": None,
                    "application_date": "2026-01-15",
                    "ingested_at": "2026-02-24T10:00:00Z",
                },
                {
                    "source_id": "london_datahub_csv",
                    "source_record_id": "camden-1003",
                    "application_ref": "2026/00457/FUL",
                    "application_description": "Change of use from public house to offices.",
                    "application_address": "999 Industrial Estate",
                    "postcode": "SW1A 1AA",
                    "application_status": "Submitted",
                    "application_decision": None,
                    "application_date": "2026-01-16",
                    "ingested_at": "2026-02-24T10:00:00Z",
                },
                {
                    "source_id": "london_datahub_csv",
                    "source_record_id": "camden-1004",
                    "application_ref": "2026/00458/FUL",
                    "application_description": "Alterations to existing frontage.",
                    "application_address": "10 High Street",
                    "postcode": "SW1A 1AA",
                    "application_status": "Validated",
                    "application_decision": None,
                    "application_date": "2026-01-17",
                    "ingested_at": "2026-02-24T10:00:00Z",
                },
            ],
        }
    )

    result = derive_planning_signals.derive_planning_signals(
        client=client,
        dataset_id="proj.raw",
        bq_location="EU",
        source_run_id="run-plan-1",
        observed_at=datetime(2026, 2, 24, 17, 0, tzinfo=timezone.utc),
    )

    assert ensure_calls == [("proj.raw", "EU")]
    assert result.source_run_id == "run-plan-1"
    assert result.planning_records_considered == 4
    assert result.planning_records_matched == 2
    assert result.signal_rows_upserted == 2

    assert len(client.insert_calls) == 1
    insert_call = client.insert_calls[0]
    assert insert_call.table == "proj.raw.pubs_signals_planning_staging_run_plan_1"
    assert len(insert_call.rows) == 2

    rows_by_type = {row["signal_type"]: row for row in insert_call.rows}
    assert set(rows_by_type) == {
        "planning_change_of_use_pub",
        "planning_redevelopment_risk",
    }

    change_row = rows_by_type["planning_change_of_use_pub"]
    assert change_row["premises_id"] == "prem-1"
    assert change_row["source"] == "planning"
    assert change_row["source_id"] == "london_datahub_csv:camden-1001"
    assert "change of use" in change_row["signal_payload"]["match_snippet"].lower()
    assert change_row["signal_payload"]["join"]["quality"] == "high"
    assert change_row["signal_value"].startswith("Planning application mentions change of use")

    redevelopment_row = rows_by_type["planning_redevelopment_risk"]
    assert redevelopment_row["premises_id"] == "prem-2"
    assert redevelopment_row["source_id"] == "london_datahub_csv:camden-1002"
    assert (
        "redevelopment"
        in redevelopment_row["signal_payload"]["match_snippet"].lower()
    )
    assert redevelopment_row["signal_payload"]["application_ref"] == "2026/00456/FUL"

    all_queries = "\n\n".join(call.query for call in client.query_calls)
    assert "ALTER TABLE `proj.raw.pubs_signals` ADD COLUMN IF NOT EXISTS is_primary BOOL" in all_queries
    assert "CREATE TABLE `proj.raw.pubs_signals_planning_staging_run_plan_1`" in all_queries
    assert "MERGE `proj.raw.pubs_signals` AS target" in all_queries
    assert "AND target.source = source.source" in all_queries
    assert "AND target.source_id = source.source_id" in all_queries
    assert "AND target.signal_type = source.signal_type" in all_queries
    assert "DROP TABLE IF EXISTS `proj.raw.pubs_signals_planning_staging_run_plan_1`" in all_queries
    assert {call.location for call in client.query_calls} == {"EU"}


def test_derive_planning_signals_skips_keyword_rows_without_conservative_match(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(derive_planning_signals, "ensure_pubs_tables", lambda *_args, **_kwargs: None)

    client = _FakeBigQueryClient(
        query_rows_by_pattern={
            "FROM `proj.raw.pubs_premises`": [
                {
                    "premises_id": "prem-1",
                    "address_full": "10 High Street, London",
                    "postcode": "SW1A 1AA",
                }
            ],
            "FROM `proj.raw.pubs_raw_planning`": [
                {
                    "source_id": "london_datahub_csv",
                    "source_record_id": "camden-2001",
                    "application_ref": "2026/00201/FUL",
                    "application_description": "Change of use from public house to offices.",
                    "application_address": "999 Industrial Estate",
                    "postcode": "SW1A 1AA",
                    "application_status": "Submitted",
                    "application_decision": None,
                    "application_date": "2026-01-20",
                    "ingested_at": "2026-02-24T10:00:00Z",
                }
            ],
        }
    )

    result = derive_planning_signals.derive_planning_signals(
        client=client,
        dataset_id="proj.raw",
        bq_location="EU",
        source_run_id="run-plan-empty",
    )

    assert result.source_run_id == "run-plan-empty"
    assert result.planning_records_considered == 1
    assert result.planning_records_matched == 0
    assert result.signal_rows_upserted == 0
    assert client.insert_calls == []
    assert all("MERGE `proj.raw.pubs_signals`" not in call.query for call in client.query_calls)


def test_run_from_env_requires_bq_location() -> None:
    with pytest.raises(SystemExit, match="BQ_LOCATION env var is required"):
        derive_planning_signals.run_from_env(
            environ={
                "BQ_PROJECT": "proj",
                "BQ_DATASET": "raw",
            }
        )
