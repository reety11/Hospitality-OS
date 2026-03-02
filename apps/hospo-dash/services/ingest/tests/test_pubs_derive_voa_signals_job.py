from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

import pytest

from ingest.pubs.jobs import derive_voa_signals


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


def test_derive_voa_signals_matches_by_postcode_and_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ensure_calls: list[tuple[str, str]] = []

    def _fake_ensure_tables(client: object, dataset_id: str, bq_location: str) -> None:
        del client
        ensure_calls.append((dataset_id, bq_location))

    monkeypatch.setattr(derive_voa_signals, "ensure_pubs_tables", _fake_ensure_tables)

    client = _FakeBigQueryClient(
        query_rows_by_pattern={
            "FROM `proj.raw.pubs_premises`": [
                {
                    "premises_id": "prem-1",
                    "name": "The Crown",
                    "address_full": "10 High Street, London",
                    "postcode": "SW1A1AA",
                },
                {
                    "premises_id": "prem-2",
                    "name": "Rose and Crown",
                    "address_full": "99 Other Road, London",
                    "postcode": "SW1A1AA",
                },
            ],
            "FROM `proj.raw.pubs_voa_ratinglist`": [
                {
                    "list_year": "2023",
                    "assessment_reference": "A-100",
                    "hereditament_address": "10 HIGH STREET LONDON",
                    "postcode": "SW1A 1AA",
                    "primary_description": "PUBLIC HOUSE",
                    "secondary_description": "PUBLIC HOUSE AND PREMISES",
                    "rateable_value": 42000,
                    "effective_date": "2023-04-01",
                    "list_alteration_date": "2025-01-10",
                },
                {
                    "list_year": "2023",
                    "assessment_reference": "A-200",
                    "hereditament_address": "45 MARKET ROAD LONDON",
                    "postcode": "SW1A 1AA",
                    "primary_description": "SHOP",
                    "secondary_description": "",
                    "rateable_value": 12000,
                    "effective_date": "2023-04-01",
                    "list_alteration_date": "2024-01-02",
                },
            ],
        }
    )

    result = derive_voa_signals.derive_voa_signals(
        client=client,
        dataset_id="proj.raw",
        bq_location="EU",
        source_run_id="run-voa-1",
        observed_at=datetime(2026, 2, 24, 16, 30, tzinfo=timezone.utc),
    )

    assert ensure_calls == [("proj.raw", "EU")]
    assert result.source_run_id == "run-voa-1"
    assert result.premises_considered == 2
    assert result.premises_matched == 1
    assert result.signal_rows_upserted == 2

    assert len(client.insert_calls) == 1
    insert_call = client.insert_calls[0]
    assert insert_call.table == "proj.raw.pubs_signals_voa_staging_run_voa_1"

    rows_by_signal_type = {row["signal_type"]: row for row in insert_call.rows}
    assert set(rows_by_signal_type) == {"voa_rateable_value", "voa_description"}

    rateable_row = rows_by_signal_type["voa_rateable_value"]
    assert rateable_row["premises_id"] == "prem-1"
    assert rateable_row["source"] == "voa"
    assert rateable_row["source_id"] == "2023:A-100"
    assert rateable_row["signal_value"] == "42000"
    assert rateable_row["numeric_value"] == pytest.approx(42000.0)
    assert rateable_row["signal_confidence"] == pytest.approx(0.92)
    assert rateable_row["is_primary"] is True
    assert rateable_row["signal_payload"]["join"]["quality"] == "high"

    description_row = rows_by_signal_type["voa_description"]
    assert description_row["signal_value"] == "PUBLIC HOUSE | PUBLIC HOUSE AND PREMISES"
    assert description_row["signal_payload"]["assessment_reference"] == "A-100"
    assert description_row["signal_payload"]["list_year"] == "2023"

    all_queries = "\n\n".join(call.query for call in client.query_calls)
    assert "ALTER TABLE `proj.raw.pubs_signals` ADD COLUMN IF NOT EXISTS is_primary BOOL" in all_queries
    assert "CREATE TABLE `proj.raw.pubs_signals_voa_staging_run_voa_1`" in all_queries
    assert "MERGE `proj.raw.pubs_signals` AS target" in all_queries
    assert "AND target.source = source.source" in all_queries
    assert "AND target.source_id = source.source_id" in all_queries
    assert "AND target.signal_type = source.signal_type" in all_queries
    assert "DROP TABLE IF EXISTS `proj.raw.pubs_signals_voa_staging_run_voa_1`" in all_queries
    assert {call.location for call in client.query_calls} == {"EU"}


def test_derive_voa_signals_returns_zero_when_no_conservative_match(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(derive_voa_signals, "ensure_pubs_tables", lambda *_args, **_kwargs: None)

    client = _FakeBigQueryClient(
        query_rows_by_pattern={
            "FROM `proj.raw.pubs_premises`": [
                {
                    "premises_id": "prem-1",
                    "name": "The Crown",
                    "address_full": "10 High Street, London",
                    "postcode": "E1 6AN",
                }
            ],
            "FROM `proj.raw.pubs_voa_ratinglist`": [
                {
                    "list_year": "2023",
                    "assessment_reference": "X-1",
                    "hereditament_address": "88 Industrial Estate",
                    "postcode": "E1 6AN",
                    "primary_description": "WAREHOUSE",
                    "secondary_description": "",
                    "rateable_value": 88000,
                    "effective_date": "2023-04-01",
                    "list_alteration_date": None,
                }
            ],
        }
    )

    result = derive_voa_signals.derive_voa_signals(
        client=client,
        dataset_id="proj.raw",
        bq_location="EU",
        source_run_id="run-voa-empty",
    )

    assert result.source_run_id == "run-voa-empty"
    assert result.premises_considered == 1
    assert result.premises_matched == 0
    assert result.signal_rows_upserted == 0
    assert client.insert_calls == []
    assert all("MERGE `proj.raw.pubs_signals`" not in call.query for call in client.query_calls)


def test_match_scoring_and_confidence_bands() -> None:
    premises = derive_voa_signals._PremisesRecord(
        premises_id="prem-1",
        name="The Fox",
        address_full="5 Church Street",
        postcode="N1 1AA",
    )
    strong_voa = derive_voa_signals._VOARecord(
        source_id="2023:S-1",
        list_year="2023",
        assessment_reference="S-1",
        hered_address="5 CHURCH STREET",
        postcode="N1 1AA",
        primary_description="PUBLIC HOUSE",
        secondary_description="",
        rateable_value=19000,
        observed_at=None,
    )
    weak_voa = derive_voa_signals._VOARecord(
        source_id="2023:W-1",
        list_year="2023",
        assessment_reference="W-1",
        hered_address="100 INDUSTRIAL PARK",
        postcode="N1 1AA",
        primary_description="WAREHOUSE",
        secondary_description="",
        rateable_value=99000,
        observed_at=None,
    )

    strong_score, *_ = derive_voa_signals._score_candidate(premises, strong_voa)
    weak_score, *_ = derive_voa_signals._score_candidate(premises, weak_voa)

    assert strong_score >= 0.78
    assert weak_score < 0.48
    assert derive_voa_signals._confidence_for_score(strong_score) == (0.92, "high")


def test_run_from_env_requires_bq_location() -> None:
    with pytest.raises(SystemExit, match="BQ_LOCATION env var is required"):
        derive_voa_signals.run_from_env(
            environ={
                "BQ_PROJECT": "proj",
                "BQ_DATASET": "raw",
            }
        )
