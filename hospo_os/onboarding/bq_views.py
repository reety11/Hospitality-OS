from __future__ import annotations

from hospo_os.storage.bq import qualify_table

RUN_STATUS_VIEW = "onboarding_run_status_view"
CONNECTOR_HEALTH_VIEW = "onboarding_connector_health_view"


def onboarding_dashboard_views(dataset: str) -> dict[str, str]:
    runs_table = qualify_table(dataset, "onboarding_runs")
    connector_table = qualify_table(dataset, "onboarding_connector_status")
    run_view = qualify_table(dataset, RUN_STATUS_VIEW)
    connector_view = qualify_table(dataset, CONNECTOR_HEALTH_VIEW)

    run_sql = f"""CREATE OR REPLACE VIEW {run_view} AS
SELECT
  tenant_id,
  onboarding_run_id,
  status,
  started_at,
  updated_at,
  created_by_user_id,
  JSON_VALUE(steps_json, '$.create_tenant.status') AS create_tenant_status,
  JSON_VALUE(steps_json, '$.create_site.status') AS create_site_status,
  JSON_VALUE(steps_json, '$.update_config_draft.status') AS update_config_status,
  JSON_VALUE(steps_json, '$.run_gate.status') AS gate_status,
  JSON_VALUE(steps_json, '$.activate.status') AS activation_status
FROM {runs_table};
"""

    connector_sql = f"""CREATE OR REPLACE VIEW {connector_view} AS
SELECT
  tenant_id,
  connector_name,
  external_account_id,
  status,
  last_success_at,
  last_checked_at,
  failure_reason,
  TIMESTAMP_DIFF(CURRENT_TIMESTAMP(), last_checked_at, HOUR) AS hours_since_check,
  TIMESTAMP_DIFF(CURRENT_TIMESTAMP(), last_success_at, HOUR) AS hours_since_success
FROM {connector_table};
"""

    return {
        RUN_STATUS_VIEW: run_sql,
        CONNECTOR_HEALTH_VIEW: connector_sql,
    }
