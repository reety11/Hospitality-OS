from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import date, datetime, timezone
from datetime import timedelta
from pathlib import Path
from typing import Any

from ingest.bq import BigQueryHelper, ensure_raw_tables, read_bq_env
from ingest.providers.opentable import OpenTableFixtureConnector
from ingest.providers.toast import ToastFixtureConnector


@dataclass(frozen=True)
class SeedRecord:
    table_id: str
    row: dict[str, Any]


def _utc_now() -> datetime:
    return datetime.now(tz=timezone.utc)


def _load_toast_fixture_rows(*, site_id: str, ingestion_date: date) -> list[SeedRecord]:
    connector = ToastFixtureConnector()
    records = connector.fetch_sales(
        site_id=site_id,
        start_date=ingestion_date,
        end_date=ingestion_date,
        state=None,
    ).records

    ingested_at = _utc_now().isoformat()
    seed_records: list[SeedRecord] = []

    for record in records:
        check_payload = dict(record)
        seed_records.append(
            SeedRecord(
                table_id="toast_checks",
                row={
                    "ingestion_date": ingestion_date.isoformat(),
                    "ingested_at": ingested_at,
                    "site_id": site_id,
                    "provider": "toast",
                    "payload": check_payload,
                },
            )
        )

        line_items = check_payload.get("line_items")
        if isinstance(line_items, list):
            for line_item in line_items:
                seed_records.append(
                    SeedRecord(
                        table_id="toast_line_items",
                        row={
                            "ingestion_date": ingestion_date.isoformat(),
                            "ingested_at": ingested_at,
                            "site_id": site_id,
                            "provider": "toast",
                            "payload": line_item,
                        },
                    )
                )

    return seed_records


def _load_opentable_fixture_rows(*, site_id: str, ingestion_date: date) -> list[SeedRecord]:
    connector = OpenTableFixtureConnector()
    records = connector.fetch_reservations(
        site_id=site_id,
        start_date=ingestion_date,
        end_date=ingestion_date,
        state=None,
    ).records

    ingested_at = _utc_now().isoformat()
    seed_records: list[SeedRecord] = []
    for record in records:
        reservation_payload = dict(record)
        seed_records.append(
            SeedRecord(
                table_id="opentable_reservations",
                row={
                    "ingestion_date": ingestion_date.isoformat(),
                    "ingested_at": ingested_at,
                    "site_id": site_id,
                    "provider": "opentable",
                    "payload": reservation_payload,
                },
            )
        )

    return seed_records


def _ensure_env_for_seed() -> None:
    missing = [key for key in ("BQ_PROJECT", "BQ_DATASET") if not os.environ.get(key)]
    if missing:
        joined = ", ".join(missing)
        raise SystemExit(
            f"Missing required env vars for seeding: {joined}. "
            "Set these to your dev BigQuery project and dataset."
        )


def seed_demo_data(
    *,
    provider: str,
    site_id: str,
    start_date: date,
    end_date: date,
    dry_run: bool = False,
) -> None:
    if provider not in ("toast", "opentable"):
        raise SystemExit("seed currently supports provider=toast|opentable only")

    if end_date < start_date:
        raise SystemExit("end_date must be on/after start_date")

    all_seed_records: list[SeedRecord] = []
    current = start_date
    while current <= end_date:
        if provider == "toast":
            all_seed_records.extend(_load_toast_fixture_rows(site_id=site_id, ingestion_date=current))
        elif provider == "opentable":
            all_seed_records.extend(_load_opentable_fixture_rows(site_id=site_id, ingestion_date=current))
        current = current + timedelta(days=1)

    if dry_run:
        for seed_record in all_seed_records:
            print(json.dumps({"table": seed_record.table_id, "row": seed_record.row}, default=str))
        print(f"dry-run complete: planned_rows={len(all_seed_records)}")
        return

    _ensure_env_for_seed()
    env = read_bq_env()

    # Lazy import so unit tests don't require GCP deps.
    try:
        from google.cloud import bigquery  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise SystemExit(
            "google-cloud-bigquery is required for seeding. "
            "Install it in your environment before running make seed-demo-data."
        ) from exc

    client: Any = bigquery.Client(project=env.project_id)
    helper = BigQueryHelper(client=client, env=env)
    ensure_raw_tables(helper)

    rows_by_table: dict[str, list[dict[str, Any]]] = {}
    for seed_record in all_seed_records:
        rows_by_table.setdefault(seed_record.table_id, []).append(seed_record.row)

    for table_id, rows in rows_by_table.items():
        table_ref = helper.table_ref(table_id)
        errors = client.insert_rows_json(table_ref, rows)
        if errors:
            raise SystemExit(f"BigQuery insert failed for {table_id}: {errors}")

    print(
        "seed complete",
        f"provider={provider}",
        f"site_id={site_id}",
        f"start_date={start_date.isoformat()}",
        f"end_date={end_date.isoformat()}",
        f"rows={len(all_seed_records)}",
    )


def fixtures_root() -> Path:  # pragma: no cover
    return Path(__file__).resolve().parents[2] / "fixtures"
