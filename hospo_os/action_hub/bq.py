from __future__ import annotations

from hospo_os.storage.bq import BqField, BqTable, add_columns_ddls, create_table_ddl

ACTION_HUB_TABLES: dict[str, BqTable] = {
    "ah_source_messages": BqTable(
        name="ah_source_messages",
        fields=(
            BqField("tenant_id", "STRING"),
            BqField("site_id", "STRING"),
            BqField("provider", "STRING"),
            BqField("provider_message_id", "STRING"),
            BqField("message_kind", "STRING"),
            BqField("chat_id", "STRING"),
            BqField("from_id", "STRING"),
            BqField("thread_id", "STRING"),
            BqField("reply_to_provider_message_id", "STRING"),
            BqField("received_at", "TIMESTAMP"),
            BqField("message_text", "STRING"),
            BqField("media_count", "INT64"),
            BqField("raw_gcs_uri", "STRING"),
        ),
        primary_key=("tenant_id", "provider", "provider_message_id"),
        partition="DATE(received_at)",
        cluster=("site_id", "chat_id", "provider"),
    ),
    "ah_task_drafts": BqTable(
        name="ah_task_drafts",
        fields=(
            BqField("tenant_id", "STRING"),
            BqField("draft_id", "STRING"),
            BqField("site_id", "STRING"),
            BqField("created_by_provider", "STRING"),
            BqField("created_by_provider_user_id", "STRING"),
            BqField("source_type", "STRING"),
            BqField("source_record_id", "STRING"),
            BqField("draft_task_json", "JSON"),
            BqField("status", "STRING"),
            BqField("created_at", "TIMESTAMP"),
            BqField("expires_at", "TIMESTAMP"),
        ),
        primary_key=("tenant_id", "draft_id"),
        partition="DATE(expires_at)",
        cluster=("status", "site_id"),
    ),
    "messaging_chat_bindings": BqTable(
        name="messaging_chat_bindings",
        fields=(
            BqField("tenant_id", "STRING"),
            BqField("provider", "STRING"),
            BqField("chat_id", "STRING"),
            BqField("site_id", "STRING"),
            BqField("chat_purpose", "STRING"),
            BqField("created_at", "TIMESTAMP"),
            BqField("created_by", "STRING"),
        ),
        primary_key=("tenant_id", "provider", "chat_id"),
    ),
    "messaging_role_bindings": BqTable(
        name="messaging_role_bindings",
        fields=(
            BqField("tenant_id", "STRING"),
            BqField("site_id", "STRING"),
            BqField("role", "STRING"),
            BqField("provider", "STRING"),
            BqField("provider_user_id", "STRING"),
            BqField("provider_chat_id", "STRING"),
            BqField("display_name", "STRING"),
            BqField("is_primary", "BOOL"),
            BqField("started_at", "TIMESTAMP"),
            BqField("created_at", "TIMESTAMP"),
        ),
        primary_key=("tenant_id", "site_id", "role", "provider", "provider_user_id"),
    ),
}

SOURCE_MESSAGE_EXTENSION_COLUMNS = (
    BqField("message_kind", "STRING"),
    BqField("thread_id", "STRING"),
    BqField("reply_to_provider_message_id", "STRING"),
    BqField("media_count", "INT64"),
)


def action_hub_table_ddls(dataset: str) -> dict[str, str]:
    return {name: create_table_ddl(table, dataset) for name, table in ACTION_HUB_TABLES.items()}


def action_hub_source_message_upgrade_ddls(dataset: str) -> list[str]:
    table = ACTION_HUB_TABLES["ah_source_messages"]
    return add_columns_ddls(table, dataset, SOURCE_MESSAGE_EXTENSION_COLUMNS)
