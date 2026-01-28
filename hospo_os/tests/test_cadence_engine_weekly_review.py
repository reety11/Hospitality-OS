from __future__ import annotations

from datetime import date, datetime, timezone

from hospo_os.auth.identity import IdentityStore
from hospo_os.cadence_engine.forecasting import (
    ForecastActual,
    ForecastVersion,
    InMemoryForecastActualsStore,
    InMemoryForecastVersionStore,
)
from hospo_os.cadence_engine.weekly_review_flow import (
    InMemoryWeeklyReviewSessionStore,
    InMemoryWeeklyReviewVersionStore,
    WeeklyReviewFlowService,
    compute_weekly_review_snapshot,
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


def test_weekly_review_snapshot_computation() -> None:
    actuals_store = InMemoryForecastActualsStore()
    forecast_versions = InMemoryForecastVersionStore()
    week_start = date(2026, 1, 19)

    actuals_store.upsert(
        ForecastActual(
            tenant_id="tenant-1",
            site_id="site-1",
            service_date=date(2026, 1, 19),
            service_name="lunch",
            covers=100,
            sales_gbp=4000.0,
            sph=40.0,
        )
    )
    actuals_store.upsert(
        ForecastActual(
            tenant_id="tenant-1",
            site_id="site-1",
            service_date=date(2026, 1, 20),
            service_name="dinner",
            covers=80,
            sales_gbp=3200.0,
            sph=40.0,
        )
    )

    forecast_version = ForecastVersion(
        tenant_id="tenant-1",
        forecast_version_id="forecast-1",
        site_id="site-1",
        week_start_date=week_start,
        status="submitted",
        created_at=datetime(2026, 1, 18, tzinfo=timezone.utc),
        created_by_user_id="gm-1",
        submitted_at=datetime(2026, 1, 18, tzinfo=timezone.utc),
        approved_at=None,
        approved_by_user_id=None,
        driver_mode="covers_x_sph",
        payload_json={
            "line_items": [
                {
                    "service_date": "2026-01-19",
                    "service_name": "lunch",
                    "covers": 120,
                    "sph": 38.0,
                    "sales_gbp": 4560.0,
                },
                {
                    "service_date": "2026-01-20",
                    "service_name": "dinner",
                    "covers": 80,
                    "sph": 38.0,
                    "sales_gbp": 3040.0,
                },
            ]
        },
        assumptions_text=None,
        evidence_bundle_json={},
    )
    forecast_versions.create(forecast_version, None)

    snapshot = compute_weekly_review_snapshot(
        tenant_id="tenant-1",
        site_id="site-1",
        week_start_date=week_start,
        actuals_store=actuals_store,
        forecast_version_store=forecast_versions,
        cadence_config={
            "forecasting": {"targets": {"labour_target_pct_of_sales": 0.3}},
            "weekly_review": {"enabled": True},
        },
        now=datetime(2026, 1, 21, tzinfo=timezone.utc),
    )

    assert snapshot.covers == 180
    assert snapshot.sales_gbp == 7200.0
    assert snapshot.sph == 40.0
    assert snapshot.labour_cost_proxy_gbp == 2160.0
    assert snapshot.forecast_covers == 200
    assert snapshot.forecast_sales_gbp == 7600.0
    assert snapshot.forecast_sph == 38.0
    assert snapshot.variance is not None
    assert snapshot.variance["covers_delta"] == -20
    assert snapshot.variance["covers_delta_pct"] == -0.1
    assert snapshot.variance["sales_delta"] == -400.0
    assert snapshot.variance["sales_delta_pct"] == -0.053
    assert snapshot.variance["sph_delta"] == 2.0
    assert snapshot.variance["sph_delta_pct"] == 0.053


def test_weekly_review_followups_from_actions_only() -> None:
    identity = IdentityStore()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="100",
        hospo_user_id="gm-1",
        roles=("GM",),
        site_ids=("site-1",),
    )
    actuals_store = InMemoryForecastActualsStore()
    forecast_versions = InMemoryForecastVersionStore()
    event_store = InMemoryEventLogStore()
    telegram = InMemoryTelegramClient()

    def cadence_config_provider(_tenant_id: str, _site_id: str) -> dict:
        return {
            "weekly_review": {
                "enabled": True,
                "reviewer_roles": ["GM"],
                "schedule": {"day_of_week": "mon", "time_local": "09:00"},
            }
        }

    def effective_config_provider(_tenant_id: str, _site_id: str) -> dict:
        return {"timezone": "UTC"}

    flow = WeeklyReviewFlowService(
        version_store=InMemoryWeeklyReviewVersionStore(),
        session_store=InMemoryWeeklyReviewSessionStore(),
        actuals_store=actuals_store,
        forecast_version_store=forecast_versions,
        identity_store=identity,
        telegram_client=telegram,
        event_store=event_store,
        cadence_config_provider=cadence_config_provider,
        effective_config_provider=effective_config_provider,
    )

    start = flow.start_manual_review(
        tenant_id="tenant-1",
        site_id="site-1",
        actor_id="100",
        now=datetime(2026, 1, 28, tzinfo=timezone.utc),
    )
    assert start["status"] == "prompted"

    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="100",
        site_id="site-1",
        text="Win: upsell\n- Add special",
        now=datetime(2026, 1, 28, tzinfo=timezone.utc),
    )
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="100",
        site_id="site-1",
        text="Issue: staffing gaps",
        now=datetime(2026, 1, 28, tzinfo=timezone.utc),
    )
    flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="100",
        site_id="site-1",
        text="Rain impacted covers",
        now=datetime(2026, 1, 28, tzinfo=timezone.utc),
    )
    final_result = flow.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="100",
        site_id="site-1",
        text="- Fix fridge\nOrder wine",
        now=datetime(2026, 1, 28, tzinfo=timezone.utc),
    )
    assert final_result is not None
    assert final_result["status"] == "submitted"

    versions = flow._version_store.list_all()
    assert len(versions) == 1
    assert versions[0].followups_text == "- Fix fridge\nOrder wine"

    events = event_store.list_all()
    assert len(events) == 1
    payload = events[0].payload
    followups = payload["followups"]
    followup_texts = [item["bullet_text"] for item in followups]
    assert followup_texts == ["Fix fridge", "Order wine"]
    assert "Add special" not in followup_texts
