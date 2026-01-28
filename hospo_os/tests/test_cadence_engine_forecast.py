from __future__ import annotations

from datetime import date, datetime, timezone

from hospo_os.auth.identity import IdentityStore
from hospo_os.cadence_engine.forecasting import (
    ForecastService,
    InMemoryForecastActualsStore,
    InMemoryForecastApprovalSessionStore,
    InMemoryForecastVersionStore,
    build_forecast_approval_callback,
)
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


def _cadence_config(require_approval: bool) -> dict:
    return {
        "forecasting": {
            "driver_mode": "covers_x_sph",
            "lookback_weeks": 8,
            "suggestion_use_booking_pace": True,
            "approvals": {
                "require_approval": require_approval,
                "approver_roles": ["Owner"],
            },
            "targets": {
                "labour_target_pct_of_sales": None,
                "cogs_target_pct_of_sales": None,
            },
        }
    }


def _build_service(require_approval: bool) -> tuple[ForecastService, InMemoryForecastVersionStore]:
    identity = IdentityStore()
    telegram = InMemoryTelegramClient()
    version_store = InMemoryForecastVersionStore()

    def cadence_config_provider(_tenant_id: str, _site_id: str) -> dict:
        return _cadence_config(require_approval=require_approval)

    service = ForecastService(
        version_store=version_store,
        actuals_store=InMemoryForecastActualsStore(),
        approval_session_store=InMemoryForecastApprovalSessionStore(),
        identity_store=identity,
        telegram_client=telegram,
        cadence_config_provider=cadence_config_provider,
    )
    return service, version_store


def test_forecast_submission_idempotent() -> None:
    service, version_store = _build_service(require_approval=False)
    identity = service._identity_store
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="100",
        hospo_user_id="gm-1",
        roles=("GM",),
        site_ids=("site-1",),
    )

    line_inputs = [
        {
            "service_date": "2026-02-03",
            "service_name": "dinner",
            "covers": 100,
            "sph": 45.0,
        }
    ]
    first = service.submit_forecast(
        tenant_id="tenant-1",
        site_id="site-1",
        actor_id="100",
        week_start_date=date(2026, 2, 3),
        line_inputs=line_inputs,
        assumptions_text=None,
        idempotency_key="submit-1",
        now=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    second = service.submit_forecast(
        tenant_id="tenant-1",
        site_id="site-1",
        actor_id="100",
        week_start_date=date(2026, 2, 3),
        line_inputs=line_inputs,
        assumptions_text=None,
        idempotency_key="submit-1",
        now=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )

    assert first.created is True
    assert second.created is False
    assert first.version.forecast_version_id == second.version.forecast_version_id
    assert len(version_store.list_all()) == 1
    payload = first.version.payload_json
    line_items = payload["line_items"]
    assert line_items[0]["sales_gbp"] == 4500.0


def test_forecast_approval_reject_requires_comment() -> None:
    service, version_store = _build_service(require_approval=True)
    identity = service._identity_store
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="200",
        hospo_user_id="gm-2",
        roles=("GM",),
        site_ids=("site-1",),
    )
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="300",
        hospo_user_id="owner-1",
        roles=("Owner",),
        site_ids=("site-1",),
    )

    submission = service.submit_forecast(
        tenant_id="tenant-1",
        site_id="site-1",
        actor_id="200",
        week_start_date=date(2026, 2, 3),
        line_inputs=[
            {
                "service_date": "2026-02-03",
                "service_name": "lunch",
                "covers": 80,
                "sph": 40.0,
            }
        ],
        assumptions_text=None,
        idempotency_key="approve-1",
        now=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )

    reject_callback = build_forecast_approval_callback(
        "reject", submission.version.forecast_version_id
    )
    reject_result = service.handle_approval_callback(
        tenant_id="tenant-1",
        actor_id="300",
        callback_data=reject_callback,
        now=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )

    assert reject_result is not None
    assert reject_result.status == "comment_required"

    comment_result = service.handle_rejection_comment(
        tenant_id="tenant-1",
        actor_id="300",
        comment="Need stronger covers for weekend.",
        now=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    assert comment_result is not None
    assert comment_result.status == "rejected"
    updated = version_store.get("tenant-1", submission.version.forecast_version_id)
    assert updated is not None
    assert updated.status == "rejected"
    assert updated.payload_json["rejection_comment"] == "Need stronger covers for weekend."


def test_forecast_approval_and_resubmission_versioning() -> None:
    service, version_store = _build_service(require_approval=True)
    identity = service._identity_store
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="400",
        hospo_user_id="gm-3",
        roles=("GM",),
        site_ids=("site-1",),
    )
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="401",
        hospo_user_id="owner-2",
        roles=("Owner",),
        site_ids=("site-1",),
    )

    submission = service.submit_forecast(
        tenant_id="tenant-1",
        site_id="site-1",
        actor_id="400",
        week_start_date=date(2026, 2, 3),
        line_inputs=[
            {
                "service_date": "2026-02-03",
                "service_name": "dinner",
                "covers": 90,
                "sph": 42.0,
            }
        ],
        assumptions_text="Initial pass",
        idempotency_key="approve-2",
        now=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )

    approve_callback = build_forecast_approval_callback(
        "approve", submission.version.forecast_version_id
    )
    approve_result = service.handle_approval_callback(
        tenant_id="tenant-1",
        actor_id="401",
        callback_data=approve_callback,
        now=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    assert approve_result is not None
    assert approve_result.status == "approved"

    resubmission = service.submit_forecast(
        tenant_id="tenant-1",
        site_id="site-1",
        actor_id="400",
        week_start_date=date(2026, 2, 3),
        line_inputs=[
            {
                "service_date": "2026-02-04",
                "service_name": "dinner",
                "covers": 95,
                "sph": 41.0,
            }
        ],
        assumptions_text="Revision",
        idempotency_key="approve-3",
        now=datetime(2026, 1, 2, tzinfo=timezone.utc),
    )
    assert resubmission.version.forecast_version_id != submission.version.forecast_version_id
    assert len(version_store.list_all()) == 2
