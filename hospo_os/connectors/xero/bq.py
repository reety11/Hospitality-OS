from __future__ import annotations

from hospo_os.storage.bq import BqField, BqTable, create_table_ddl, merge_statement

RAW_XERO_RUNS_TABLE = BqTable(
    name="raw_xero_runs",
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

RAW_XERO_CONTACTS_INDEX_TABLE = BqTable(
    name="raw_xero_contacts_index",
    fields=(
        BqField("tenant_id", "STRING"),
        BqField("xero_contact_id", "STRING"),
        BqField("updated_at", "TIMESTAMP"),
        BqField("is_supplier", "BOOL"),
        BqField("is_customer", "BOOL"),
        BqField("name", "STRING"),
        BqField("email", "STRING"),
        BqField("phone", "STRING"),
        BqField("raw_gcs_uri", "STRING"),
        BqField("idempotency_key", "STRING"),
    ),
    primary_key=("tenant_id", "idempotency_key"),
    partition="DATE(updated_at)",
    cluster=("xero_contact_id",),
)

RAW_XERO_BILLS_INDEX_TABLE = BqTable(
    name="raw_xero_bills_index",
    fields=(
        BqField("tenant_id", "STRING"),
        BqField("xero_bill_id", "STRING"),
        BqField("site_id", "STRING"),
        BqField("updated_at", "TIMESTAMP"),
        BqField("bill_status", "STRING"),
        BqField("bill_date", "DATE"),
        BqField("due_date", "DATE"),
        BqField("contact_id", "STRING"),
        BqField("currency", "STRING"),
        BqField("total", "NUMERIC"),
        BqField("amount_due", "NUMERIC"),
        BqField("raw_gcs_uri", "STRING"),
        BqField("idempotency_key", "STRING"),
    ),
    primary_key=("tenant_id", "idempotency_key"),
    partition="bill_date",
    cluster=("xero_bill_id", "contact_id"),
)

RAW_XERO_LEDGER_SNAPSHOTS_INDEX_TABLE = BqTable(
    name="raw_xero_ledger_snapshots_index",
    fields=(
        BqField("tenant_id", "STRING"),
        BqField("snapshot_id", "STRING"),
        BqField("snapshot_type", "STRING"),
        BqField("period_start", "DATE"),
        BqField("period_end", "DATE"),
        BqField("as_of", "TIMESTAMP"),
        BqField("raw_gcs_uri", "STRING"),
        BqField("idempotency_key", "STRING"),
    ),
    primary_key=("tenant_id", "idempotency_key"),
    partition="DATE(as_of)",
    cluster=("snapshot_type", "period_end"),
)

RAW_XERO_VAT_INDEX_TABLE = BqTable(
    name="raw_xero_vat_index",
    fields=(
        BqField("tenant_id", "STRING"),
        BqField("vat_period_id", "STRING"),
        BqField("as_of", "TIMESTAMP"),
        BqField("raw_gcs_uri", "STRING"),
        BqField("idempotency_key", "STRING"),
    ),
    primary_key=("tenant_id", "idempotency_key"),
    partition="DATE(as_of)",
    cluster=("vat_period_id",),
)

XERO_BILLS_TABLE = BqTable(
    name="xero_bills",
    fields=(
        BqField("tenant_id", "STRING"),
        BqField("xero_bill_id", "STRING"),
        BqField("site_id", "STRING"),
        BqField("updated_at", "TIMESTAMP"),
        BqField("status", "STRING"),
        BqField("bill_date", "DATE"),
        BqField("due_date", "DATE"),
        BqField("contact_id", "STRING"),
        BqField("contact_name", "STRING"),
        BqField("currency", "STRING"),
        BqField("total", "NUMERIC"),
        BqField("amount_due", "NUMERIC"),
        BqField("raw_gcs_uri", "STRING"),
        BqField("source_system", "STRING"),
        BqField("source_record_id", "STRING"),
    ),
    primary_key=("tenant_id", "xero_bill_id"),
    partition="bill_date",
    cluster=("xero_bill_id", "contact_id"),
)

XERO_BILL_LINES_TABLE = BqTable(
    name="xero_bill_lines",
    fields=(
        BqField("tenant_id", "STRING"),
        BqField("xero_bill_id", "STRING"),
        BqField("line_id", "STRING"),
        BqField("site_id", "STRING"),
        BqField("description", "STRING"),
        BqField("quantity", "NUMERIC"),
        BqField("unit_amount", "NUMERIC"),
        BqField("account_code", "STRING"),
        BqField("tax_type", "STRING"),
        BqField("line_amount", "NUMERIC"),
        BqField("raw_gcs_uri", "STRING"),
        BqField("source_system", "STRING"),
        BqField("source_record_id", "STRING"),
    ),
    primary_key=("tenant_id", "xero_bill_id", "line_id"),
    cluster=("xero_bill_id",),
)

XERO_CONNECTOR_TABLES: dict[str, BqTable] = {
    "raw_xero_runs": RAW_XERO_RUNS_TABLE,
    "raw_xero_contacts_index": RAW_XERO_CONTACTS_INDEX_TABLE,
    "raw_xero_bills_index": RAW_XERO_BILLS_INDEX_TABLE,
    "raw_xero_ledger_snapshots_index": RAW_XERO_LEDGER_SNAPSHOTS_INDEX_TABLE,
    "raw_xero_vat_index": RAW_XERO_VAT_INDEX_TABLE,
    "xero_bills": XERO_BILLS_TABLE,
    "xero_bill_lines": XERO_BILL_LINES_TABLE,
}


def xero_connector_table_ddls(dataset: str) -> dict[str, str]:
    return {name: create_table_ddl(table, dataset) for name, table in XERO_CONNECTOR_TABLES.items()}


def xero_connector_merge_statements(dataset: str) -> dict[str, str]:
    return {name: merge_statement(table, dataset) for name, table in XERO_CONNECTOR_TABLES.items()}


__all__ = [
    "RAW_XERO_BILLS_INDEX_TABLE",
    "RAW_XERO_CONTACTS_INDEX_TABLE",
    "RAW_XERO_LEDGER_SNAPSHOTS_INDEX_TABLE",
    "RAW_XERO_RUNS_TABLE",
    "RAW_XERO_VAT_INDEX_TABLE",
    "XERO_BILL_LINES_TABLE",
    "XERO_BILLS_TABLE",
    "XERO_CONNECTOR_TABLES",
    "xero_connector_merge_statements",
    "xero_connector_table_ddls",
]
