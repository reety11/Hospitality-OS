from __future__ import annotations

from hospo_os.storage.bq import BqField, BqTable, create_table_ddl, merge_statement

ONBOARDING_TABLES: dict[str, BqTable] = {
    "onboarding_runs": BqTable(
        name="onboarding_runs",
        fields=(
            BqField("tenant_id", "STRING"),
            BqField("onboarding_run_id", "STRING"),
            BqField("status", "STRING"),
            BqField("started_at", "TIMESTAMP"),
            BqField("updated_at", "TIMESTAMP"),
            BqField("steps_json", "JSON"),
            BqField("created_by_user_id", "STRING"),
        ),
        primary_key=("tenant_id", "onboarding_run_id"),
    ),
    "onboarding_invites": BqTable(
        name="onboarding_invites",
        fields=(
            BqField("tenant_id", "STRING"),
            BqField("invite_token", "STRING"),
            BqField("status", "STRING"),
            BqField("created_at", "TIMESTAMP"),
            BqField("expires_at", "TIMESTAMP"),
            BqField("site_ids", "JSON"),
            BqField("roles", "JSON"),
            BqField("created_by_user_id", "STRING"),
            BqField("display_name_hint", "STRING"),
            BqField("claimed_by_telegram_user_id", "STRING"),
            BqField("claimed_at", "TIMESTAMP"),
            BqField("revoked_at", "TIMESTAMP"),
            BqField("revoked_by_user_id", "STRING"),
        ),
        primary_key=("tenant_id", "invite_token"),
    ),
    "onboarding_connector_status": BqTable(
        name="onboarding_connector_status",
        fields=(
            BqField("tenant_id", "STRING"),
            BqField("connector_name", "STRING"),
            BqField("external_account_id", "STRING"),
            BqField("status", "STRING"),
            BqField("last_success_at", "TIMESTAMP"),
            BqField("last_checked_at", "TIMESTAMP"),
            BqField("failure_reason", "STRING"),
            BqField("secret_ref", "STRING"),
        ),
        primary_key=("tenant_id", "connector_name", "external_account_id"),
    ),
    "onboarding_gate_runs": BqTable(
        name="onboarding_gate_runs",
        fields=(
            BqField("tenant_id", "STRING"),
            BqField("gate_run_id", "STRING"),
            BqField("onboarding_run_id", "STRING"),
            BqField("started_at", "TIMESTAMP"),
            BqField("completed_at", "TIMESTAMP"),
            BqField("status", "STRING"),
            BqField("report_json", "JSON"),
        ),
        primary_key=("tenant_id", "gate_run_id"),
    ),
    "onboarding_clarification_requests": BqTable(
        name="onboarding_clarification_requests",
        fields=(
            BqField("tenant_id", "STRING"),
            BqField("clarification_id", "STRING"),
            BqField("status", "STRING"),
            BqField("question", "STRING"),
            BqField("asked_to_user_id", "STRING"),
            BqField("asked_at", "TIMESTAMP"),
            BqField("evidence_json", "JSON"),
            BqField("resolution_json", "JSON"),
        ),
        primary_key=("tenant_id", "clarification_id"),
    ),
}


def onboarding_table_ddls(dataset: str) -> dict[str, str]:
    return {name: create_table_ddl(table, dataset) for name, table in ONBOARDING_TABLES.items()}


def onboarding_merge_statements(dataset: str) -> dict[str, str]:
    return {name: merge_statement(table, dataset) for name, table in ONBOARDING_TABLES.items()}
