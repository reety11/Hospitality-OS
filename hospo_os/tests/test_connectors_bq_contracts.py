from __future__ import annotations

from hospo_os.connectors.bq import SHARED_CONNECTOR_TABLES, shared_connector_table_ddls
from hospo_os.connectors.toast.bq import TOAST_CONNECTOR_TABLES, toast_connector_table_ddls
from hospo_os.connectors.xero.bq import XERO_CONNECTOR_TABLES, xero_connector_table_ddls
from hospo_os.storage.bq import dataset_name


def test_shared_connector_tables_have_required_fields() -> None:
    expected = {
        "onboarding_connector_status": {
            "tenant_id",
            "connector_name",
            "site_id",
            "external_account_id",
            "status",
            "last_checked_at",
            "last_success_at",
            "failure_reason",
            "secret_ref",
            "metadata",
            "created_at",
            "updated_at",
        },
        "connector_runs": {
            "tenant_id",
            "connector_name",
            "run_id",
            "run_type",
            "started_at",
            "finished_at",
            "status",
            "error_summary",
            "raw_gcs_prefix",
            "metrics",
        },
        "connector_cursors": {
            "tenant_id",
            "connector_name",
            "site_id",
            "entity_name",
            "cursor_type",
            "cursor_value",
            "updated_at",
        },
    }

    for table_name, required_fields in expected.items():
        table = SHARED_CONNECTOR_TABLES[table_name]
        assert required_fields.issubset(set(table.field_names)), table_name


def test_xero_connector_tables_have_required_fields() -> None:
    expected = {
        "raw_xero_runs": {
            "tenant_id",
            "run_id",
            "started_at",
            "finished_at",
            "status",
            "error_summary",
            "raw_gcs_prefix",
            "metrics",
        },
        "raw_xero_contacts_index": {
            "tenant_id",
            "xero_contact_id",
            "updated_at",
            "is_supplier",
            "is_customer",
            "name",
            "email",
            "phone",
            "raw_gcs_uri",
            "idempotency_key",
        },
        "raw_xero_bills_index": {
            "tenant_id",
            "xero_bill_id",
            "site_id",
            "updated_at",
            "bill_status",
            "bill_date",
            "due_date",
            "contact_id",
            "currency",
            "total",
            "amount_due",
            "raw_gcs_uri",
            "idempotency_key",
        },
        "raw_xero_ledger_snapshots_index": {
            "tenant_id",
            "snapshot_id",
            "snapshot_type",
            "period_start",
            "period_end",
            "as_of",
            "raw_gcs_uri",
            "idempotency_key",
        },
        "raw_xero_vat_index": {
            "tenant_id",
            "vat_period_id",
            "as_of",
            "raw_gcs_uri",
            "idempotency_key",
        },
        "xero_bills": {
            "tenant_id",
            "xero_bill_id",
            "site_id",
            "updated_at",
            "status",
            "bill_date",
            "due_date",
            "contact_id",
            "contact_name",
            "currency",
            "total",
            "amount_due",
            "raw_gcs_uri",
            "source_system",
            "source_record_id",
        },
        "xero_bill_lines": {
            "tenant_id",
            "xero_bill_id",
            "line_id",
            "site_id",
            "description",
            "quantity",
            "unit_amount",
            "account_code",
            "tax_type",
            "line_amount",
            "raw_gcs_uri",
            "source_system",
            "source_record_id",
        },
    }

    for table_name, required_fields in expected.items():
        table = XERO_CONNECTOR_TABLES[table_name]
        assert required_fields.issubset(set(table.field_names)), table_name


def test_toast_connector_tables_have_required_fields() -> None:
    expected = {
        "raw_toast_runs": {
            "tenant_id",
            "run_id",
            "started_at",
            "finished_at",
            "status",
            "error_summary",
            "raw_gcs_prefix",
            "metrics",
        },
        "raw_toast_checks_index": {
            "tenant_id",
            "site_id",
            "toast_check_id",
            "updated_at",
            "opened_at",
            "closed_at",
            "business_date",
            "guest_count",
            "net_sales",
            "gross_sales",
            "tips",
            "refunds",
            "raw_gcs_uri",
            "idempotency_key",
        },
        "sales_by_daypart": {
            "tenant_id",
            "site_id",
            "service_date",
            "daypart",
            "net_sales_gbp",
            "covers",
            "as_of",
            "source_system",
            "source_record_id",
            "raw_gcs_uri",
            "computed_at",
        },
        "labour_hours_daily": {
            "tenant_id",
            "site_id",
            "service_date",
            "total_hours",
            "as_of",
            "source_system",
            "source_record_id",
            "raw_gcs_uri",
            "computed_at",
        },
    }

    for table_name, required_fields in expected.items():
        table = TOAST_CONNECTOR_TABLES[table_name]
        assert required_fields.issubset(set(table.field_names)), table_name


def test_connector_ddls_include_dataset_and_create_clause() -> None:
    dataset = dataset_name("demo")
    ddls = {}
    ddls.update(shared_connector_table_ddls(dataset))
    ddls.update(xero_connector_table_ddls(dataset))
    ddls.update(toast_connector_table_ddls(dataset))

    for table_name, ddl in ddls.items():
        assert "CREATE TABLE IF NOT EXISTS" in ddl
        assert f"`{dataset}.{table_name}`" in ddl
