from __future__ import annotations

from datetime import datetime, timezone

from hospo_os.storage import BigQueryAdapter, InMemoryBqClient
from hospo_os.virtual_controller.controller_packs import (
    ControllerPackJob,
    InMemoryControllerPackStore,
)


def test_daily_flash_pack_runs_queries_and_saves() -> None:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    store = InMemoryControllerPackStore()
    job = ControllerPackJob(
        bq=bq,
        store=store,
        dashboard_base_url="https://hospo-os.local/dashboard",
    )

    bq_client.push_query_results(
        [
            {
                "invoice_count": 2,
                "gross_total_gbp": 520.0,
                "invoices": [
                    {
                        "invoice_id": "inv-1",
                        "supplier_key": "gourmet_supply",
                        "invoice_number": "INV-001",
                        "invoice_date": "2026-02-01",
                        "gross_total_gbp": 320.0,
                        "evidence_gcs_uri": "gs://bucket/invoice.pdf",
                    }
                ],
            }
        ]
    )
    bq_client.push_query_results(
        [
            {
                "open_count": 3,
                "p0_count": 1,
                "p1_count": 1,
                "p2_count": 1,
                "p3_count": 0,
                "tasks": [
                    {
                        "task_id": "task-1",
                        "title": "Review invoice",
                        "summary": "Check totals",
                        "severity": "P1",
                        "status": "open",
                        "created_at": "2026-02-01T11:00:00Z",
                    }
                ],
            }
        ]
    )
    bq_client.push_query_results(
        [
            {
                "alert_count": 1,
                "alerts": [
                    {
                        "alert_id": "alert-1",
                        "title": "VAT risk",
                        "summary": "Due soon",
                        "severity": "P0",
                        "created_at": "2026-02-01T12:00:00Z",
                    }
                ],
            }
        ]
    )
    bq_client.push_query_results(
        [
            {
                "vat_period_id": "vat-2026-q1",
                "period_start": "2026-01-01",
                "period_end": "2026-03-31",
                "due_date": "2026-02-10",
                "scheme": "standard",
                "status": "open",
                "net_vat_position_gbp": 2100.5,
                "as_of": "2026-02-01T09:00:00Z",
            }
        ]
    )

    outcome = job.run_daily(
        tenant_id="tenant-1",
        site_id=None,
        now=datetime(2026, 2, 2, tzinfo=timezone.utc),
    )

    assert outcome.status == "stored"
    pack = store.get_pack(
        tenant_id="tenant-1",
        site_id=None,
        pack_type="daily_flash",
        pack_date=outcome.pack_date,
    )
    assert pack is not None
    assert "Data updated as of:" in pack.summary_text
    assert "View pack:" in pack.summary_text
    assert "virtual-controller/packs" in pack.summary_text
    assert pack.sections["vat"]["due_date"] == "2026-02-10"

    sql_blob = " ".join(record.sql for record in bq_client.queries)
    assert "invoice_headers" in sql_blob
    assert "tasks" in sql_blob
    assert "alerts" in sql_blob
    assert "vat_periods" in sql_blob
    assert "vat_snapshots" in sql_blob
    assert "agent_runs" in sql_blob


def test_weekly_pack_runs_invoice_coverage_summary() -> None:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    store = InMemoryControllerPackStore()
    job = ControllerPackJob(bq=bq, store=store, dashboard_base_url=None)

    bq_client.push_query_results(
        [
            {
                "alert_count": 2,
                "alerts": [
                    {
                        "alert_id": "alert-2",
                        "title": "Cleaning supplies spike",
                        "summary": "Up 40%",
                        "severity": "P2",
                        "created_at": "2026-02-01T12:00:00Z",
                        "evidence_bundle_json": {},
                    }
                ],
            }
        ]
    )
    bq_client.push_query_results(
        [
            {
                "task_count": 1,
                "tasks": [
                    {
                        "task_id": "task-2",
                        "title": "Recurring charge",
                        "summary": "New subscription",
                        "severity": "P1",
                        "status": "open",
                        "created_at": "2026-02-01T09:00:00Z",
                        "evidence_bundle_json": {},
                    }
                ],
            }
        ]
    )
    bq_client.push_query_results(
        [
            {
                "alert_count": 1,
                "alerts": [
                    {
                        "alert_id": "alert-3",
                        "title": "Owner notify",
                        "summary": "Run-rate impact",
                        "severity": "P1",
                        "created_at": "2026-02-01T10:00:00Z",
                        "evidence_bundle_json": {},
                    }
                ],
            }
        ]
    )
    bq_client.push_query_results(
        [
            {
                "expected_count": 10,
                "missing_count": 2,
                "coverage_ratio": 0.8,
                "missing_suppliers": ["supply-co"],
            }
        ]
    )

    outcome = job.run_weekly(
        tenant_id="tenant-1",
        site_id=None,
        now=datetime(2026, 2, 2, tzinfo=timezone.utc),
    )

    pack = store.get_pack(
        tenant_id="tenant-1",
        site_id=None,
        pack_type="weekly_pack",
        pack_date=outcome.pack_date,
    )
    assert pack is not None
    coverage = pack.sections["invoice_coverage"]
    assert coverage["expected_count"] == 10
    assert coverage["missing_count"] == 2

    sql_blob = " ".join(record.sql for record in bq_client.queries)
    assert "invoice_headers" in sql_blob
    assert "overhead.anomaly" in sql_blob
    assert "recurring_charge.new_or_changed" in sql_blob
    assert "recurring_charge.owner_notify" in sql_blob


def test_month_end_pack_builds_narrative() -> None:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    store = InMemoryControllerPackStore()
    job = ControllerPackJob(bq=bq, store=store, dashboard_base_url=None)

    bq_client.push_query_results(
        [
            {
                "invoice_count": 20,
                "net_total_gbp": 12000.0,
                "vat_total_gbp": 2400.0,
                "gross_total_gbp": 14400.0,
                "credit_note_count": 1,
                "top_suppliers": [{"supplier_key": "big-supplier", "gross_total_gbp": 6000.0}],
            }
        ]
    )
    bq_client.push_query_results(
        [
            {
                "alert_count": 1,
                "alerts": [
                    {
                        "alert_id": "alert-4",
                        "alert_type": "overhead.anomaly",
                        "severity": "P1",
                        "title": "Utilities jump",
                        "summary": "Up 30%",
                        "created_at": "2026-01-20T12:00:00Z",
                        "evidence_bundle_json": {},
                        "impact_gbp": 450.0,
                    }
                ],
            }
        ]
    )

    outcome = job.run_month_end(
        tenant_id="tenant-1",
        site_id=None,
        now=datetime(2026, 2, 2, tzinfo=timezone.utc),
    )

    pack = store.get_pack(
        tenant_id="tenant-1",
        site_id=None,
        pack_type="month_end_pack",
        pack_date=outcome.pack_date,
    )
    assert pack is not None
    narrative = pack.sections["narrative"]["text"]
    assert "January 2026" in narrative
    assert "Utilities jump" in narrative


def test_daily_flash_is_idempotent() -> None:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    store = InMemoryControllerPackStore()
    job = ControllerPackJob(bq=bq, store=store, dashboard_base_url=None)

    bq_client.push_query_results([{"invoice_count": 0, "gross_total_gbp": 0, "invoices": []}])
    bq_client.push_query_results(
        [{"open_count": 0, "p0_count": 0, "p1_count": 0, "p2_count": 0, "p3_count": 0, "tasks": []}]
    )
    bq_client.push_query_results([{"alert_count": 0, "alerts": []}])
    bq_client.push_query_results([{}])

    now = datetime(2026, 2, 2, tzinfo=timezone.utc)
    first = job.run_daily(tenant_id="tenant-1", site_id=None, now=now)
    query_count = len(bq_client.queries)
    second = job.run_daily(tenant_id="tenant-1", site_id=None, now=now)

    assert first.status == "stored"
    assert second.status == "duplicate"
    assert len(bq_client.queries) == query_count
