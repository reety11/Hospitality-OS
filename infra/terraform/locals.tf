locals {
  virtual_controller_tables = [
    "invoice_ingest_events",
    "invoice_documents",
    "invoice_headers",
    "invoice_lines",
    "supplier_statement_refs",
    "category_predictions",
    "category_overrides",
    "tasks",
    "alerts",
    "audit_log",
    "agent_runs",
    "covers_daily",
    "sales_daily",
    "bank_balance_snapshots",
    "vat_periods",
    "vat_snapshots",
    "grn_discrepancies",
    "tenant_config",
    "site_config",
  ]

  shared_connector_tables = [
    "onboarding_connector_status",
    "connector_runs",
    "connector_cursors",
  ]

  xero_connector_tables = [
    "raw_xero_runs",
    "raw_xero_contacts_index",
    "raw_xero_bills_index",
    "raw_xero_ledger_snapshots_index",
    "raw_xero_vat_index",
    "xero_bills",
    "xero_bill_lines",
  ]

  toast_connector_tables = [
    "raw_toast_runs",
    "raw_toast_checks_index",
    "sales_by_daypart",
    "labour_hours_daily",
  ]

  tenant_table_pairs = {
    for pair in setproduct(
      var.tenant_slugs,
      concat(
        local.virtual_controller_tables,
        local.shared_connector_tables,
        local.xero_connector_tables,
        local.toast_connector_tables
      )
    ) :
    "${pair[0]}:${pair[1]}" => {
      tenant = pair[0]
      table  = pair[1]
    }
  }

  pubsub_topics = [
    "hospo-events",
    "hospo-agent-runs",
  ]
}
