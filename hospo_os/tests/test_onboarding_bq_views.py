from __future__ import annotations

from hospo_os.onboarding.bq_views import (
    CONNECTOR_HEALTH_VIEW,
    RUN_STATUS_VIEW,
    onboarding_dashboard_views,
)
from hospo_os.storage.bq import dataset_name


def test_onboarding_dashboard_views_reference_tables() -> None:
    dataset = dataset_name("demo")
    views = onboarding_dashboard_views(dataset)

    run_view_sql = views[RUN_STATUS_VIEW]
    assert f"`{dataset}.{RUN_STATUS_VIEW}`" in run_view_sql
    assert f"`{dataset}.onboarding_runs`" in run_view_sql

    connector_view_sql = views[CONNECTOR_HEALTH_VIEW]
    assert f"`{dataset}.{CONNECTOR_HEALTH_VIEW}`" in connector_view_sql
    assert f"`{dataset}.onboarding_connector_status`" in connector_view_sql
