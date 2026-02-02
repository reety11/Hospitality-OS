from __future__ import annotations

from hospo_os.storage.bq import BqField, BqTable, create_table_ddl, merge_statement

ONBOARDING_CONNECTOR_STATUS_TABLE = BqTable(
    name="onboarding_connector_status",
    fields=(
        BqField("tenant_id", "STRING"),
        BqField("connector_name", "STRING"),
        BqField("site_id", "STRING"),
        BqField("external_account_id", "STRING"),
        BqField("status", "STRING"),
        BqField("last_checked_at", "TIMESTAMP"),
        BqField("last_success_at", "TIMESTAMP"),
        BqField("failure_reason", "STRING"),
        BqField("secret_ref", "STRING"),
        BqField("metadata", "JSON"),
        BqField("created_at", "TIMESTAMP"),
        BqField("updated_at", "TIMESTAMP"),
    ),
    primary_key=("tenant_id", "connector_name", "external_account_id"),
    partition="DATE(updated_at)",
    cluster=("connector_name", "site_id"),
)

CONNECTOR_RUNS_TABLE = BqTable(
    name="connector_runs",
    fields=(
        BqField("tenant_id", "STRING"),
        BqField("connector_name", "STRING"),
        BqField("run_id", "STRING"),
        BqField("run_type", "STRING"),
        BqField("started_at", "TIMESTAMP"),
        BqField("finished_at", "TIMESTAMP"),
        BqField("status", "STRING"),
        BqField("error_summary", "STRING"),
        BqField("raw_gcs_prefix", "STRING"),
        BqField("metrics", "JSON"),
    ),
    primary_key=("tenant_id", "connector_name", "run_id"),
    partition="DATE(started_at)",
    cluster=("connector_name", "run_type"),
)

CONNECTOR_CURSORS_TABLE = BqTable(
    name="connector_cursors",
    fields=(
        BqField("tenant_id", "STRING"),
        BqField("connector_name", "STRING"),
        BqField("site_id", "STRING"),
        BqField("entity_name", "STRING"),
        BqField("cursor_type", "STRING"),
        BqField("cursor_value", "STRING"),
        BqField("updated_at", "TIMESTAMP"),
    ),
    primary_key=("tenant_id", "connector_name", "site_id", "entity_name"),
    partition="DATE(updated_at)",
    cluster=("connector_name", "site_id", "entity_name"),
)

SHARED_CONNECTOR_TABLES: dict[str, BqTable] = {
    "onboarding_connector_status": ONBOARDING_CONNECTOR_STATUS_TABLE,
    "connector_runs": CONNECTOR_RUNS_TABLE,
    "connector_cursors": CONNECTOR_CURSORS_TABLE,
}


def shared_connector_table_ddls(dataset: str) -> dict[str, str]:
    return {
        name: create_table_ddl(table, dataset) for name, table in SHARED_CONNECTOR_TABLES.items()
    }


def shared_connector_merge_statements(dataset: str) -> dict[str, str]:
    return {
        name: merge_statement(table, dataset) for name, table in SHARED_CONNECTOR_TABLES.items()
    }


__all__ = [
    "CONNECTOR_CURSORS_TABLE",
    "CONNECTOR_RUNS_TABLE",
    "ONBOARDING_CONNECTOR_STATUS_TABLE",
    "SHARED_CONNECTOR_TABLES",
    "shared_connector_merge_statements",
    "shared_connector_table_ddls",
]
