from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Mapping, Sequence

import pytest

import ingest.pubs.jobs.enrich_companies as enrich_companies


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
        insert_errors_by_table: Mapping[str, Sequence[dict[str, Any]]] | None = None,
    ) -> None:
        self.query_calls: list[_QueryCall] = []
        self.insert_calls: list[_InsertCall] = []
        self._query_rows_by_pattern = {
            pattern: list(rows)
            for pattern, rows in (query_rows_by_pattern or {}).items()
        }
        self._insert_errors_by_table = {
            table: list(errors)
            for table, errors in (insert_errors_by_table or {}).items()
        }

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
        return self._insert_errors_by_table.get(table, [])


def test_derive_company_signals_from_profile_fields() -> None:
    signals = enrich_companies._derive_company_signals(
        company_number="01234567",
        profile={
            "company_status": "active",
            "accounts": {
                "next_accounts": {
                    "overdue": True,
                    "due_on": "2026-02-10",
                }
            },
            "confirmation_statement": {
                "next_due": "2026-02-20",
            },
            "has_charges": False,
            "sic_codes": ["56302", "47110"],
        },
        as_of_date=date(2026, 2, 24),
    )

    values = {signal.signal_type: signal.signal_value for signal in signals}
    assert values["company_status"] == "active"
    assert values["company_accounts_overdue"] == "true"
    assert values["company_confirmation_overdue"] == "true"
    assert values["company_has_charges"] == "false"
    assert values["company_sic_pubs"] == "true"


def test_enrich_companies_stages_companies_and_signals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ensure_calls: list[tuple[str, str]] = []

    def _fake_ensure_tables(client: object, dataset_id: str, bq_location: str) -> None:
        del client
        ensure_calls.append((dataset_id, bq_location))

    monkeypatch.setattr(enrich_companies, "ensure_pubs_tables", _fake_ensure_tables)

    client = _FakeBigQueryClient(
        query_rows_by_pattern={
            "FROM `proj.raw.pubs_premises_company_links`": [
                {"premises_id": "prem-1", "company_number": "01234567"},
                {"premises_id": "prem-2", "company_number": "01234567"},
                {"premises_id": "prem-3", "company_number": "09999999"},
            ]
        }
    )

    profile_calls: list[str] = []

    def _fake_get_company_profile(company_number: str) -> Mapping[str, Any]:
        profile_calls.append(company_number)
        if company_number == "01234567":
            return {
                "company_number": "01234567",
                "company_name": "KINGS ARMS PUB LTD",
                "company_status": "active",
                "registered_office_address": {
                    "address_line_1": "10 Whitehall",
                    "locality": "London",
                    "postal_code": "SW1A 1AA",
                },
                "accounts": {
                    "next_accounts": {
                        "overdue": True,
                        "due_on": "2026-02-10",
                    }
                },
                "confirmation_statement": {"overdue": False},
                "has_charges": False,
                "sic_codes": ["56302", "47110"],
            }
        if company_number == "09999999":
            return {
                "company_number": "09999999",
                "company_name": "HOLDCO LTD",
                "company_status": "dissolved",
                "has_charges": True,
                "sic_codes": ["82990"],
            }
        raise AssertionError(f"unexpected company number {company_number}")

    result = enrich_companies.enrich_companies(
        client=client,
        dataset_id="proj.raw",
        bq_location="EU",
        source_run_id="run-321",
        observed_at=datetime(2026, 2, 24, 18, 30, tzinfo=timezone.utc),
        get_company_profile_fn=_fake_get_company_profile,
    )

    assert ensure_calls == [("proj.raw", "EU")]
    assert result.source_run_id == "run-321"
    assert result.premises_links == 3
    assert result.company_rows_upserted == 2
    assert result.signal_rows_upserted == 15
    assert profile_calls == ["01234567", "09999999"]

    assert len(client.insert_calls) == 2
    companies_insert = client.insert_calls[0]
    signals_insert = client.insert_calls[1]
    assert companies_insert.table == "proj.raw.pubs_companies_staging_run_321"
    assert signals_insert.table == "proj.raw.pubs_signals_company_staging_run_321"

    companies_by_number = {row["company_number"]: row for row in companies_insert.rows}
    assert companies_by_number["01234567"]["status"] == "active"
    assert companies_by_number["01234567"]["registered_address"] == "10 Whitehall, London, SW1A 1AA"
    assert companies_by_number["01234567"]["sic_codes"] == ["56302", "47110"]
    assert companies_by_number["09999999"]["status"] == "dissolved"

    signals_by_key = {
        (row["premises_id"], row["signal_type"]): row
        for row in signals_insert.rows
    }
    assert signals_by_key[("prem-1", "company_status")]["signal_value"] == "active"
    assert signals_by_key[("prem-1", "company_accounts_overdue")]["signal_value"] == "true"
    assert signals_by_key[("prem-1", "company_confirmation_overdue")]["signal_value"] == "false"
    assert signals_by_key[("prem-1", "company_sic_pubs")]["signal_value"] == "true"
    assert signals_by_key[("prem-3", "company_status")]["signal_value"] == "dissolved"
    assert signals_by_key[("prem-3", "company_has_charges")]["signal_value"] == "true"
    assert signals_by_key[("prem-3", "company_sic_pubs")]["signal_value"] == "false"

    all_queries = "\n\n".join(call.query for call in client.query_calls)
    assert (
        "ALTER TABLE `proj.raw.pubs_companies` "
        "ADD COLUMN IF NOT EXISTS company_payload JSON" in all_queries
    )
    assert "CREATE TABLE `proj.raw.pubs_companies_staging_run_321`" in all_queries
    assert "MERGE `proj.raw.pubs_companies` AS target" in all_queries
    assert "ON target.company_number = source.company_number" in all_queries
    assert "DROP TABLE IF EXISTS `proj.raw.pubs_companies_staging_run_321`" in all_queries
    assert "CREATE TABLE `proj.raw.pubs_signals_company_staging_run_321`" in all_queries
    assert "MERGE `proj.raw.pubs_signals` AS target" in all_queries
    assert "AND target.source = source.source" in all_queries
    assert "AND target.source_id = source.source_id" in all_queries
    assert "AND target.signal_type = source.signal_type" in all_queries
    assert "DROP TABLE IF EXISTS `proj.raw.pubs_signals_company_staging_run_321`" in all_queries
    assert {call.location for call in client.query_calls} == {"EU"}


def test_enrich_companies_drops_signal_staging_on_insert_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(enrich_companies, "ensure_pubs_tables", lambda *_args, **_kwargs: None)
    client = _FakeBigQueryClient(
        query_rows_by_pattern={
            "FROM `proj.raw.pubs_premises_company_links`": [
                {"premises_id": "prem-1", "company_number": "01234567"},
            ]
        },
        insert_errors_by_table={
            "proj.raw.pubs_signals_company_staging_run_fail": [
                {"index": 0, "errors": ["invalid row"]},
            ]
        },
    )

    with pytest.raises(RuntimeError, match="BigQuery staging insert failed"):
        enrich_companies.enrich_companies(
            client=client,
            dataset_id="proj.raw",
            bq_location="EU",
            source_run_id="run-fail",
            observed_at=datetime(2026, 2, 24, 18, 30, tzinfo=timezone.utc),
            get_company_profile_fn=lambda _company_number: {
                "company_number": "01234567",
                "company_name": "KINGS ARMS PUB LTD",
                "company_status": "active",
                "accounts": {"overdue": False},
                "confirmation_statement": {"overdue": False},
                "has_charges": False,
                "sic_codes": ["56302"],
            },
        )

    assert any(
        "DROP TABLE IF EXISTS `proj.raw.pubs_companies_staging_run_fail`" in call.query
        for call in client.query_calls
    )
    assert any(
        "DROP TABLE IF EXISTS `proj.raw.pubs_signals_company_staging_run_fail`" in call.query
        for call in client.query_calls
    )
