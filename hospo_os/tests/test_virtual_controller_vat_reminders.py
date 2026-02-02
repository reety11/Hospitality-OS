from __future__ import annotations

from datetime import datetime, timezone

import pytest

from hospo_os.storage import BigQueryAdapter, InMemoryBqClient
from hospo_os.virtual_controller.vat_reminders import (
    ALERT_TYPE_CASHFLOW_BUFFER_RISK,
    DEFAULT_BUFFER_RISK_WINDOW_DAYS,
    DEFAULT_MONTHLY_SALES_WINDOW_DAYS,
    DEFAULT_NEAR_DUE_DAYS,
    DEFAULT_REMINDER_OFFSETS_DAYS,
    DEFAULT_WEEKLY_SALES_WINDOW_DAYS,
    TASK_TYPE_CASHFLOW_BUFFER_RISK,
    TASK_TYPE_VAT_DEADLINE_RISK,
    VatRemindersError,
    VatRemindersJob,
)


def test_vat_reminders_runs_bq_query() -> None:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    job = VatRemindersJob(bq=bq)

    outcome = job.run_daily(
        tenant_id="tenant-1",
        site_id=None,
        now=datetime(2026, 2, 1, tzinfo=timezone.utc),
    )

    assert outcome.status == "submitted"
    assert outcome.task_type == TASK_TYPE_VAT_DEADLINE_RISK
    assert outcome.buffer_task_type == TASK_TYPE_CASHFLOW_BUFFER_RISK
    assert outcome.alert_type == ALERT_TYPE_CASHFLOW_BUFFER_RISK
    assert outcome.reminder_offsets == DEFAULT_REMINDER_OFFSETS_DAYS
    assert outcome.buffer_risk_window_days == DEFAULT_BUFFER_RISK_WINDOW_DAYS

    assert len(bq_client.queries) == 1
    record = bq_client.queries[0]
    assert "vat_periods" in record.sql
    assert "vat_snapshots" in record.sql
    assert "bank_balance_snapshots" in record.sql
    assert "sales_daily" in record.sql
    assert "tasks" in record.sql
    assert "audit_log" in record.sql
    assert "alerts" in record.sql
    assert TASK_TYPE_VAT_DEADLINE_RISK in record.sql
    assert TASK_TYPE_CASHFLOW_BUFFER_RISK in record.sql

    params = {param.name: param.value for param in record.parameters}
    assert params["tenant_id"] == "tenant-1"
    assert params["site_id"] is None
    assert params["default_reminder_offsets"] == [str(x) for x in DEFAULT_REMINDER_OFFSETS_DAYS]
    assert params["buffer_risk_window_days"] == DEFAULT_BUFFER_RISK_WINDOW_DAYS
    assert params["near_due_days"] == DEFAULT_NEAR_DUE_DAYS
    assert params["weekly_sales_window_days"] == DEFAULT_WEEKLY_SALES_WINDOW_DAYS
    assert params["monthly_sales_window_days"] == DEFAULT_MONTHLY_SALES_WINDOW_DAYS


def test_vat_reminders_requires_tenant() -> None:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    job = VatRemindersJob(bq=bq)

    with pytest.raises(VatRemindersError):
        job.run_daily(tenant_id=" ", site_id=None)
