from hospo_os.connectors.bq import (
    ONBOARDING_CONNECTOR_STATUS_TABLE,
    SHARED_CONNECTOR_TABLES,
    shared_connector_merge_statements,
    shared_connector_table_ddls,
)

__all__ = [
    "ONBOARDING_CONNECTOR_STATUS_TABLE",
    "SHARED_CONNECTOR_TABLES",
    "shared_connector_merge_statements",
    "shared_connector_table_ddls",
]
