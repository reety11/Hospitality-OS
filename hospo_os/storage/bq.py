from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence


@dataclass(frozen=True)
class BqField:
    name: str
    type: str
    mode: str = "NULLABLE"

    def ddl(self) -> str:
        suffix = ""
        if self.mode == "REQUIRED":
            suffix = " NOT NULL"
        return f"{self.name} {self.type}{suffix}"


@dataclass(frozen=True)
class BqTable:
    name: str
    fields: Sequence[BqField]
    primary_key: Sequence[str]
    partition: str | None = None
    cluster: Sequence[str] | None = None

    @property
    def field_names(self) -> list[str]:
        return [field.name for field in self.fields]


def dataset_name(tenant_slug: str) -> str:
    slug = tenant_slug.strip()
    if not slug:
        raise ValueError("tenant_slug must be non-empty")
    return f"hospo_{slug}"


def qualify_table(dataset: str, table: str) -> str:
    return f"`{dataset}.{table}`"


def create_table_ddl(table: BqTable, dataset: str) -> str:
    fields_sql = ",\n  ".join(field.ddl() for field in table.fields)
    ddl = f"CREATE TABLE IF NOT EXISTS {qualify_table(dataset, table.name)} (\n  {fields_sql}\n)"
    if table.partition:
        ddl += f"\nPARTITION BY {table.partition}"
    if table.cluster:
        ddl += f"\nCLUSTER BY {', '.join(table.cluster)}"
    return ddl + ";"


def add_columns_ddls(table: BqTable, dataset: str, columns: Iterable[BqField]) -> list[str]:
    ddls = []
    for column in columns:
        ddl = (
            f"ALTER TABLE {qualify_table(dataset, table.name)} "
            f"ADD COLUMN IF NOT EXISTS {column.ddl()};"
        )
        ddls.append(ddl)
    return ddls


def merge_statement(table: BqTable, dataset: str) -> str:
    select_list = ", ".join(f"@{field.name} AS {field.name}" for field in table.fields)
    on_clause = " AND ".join(f"target.{key} = source.{key}" for key in table.primary_key)
    update_set = ", ".join(f"{field.name} = source.{field.name}" for field in table.fields)
    insert_columns = ", ".join(table.field_names)
    insert_values = ", ".join(f"source.{field.name}" for field in table.fields)
    return (
        f"MERGE {qualify_table(dataset, table.name)} AS target\n"
        f"USING (SELECT {select_list}) AS source\n"
        f"ON {on_clause}\n"
        f"WHEN MATCHED THEN\n  UPDATE SET {update_set}\n"
        f"WHEN NOT MATCHED THEN\n  INSERT ({insert_columns})\n  VALUES ({insert_values});"
    )
