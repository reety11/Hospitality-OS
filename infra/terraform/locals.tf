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

  tenant_table_pairs = {
    for pair in setproduct(var.tenant_slugs, local.virtual_controller_tables) :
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
