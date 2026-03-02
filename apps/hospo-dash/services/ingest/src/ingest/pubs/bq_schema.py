from __future__ import annotations

from pathlib import Path
from typing import Protocol


class _QueryJob(Protocol):
    def result(self) -> object: ...


class BigQueryClient(Protocol):
    def get_table(self, table_ref: str) -> object: ...

    def query(self, query: str, *, location: str) -> _QueryJob: ...


PUBS_TABLE_IDS: tuple[str, ...] = (
    "pubs_raw_osm",
    "pubs_raw_fhrs",
    "pubs_raw_licences",
    "pubs_raw_planning",
    "pubs_voa_ratinglist",
    "pubs_premises",
    "pubs_premises_sources",
    "pubs_company_candidates",
    "pubs_premises_company_links",
    "pubs_companies",
    "pubs_signals",
    "pubs_rankings",
    "pubs_lead_notes",
)

SQL_DIR = Path(__file__).resolve().parent / "sql"


def _is_table_not_found(exc: Exception) -> bool:
    if isinstance(exc, KeyError):
        return True
    if exc.__class__.__name__ == "NotFound":
        return True
    return getattr(exc, "code", None) == 404


def _read_ddl(table_id: str, dataset_id: str) -> str:
    ddl_path = SQL_DIR / f"{table_id}.sql"
    ddl_template = ddl_path.read_text(encoding="utf-8")
    return ddl_template.replace("{{dataset_id}}", dataset_id)


def ensure_pubs_tables(client: BigQueryClient, dataset_id: str, bq_location: str) -> None:
    """Create pubs tables from in-repo DDLs if missing.

    The function checks for each table and runs its DDL only when absent.
    BigQuery query jobs are executed with the provided ``bq_location``.
    """

    for table_id in PUBS_TABLE_IDS:
        table_ref = f"{dataset_id}.{table_id}"
        try:
            client.get_table(table_ref)
            continue
        except Exception as exc:  # noqa: BLE001
            if not _is_table_not_found(exc):
                raise

        ddl = _read_ddl(table_id, dataset_id)
        client.query(ddl, location=bq_location).result()
