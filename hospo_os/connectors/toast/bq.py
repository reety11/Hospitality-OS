from __future__ import annotations

from hospo_os.storage.bq import BqField, BqTable, create_table_ddl, merge_statement

RAW_TOAST_RUNS_TABLE = BqTable(
    name="raw_toast_runs",
    fields=(
        BqField("tenant_id", "STRING"),
        BqField("run_id", "STRING"),
        BqField("started_at", "TIMESTAMP"),
        BqField("finished_at", "TIMESTAMP"),
        BqField("status", "STRING"),
        BqField("error_summary", "STRING"),
        BqField("raw_gcs_prefix", "STRING"),
        BqField("metrics", "JSON"),
    ),
    primary_key=("tenant_id", "run_id"),
    partition="DATE(started_at)",
    cluster=("status",),
)

RAW_TOAST_CHECKS_INDEX_TABLE = BqTable(
    name="raw_toast_checks_index",
    fields=(
        BqField("tenant_id", "STRING"),
        BqField("site_id", "STRING"),
        BqField("toast_check_id", "STRING"),
        BqField("updated_at", "TIMESTAMP"),
        BqField("opened_at", "TIMESTAMP"),
        BqField("closed_at", "TIMESTAMP"),
        BqField("business_date", "DATE"),
        BqField("guest_count", "INT64"),
        BqField("net_sales", "NUMERIC"),
        BqField("gross_sales", "NUMERIC"),
        BqField("tips", "NUMERIC"),
        BqField("refunds", "NUMERIC"),
        BqField("raw_gcs_uri", "STRING"),
        BqField("idempotency_key", "STRING"),
    ),
    primary_key=("tenant_id", "idempotency_key"),
    partition="COALESCE(business_date, DATE(closed_at))",
    cluster=("site_id", "toast_check_id"),
)

SALES_BY_DAYPART_TABLE = BqTable(
    name="sales_by_daypart",
    fields=(
        BqField("tenant_id", "STRING"),
        BqField("site_id", "STRING"),
        BqField("service_date", "DATE"),
        BqField("daypart", "STRING"),
        BqField("net_sales_gbp", "NUMERIC"),
        BqField("covers", "INT64"),
        BqField("as_of", "TIMESTAMP"),
        BqField("source_system", "STRING"),
        BqField("source_record_id", "STRING"),
        BqField("raw_gcs_uri", "STRING"),
        BqField("computed_at", "TIMESTAMP"),
    ),
    primary_key=("tenant_id", "site_id", "service_date", "daypart"),
    partition="service_date",
    cluster=("site_id", "daypart"),
)

LABOUR_HOURS_DAILY_TABLE = BqTable(
    name="labour_hours_daily",
    fields=(
        BqField("tenant_id", "STRING"),
        BqField("site_id", "STRING"),
        BqField("service_date", "DATE"),
        BqField("total_hours", "NUMERIC"),
        BqField("as_of", "TIMESTAMP"),
        BqField("source_system", "STRING"),
        BqField("source_record_id", "STRING"),
        BqField("raw_gcs_uri", "STRING"),
        BqField("computed_at", "TIMESTAMP"),
    ),
    primary_key=("tenant_id", "site_id", "service_date"),
    partition="service_date",
    cluster=("site_id",),
)

TOAST_CONNECTOR_TABLES: dict[str, BqTable] = {
    "raw_toast_runs": RAW_TOAST_RUNS_TABLE,
    "raw_toast_checks_index": RAW_TOAST_CHECKS_INDEX_TABLE,
    "sales_by_daypart": SALES_BY_DAYPART_TABLE,
    "labour_hours_daily": LABOUR_HOURS_DAILY_TABLE,
}


def toast_connector_table_ddls(dataset: str) -> dict[str, str]:
    return {name: create_table_ddl(table, dataset) for name, table in TOAST_CONNECTOR_TABLES.items()}


def toast_connector_merge_statements(dataset: str) -> dict[str, str]:
    return {name: merge_statement(table, dataset) for name, table in TOAST_CONNECTOR_TABLES.items()}


__all__ = [
    "LABOUR_HOURS_DAILY_TABLE",
    "RAW_TOAST_CHECKS_INDEX_TABLE",
    "RAW_TOAST_RUNS_TABLE",
    "SALES_BY_DAYPART_TABLE",
    "TOAST_CONNECTOR_TABLES",
    "toast_connector_merge_statements",
    "toast_connector_table_ddls",
]
