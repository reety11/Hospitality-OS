from __future__ import annotations

import json
from pathlib import Path

from hospo_os.onboarding.bq import ONBOARDING_TABLES
from hospo_os.storage.bq import create_table_ddl, dataset_name, merge_statement


def _load_prd() -> dict:
    prd_path = Path(__file__).resolve().parents[2] / "prds" / "prd_onboarding_v0.1.2.json"
    return json.loads(prd_path.read_text())


def test_onboarding_bq_required_fields() -> None:
    prd = _load_prd()
    canonical = dict(prd["data_contracts"].get("canonical_tables", {}))
    for table in prd["data_contracts"].get("tables", []):
        table_name = table.get("table")
        if not table_name or table_name in canonical:
            continue
        canonical[table_name] = {
            "primary_key": table.get("primary_key", []),
            "required_fields": table.get("required_fields", []),
        }

    for table_name, table in ONBOARDING_TABLES.items():
        required_fields = set(canonical[table_name]["required_fields"])
        present_fields = set(table.field_names)
        missing = required_fields - present_fields
        assert not missing, f"Missing fields for {table_name}: {sorted(missing)}"


def test_onboarding_bq_dataset_convention_and_ddls() -> None:
    dataset = dataset_name("demo")
    assert dataset == "hospo_demo"

    for table_name, table in ONBOARDING_TABLES.items():
        ddl = create_table_ddl(table, dataset)
        assert "CREATE TABLE IF NOT EXISTS" in ddl
        assert f"`{dataset}.{table_name}`" in ddl


def test_onboarding_bq_merge_uses_primary_keys() -> None:
    dataset = dataset_name("tenant")
    for table_name, table in ONBOARDING_TABLES.items():
        stmt = merge_statement(table, dataset)
        assert "WHEN MATCHED" in stmt
        assert "WHEN NOT MATCHED" in stmt
        for key in table.primary_key:
            assert f"target.{key} = source.{key}" in stmt, table_name
