from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

from hospo_os.storage import BigQueryAdapter, InMemoryBqClient
from hospo_os.virtual_controller.covers_sales_ingest import (
    CoversSalesIngestService,
    CsvPosDailyConnector,
    CsvReservationsDailyConnector,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "virtual_controller"
POS_CSV = FIXTURES_DIR / "pos_sales_daily.csv"
RESERVATIONS_CSV = FIXTURES_DIR / "reservations_covers_daily.csv"


def _params_by_date(queries):
    params = {}
    for record in queries:
        row = {param.name: param.value for param in record.parameters}
        service_date = row.get("service_date")
        if service_date is not None:
            params[service_date] = row
    return params


def test_sales_daily_ingest_from_pos_csv_connector() -> None:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    service = CoversSalesIngestService(bq=bq)
    connector = CsvPosDailyConnector(POS_CSV)

    now = datetime(2026, 2, 1, tzinfo=timezone.utc)
    outcomes = service.ingest_sales_daily(
        tenant_id="tenant-1",
        site_id="site-1",
        connector=connector,
        now=now,
    )

    assert len(outcomes) == 3
    assert {outcome.service_date for outcome in outcomes} == {
        date(2026, 1, 1),
        date(2026, 1, 2),
        date(2026, 1, 3),
    }

    assert all("sales_daily" in record.sql for record in bq_client.queries)
    params_by_date = _params_by_date(bq_client.queries)
    assert params_by_date[date(2026, 1, 1)]["net_sales_gbp"] == 1250.50
    assert params_by_date[date(2026, 1, 1)]["source_system"] == "toast"
    assert params_by_date[date(2026, 1, 2)]["net_sales_gbp"] == 900.00


def test_covers_daily_ingest_prefers_reservations_then_fallback() -> None:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    service = CoversSalesIngestService(bq=bq)
    pos_connector = CsvPosDailyConnector(POS_CSV)
    reservations_connector = CsvReservationsDailyConnector(RESERVATIONS_CSV)

    now = datetime(2026, 2, 1, tzinfo=timezone.utc)
    outcomes = service.ingest_covers_daily(
        tenant_id="tenant-1",
        site_id="site-1",
        reservations_connector=reservations_connector,
        pos_connector=pos_connector,
        site_config={"covers_source_priority": ["reservations", "pos"]},
        now=now,
    )

    outcomes_by_date = {outcome.service_date: outcome for outcome in outcomes}
    assert outcomes_by_date[date(2026, 1, 1)].source == "reservations"
    assert outcomes_by_date[date(2026, 1, 3)].source == "pos"

    assert all("covers_daily" in record.sql for record in bq_client.queries)
    params_by_date = _params_by_date(bq_client.queries)
    assert params_by_date[date(2026, 1, 1)]["covers"] == 90
    assert params_by_date[date(2026, 1, 1)]["source_system"] == "opentable"
    assert params_by_date[date(2026, 1, 3)]["covers"] == 50
    assert params_by_date[date(2026, 1, 3)]["source_system"] == "toast"


def test_covers_daily_ingest_respects_config_priority() -> None:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    service = CoversSalesIngestService(bq=bq)
    pos_connector = CsvPosDailyConnector(POS_CSV)
    reservations_connector = CsvReservationsDailyConnector(RESERVATIONS_CSV)

    now = datetime(2026, 2, 1, tzinfo=timezone.utc)
    outcomes = service.ingest_covers_daily(
        tenant_id="tenant-1",
        site_id="site-1",
        reservations_connector=reservations_connector,
        pos_connector=pos_connector,
        site_config={"covers_source_priority": ["pos", "reservations"]},
        now=now,
    )

    outcomes_by_date = {outcome.service_date: outcome for outcome in outcomes}
    assert outcomes_by_date[date(2026, 1, 1)].source == "pos"

    params_by_date = _params_by_date(bq_client.queries)
    assert params_by_date[date(2026, 1, 1)]["covers"] == 100
    assert params_by_date[date(2026, 1, 1)]["source_system"] == "toast"
