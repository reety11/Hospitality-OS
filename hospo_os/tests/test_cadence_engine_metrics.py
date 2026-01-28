from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from hospo_os.audit_log import AuditLogEntry, InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore
from hospo_os.cadence_engine.forecasting import (
    ForecastActual,
    ForecastService,
    ForecastVersion,
    InMemoryForecastActualsStore,
    InMemoryForecastApprovalSessionStore,
    InMemoryForecastVersionStore,
)
from hospo_os.cadence_engine.metrics import (
    DEFAULT_STT_COST_PER_MINUTE_USD,
    CadenceMetricsSources,
    InMemoryCadenceMetricsStore,
    build_cadence_metrics_service,
)
from hospo_os.cadence_engine.shift_report_flow import (
    InMemoryShiftReportSectionStore,
    InMemoryShiftReportSessionStore,
    InMemoryShiftReportStore,
    ShiftReportFlowService,
    ShiftReportInstance,
    ShiftReportSection,
    build_shift_report_claim_callback,
    build_shift_report_id,
)
from hospo_os.cadence_engine.shift_report_modules import MODULE_LIBRARY
from hospo_os.cadence_engine.shift_report_prompter import (
    PROMPT_TYPE as SHIFT_PROMPT_TYPE,
)
from hospo_os.cadence_engine.shift_report_prompter import (
    CadencePromptRecord,
    InMemoryCadencePromptLogStore,
)
from hospo_os.cadence_engine.weekly_review_flow import (
    PROMPT_TYPE as WEEKLY_REVIEW_PROMPT_TYPE,
)
from hospo_os.cadence_engine.weekly_review_flow import (
    REVIEW_STATUS_SUBMITTED,
    InMemoryWeeklyReviewVersionStore,
    WeeklyReviewVersion,
)
from hospo_os.event_log import InMemoryEventLogStore
from hospo_os.telegram.client import InMemoryTelegramClient


def _seed_identity(
    identity: IdentityStore,
    *,
    tenant_id: str,
    telegram_user_id: str,
    hospo_user_id: str,
    roles: tuple[str, ...],
    site_ids: tuple[str, ...],
) -> None:
    identity.issue_invite(
        token=f"invite-{telegram_user_id}",
        tenant_id=tenant_id,
        roles=roles,
        site_ids=site_ids,
        created_by="system",
    )
    identity.claim_invite(f"invite-{telegram_user_id}", telegram_user_id, hospo_user_id)


def _cadence_module_config(modules_selected: list[str]) -> dict:
    return {
        "shift_reports": {
            "max_modules": 7,
            "require_followups_module": True,
            "modules_library": list(MODULE_LIBRARY.keys()),
            "default_modules_selected": modules_selected,
            "modules_selected": modules_selected,
        }
    }


def test_cadence_metrics_compute_core_rollup() -> None:
    report_store = InMemoryShiftReportStore()
    section_store = InMemoryShiftReportSectionStore()
    prompt_store = InMemoryCadencePromptLogStore()
    weekly_review_store = InMemoryWeeklyReviewVersionStore()
    forecast_store = InMemoryForecastVersionStore()
    actuals_store = InMemoryForecastActualsStore()
    metrics_store = InMemoryCadenceMetricsStore()
    audit_log = InMemoryAuditLogStore()

    shift_report_id = build_shift_report_id("site-1", date(2026, 1, 27), "dinner")
    report = ShiftReportInstance(
        tenant_id="tenant-1",
        shift_report_id=shift_report_id,
        site_id="site-1",
        service_date=date(2026, 1, 27),
        service_name="dinner",
        template_mode="single",
        status="submitted_final",
        created_at=datetime(2026, 1, 27, 20, 0, tzinfo=timezone.utc),
        created_by_user_id="user-1",
        submitted_at=datetime(2026, 1, 27, 21, 0, tzinfo=timezone.utc),
        module_answers_json=None,
        followups_text=None,
        evidence_bundle_json=None,
    )
    report_store.create(report)
    section = ShiftReportSection(
        tenant_id="tenant-1",
        shift_report_id=shift_report_id,
        section_id="single",
        section_type="single",
        status="submitted",
        claimed_by_user_id="user-1",
        claimed_at=datetime(2026, 1, 27, 19, 55, tzinfo=timezone.utc),
        started_at=datetime(2026, 1, 27, 20, 5, tzinfo=timezone.utc),
        submitted_at=datetime(2026, 1, 27, 21, 0, tzinfo=timezone.utc),
        module_answers_json={},
        followups_text=None,
        audio_refs_json={
            "ops_issues": {
                "transcription_submitted_at": "2026-01-27T20:10:00+00:00",
                "transcription_completed_at": "2026-01-27T20:12:00+00:00",
                "duration_seconds": 120,
            }
        },
        prompt_chat_id=None,
        claim_hold_mins=60,
        claim_hold_notified_at=None,
    )
    section_store.create(section)

    prompt_store.create(
        CadencePromptRecord(
            tenant_id="tenant-1",
            prompt_id="prompt-1",
            site_id="site-1",
            prompt_type=SHIFT_PROMPT_TYPE,
            channel="telegram_group",
            sent_at=datetime(2026, 1, 27, 19, 0, tzinfo=timezone.utc),
            provider_message_id="msg-1",
            related_record_id="shift_report:site-1:2026-01-27:dinner:single",
            payload_json={},
        )
    )

    weekly_review_store.create(
        WeeklyReviewVersion(
            tenant_id="tenant-1",
            weekly_review_version_id="review-1",
            site_id="site-1",
            week_start_date=date(2026, 1, 26),
            status=REVIEW_STATUS_SUBMITTED,
            created_at=datetime(2026, 1, 27, 9, 0, tzinfo=timezone.utc),
            created_by_user_id="user-1",
            submitted_at=datetime(2026, 1, 27, 9, 10, tzinfo=timezone.utc),
            snapshot_json={},
            commentary_json={},
            followups_text=None,
            evidence_bundle_json={},
        )
    )
    prompt_store.create(
        CadencePromptRecord(
            tenant_id="tenant-1",
            prompt_id="prompt-2",
            site_id="site-1",
            prompt_type=WEEKLY_REVIEW_PROMPT_TYPE,
            channel="telegram_dm",
            sent_at=datetime(2026, 1, 27, 8, 0, tzinfo=timezone.utc),
            provider_message_id="msg-2",
            related_record_id="weekly_review:site-1:2026-01-26:reviewer-1",
            payload_json={},
        )
    )

    forecast_version = ForecastVersion(
        tenant_id="tenant-1",
        forecast_version_id="forecast-1",
        site_id="site-1",
        week_start_date=date(2026, 1, 26),
        status="submitted",
        created_at=datetime(2026, 1, 25, 10, 0, tzinfo=timezone.utc),
        created_by_user_id="user-1",
        submitted_at=datetime(2026, 1, 25, 10, 5, tzinfo=timezone.utc),
        approved_at=None,
        approved_by_user_id=None,
        driver_mode="covers_x_sph",
        payload_json={
            "line_items": [
                {
                    "service_date": "2026-01-27",
                    "service_name": "dinner",
                    "covers": 100,
                    "sph": 40.0,
                    "sales_gbp": 4000.0,
                }
            ]
        },
        assumptions_text=None,
        evidence_bundle_json={},
    )
    forecast_store.create(forecast_version, None)
    actuals_store.upsert(
        ForecastActual(
            tenant_id="tenant-1",
            site_id="site-1",
            service_date=date(2026, 1, 27),
            service_name="dinner",
            covers=80,
            sales_gbp=3600.0,
            sph=45.0,
        )
    )

    alert_now = datetime.now(timezone.utc)
    for offset in range(3):
        audit_log.log(
            AuditLogEntry(
                tenant_id="tenant-1",
                site_id="site-1",
                actor_id=None,
                action="cadence_stt_transcription",
                status="failed",
                message="timeout",
                created_at=alert_now - timedelta(minutes=offset * 5),
                payload={},
            )
        )
    audit_log.log(
        AuditLogEntry(
            tenant_id="tenant-1",
            site_id="site-1",
            actor_id=None,
            action="cadence_booking_snapshot_run",
            status="failed",
            message="opentable_error",
            created_at=alert_now - timedelta(minutes=2),
            payload={},
        )
    )

    service = build_cadence_metrics_service(
        sources=CadenceMetricsSources(
            report_store=report_store,
            section_store=section_store,
            prompt_log_store=prompt_store,
            weekly_review_store=weekly_review_store,
            forecast_version_store=forecast_store,
            forecast_actuals_store=actuals_store,
            metrics_store=metrics_store,
            audit_log=audit_log,
        )
    )

    result = service.collect(tenant_id="tenant-1", site_id="site-1")
    assert result["groups"]
    group = next(item for item in result["groups"] if item["week_start_date"] == "2026-01-26")

    assert group["shift_report_completion_rate"] == 1.0
    assert group["shift_report_expected"] == 1
    assert group["shift_report_submitted"] == 1
    assert group["shift_report_median_time_to_submit_hours"] == 1.0
    assert group["weekly_review_completion_rate"] == 1.0
    assert group["weekly_review_expected"] == 1
    assert group["weekly_review_submitted"] == 1
    assert group["forecast_accuracy_covers"] == 0.75
    assert round(group["forecast_accuracy_sales"], 3) == 0.889
    assert group["forecast_accuracy"] == group["forecast_accuracy_sales"]
    assert group["stt_median_latency_seconds"] == 120.0
    expected_spend = 2 * DEFAULT_STT_COST_PER_MINUTE_USD
    assert group["stt_spend_usd"] == expected_spend

    assert metrics_store.list_all()
    alerts = result["monitoring_alerts"]
    assert {alert["alert_type"] for alert in alerts} == {
        "cadence_stt_failure_spike",
        "cadence_booking_snapshot_failure",
    }


def test_cadence_cleanroom_e2e_shift_report_and_forecast() -> None:
    identity = IdentityStore()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-42",
        roles=("GM",),
        site_ids=("site-1",),
    )
    telegram = InMemoryTelegramClient()
    report_store = InMemoryShiftReportStore()
    section_store = InMemoryShiftReportSectionStore()
    session_store = InMemoryShiftReportSessionStore()
    event_store = InMemoryEventLogStore()

    flow = ShiftReportFlowService(
        report_store=report_store,
        section_store=section_store,
        session_store=session_store,
        telegram_client=telegram,
        identity_store=identity,
        audit_log=InMemoryAuditLogStore(),
        cadence_config_provider=lambda _t, _s: _cadence_module_config(
            ["service_overview", "followups_actions"]
        ),
        event_store=event_store,
    )

    callback_data = build_shift_report_claim_callback(
        site_id="site-1",
        service_date=date(2026, 1, 27),
        service_name="dinner",
        section_type="single",
    )
    flow.handle_claim_callback(
        tenant_id="tenant-1",
        site_id=None,
        actor_id="42",
        chat_id="-100",
        callback_data=callback_data,
        now=datetime(2026, 1, 27, 20, 0, tzinfo=timezone.utc),
    )
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="start",
        now=datetime(2026, 1, 27, 20, 1, tzinfo=timezone.utc),
    )
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="All good",
        now=datetime(2026, 1, 27, 20, 2, tzinfo=timezone.utc),
    )
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="Fix fridge",
        now=datetime(2026, 1, 27, 20, 3, tzinfo=timezone.utc),
    )
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="submit",
        now=datetime(2026, 1, 27, 20, 4, tzinfo=timezone.utc),
    )

    forecast_versions = InMemoryForecastVersionStore()
    forecast_actuals = InMemoryForecastActualsStore()
    forecast_service = ForecastService(
        version_store=forecast_versions,
        actuals_store=forecast_actuals,
        approval_session_store=InMemoryForecastApprovalSessionStore(),
        identity_store=identity,
        telegram_client=telegram,
        cadence_config_provider=lambda _t, _s: {
            "forecasting": {
                "driver_mode": "covers_x_sph",
                "lookback_weeks": 8,
                "suggestion_use_booking_pace": True,
                "approvals": {"require_approval": False, "approver_roles": ["Owner"]},
                "targets": {"labour_target_pct_of_sales": None, "cogs_target_pct_of_sales": None},
            }
        },
    )
    forecast_service.submit_forecast(
        tenant_id="tenant-1",
        site_id="site-1",
        actor_id="42",
        week_start_date=date(2026, 1, 27),
        line_inputs=[
            {
                "service_date": "2026-01-27",
                "service_name": "dinner",
                "covers": 90,
                "sph": 40.0,
            }
        ],
        assumptions_text=None,
        idempotency_key="cleanroom-forecast",
        now=datetime(2026, 1, 27, 9, 0, tzinfo=timezone.utc),
    )

    assert report_store.list_all()
    assert section_store.list_all()
    assert forecast_versions.list_all()
    events = event_store.list_all()
    assert events
    assert any(event.event_type == "shift_report.submitted" for event in events)
