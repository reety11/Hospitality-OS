import os
from typing import Any

from google.cloud import bigquery


class BigQueryConfigError(RuntimeError):
    pass


def get_bigquery_client() -> bigquery.Client:
    project = os.environ.get("GCP_PROJECT")
    if not project:
        raise BigQueryConfigError("Missing required env var: GCP_PROJECT")
    return bigquery.Client(project=project)


def get_marts_dataset() -> str:
    dataset = os.environ.get("BQ_DATASET_MARTS")
    if not dataset:
        raise BigQueryConfigError("Missing required env var: BQ_DATASET_MARTS")
    return dataset


def get_tenant_scoped_query(
    tenant_id: str, query_template: str, query_params: dict[str, Any] | None = None
) -> tuple[str, dict[str, Any]]:
    """
    Build a tenant-scoped BigQuery query with tenant_id as a parameter.

    Args:
        tenant_id: The tenant ID (UUID string) to filter by.
        query_template: SQL query template. Include WHERE clauses for tenant filtering.
        query_params: Additional query parameters to include.

    Returns:
        Tuple of (modified_query, all_params) where tenant_id is added to params.

    Raises:
        ValueError: If tenant_id is missing or empty.
    """
    if not tenant_id or not tenant_id.strip():
        raise ValueError("tenant_id is required and cannot be empty")

    if query_params is None:
        query_params = {}

    # Add tenant_id as a query parameter using BigQuery standard SQL format
    query_params["tenant_id"] = tenant_id

    return query_template, query_params

