from __future__ import annotations

import json
from pathlib import Path

from hospo_os.action_hub.bq import (
    ACTION_HUB_TABLES,
    action_hub_source_message_upgrade_ddls,
)
from hospo_os.storage.bq import create_table_ddl, dataset_name, merge_statement


def _load_prd() -> dict:
    prd_path = Path(__file__).resolve().parents[2] / "prds" / "prd_action_hub_v0.2.3.json"
    return json.loads(prd_path.read_text())


def test_action_hub_bq_required_fields() -> None:
    prd = _load_prd()
    canonical = prd["data_contracts"]["canonical_tables"]

    for table_name, table in ACTION_HUB_TABLES.items():
        required_fields = set(canonical[table_name]["required_fields"])
        present_fields = set(table.field_names)
        missing = required_fields - present_fields
        assert not missing, f"Missing fields for {table_name}: {sorted(missing)}"


def test_action_hub_bq_source_message_extension_ddls() -> None:
    dataset = dataset_name("tenant")
    ddls = action_hub_source_message_upgrade_ddls(dataset)
    ddl_blob = "\n".join(ddls)
    for column in (
        "message_kind",
        "thread_id",
        "reply_to_provider_message_id",
        "media_count",
    ):
        assert column in ddl_blob
        assert "NOT NULL" not in ddl_blob


def test_action_hub_bq_dataset_convention_and_partitions() -> None:
    dataset = dataset_name("demo")
    assert dataset == "hospo_demo"

    source_ddl = create_table_ddl(ACTION_HUB_TABLES["ah_source_messages"], dataset)
    assert f"`{dataset}.ah_source_messages`" in source_ddl
    assert "PARTITION BY DATE(received_at)" in source_ddl
    assert "CLUSTER BY site_id, chat_id, provider" in source_ddl

    drafts_ddl = create_table_ddl(ACTION_HUB_TABLES["ah_task_drafts"], dataset)
    assert f"`{dataset}.ah_task_drafts`" in drafts_ddl
    assert "PARTITION BY DATE(expires_at)" in drafts_ddl
    assert "CLUSTER BY status, site_id" in drafts_ddl

    bindings_ddl = create_table_ddl(ACTION_HUB_TABLES["messaging_chat_bindings"], dataset)
    assert "PARTITION BY" not in bindings_ddl
    role_ddl = create_table_ddl(ACTION_HUB_TABLES["messaging_role_bindings"], dataset)
    assert "PARTITION BY" not in role_ddl


def test_action_hub_bq_merge_uses_primary_keys() -> None:
    dataset = dataset_name("tenant")
    for table_name, table in ACTION_HUB_TABLES.items():
        stmt = merge_statement(table, dataset)
        for key in table.primary_key:
            assert f"target.{key} = source.{key}" in stmt, table_name
