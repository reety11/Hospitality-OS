from __future__ import annotations

from datetime import datetime, timezone

from hospo_os.notifications.whatsapp import InMemoryWhatsAppClient
from hospo_os.storage import BigQueryAdapter, InMemoryBqClient
from hospo_os.virtual_controller.notifications import (
    NotificationRequest,
    NotificationService,
)


def _effective_config_provider(_tenant_id: str, _site_id: str | None) -> dict:
    return {
        "timezone": "UTC",
        "notification_policy": {
            "default_channel": "whatsapp",
            "quiet_hours": {
                "enabled": True,
                "start_local": "23:00",
                "end_local": "07:00",
                "bypass_severities": ["P0"],
            },
            "queue_outside_quiet_hours": {
                "enabled": True,
                "strategy": "send_at_digest_time",
                "digest_time_local": "07:15",
            },
        },
        "service_windows": [{"days": ["mon"], "start": "09:00", "end": "17:00"}],
        "during_service_p1_allowed_categories": ["grn.under_delivery"],
    }


def _build_service() -> tuple[NotificationService, InMemoryWhatsAppClient, InMemoryBqClient]:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    whatsapp = InMemoryWhatsAppClient()
    service = NotificationService(
        bq=bq,
        whatsapp=whatsapp,
        effective_config_provider=_effective_config_provider,
    )
    return service, whatsapp, bq_client


def test_notification_p0_always_sends_during_service() -> None:
    service, whatsapp, bq_client = _build_service()
    now = datetime(2026, 2, 2, 10, 0, tzinfo=timezone.utc)
    decision = service.send_whatsapp(
        NotificationRequest(
            tenant_id="tenant-1",
            site_id="site-1",
            recipient="whatsapp:+123",
            severity="P0",
            category="vat.deadline",
            message="Urgent VAT issue",
        ),
        now_utc=now,
    )

    assert decision.status == "sent"
    assert whatsapp.list_sent()
    audit_record = next(record for record in bq_client.queries if "audit_log" in record.sql)
    audit_params = {param.name: param.value for param in audit_record.parameters}
    metadata = audit_params["metadata_json"]
    assert metadata.get("actor_role") == "system" or "system" in metadata.get("actor_roles", [])


def test_notification_p2_is_queued() -> None:
    service, whatsapp, bq_client = _build_service()
    now = datetime(2026, 2, 2, 10, 0, tzinfo=timezone.utc)
    decision = service.send_whatsapp(
        NotificationRequest(
            tenant_id="tenant-1",
            site_id="site-1",
            recipient="whatsapp:+123",
            severity="P2",
            category="overhead.watchlist",
            message="Weekly watchlist",
        ),
        now_utc=now,
    )

    assert decision.status == "queued"
    assert whatsapp.list_sent() == []
    audit_record = next(record for record in bq_client.queries if "audit_log" in record.sql)
    audit_params = {param.name: param.value for param in audit_record.parameters}
    metadata = audit_params["metadata_json"]
    assert metadata.get("actor_role") == "system" or "system" in metadata.get("actor_roles", [])


def test_notification_p1_allowed_category_sends_during_service() -> None:
    service, whatsapp, bq_client = _build_service()
    now = datetime(2026, 2, 2, 10, 0, tzinfo=timezone.utc)
    decision = service.send_whatsapp(
        NotificationRequest(
            tenant_id="tenant-1",
            site_id="site-1",
            recipient="whatsapp:+123",
            severity="P1",
            category="grn.under_delivery",
            message="Short delivery needs action",
        ),
        now_utc=now,
    )

    assert decision.status == "sent"
    assert whatsapp.list_sent()
    audit_record = next(record for record in bq_client.queries if "audit_log" in record.sql)
    audit_params = {param.name: param.value for param in audit_record.parameters}
    metadata = audit_params["metadata_json"]
    assert metadata.get("actor_role") == "system" or "system" in metadata.get("actor_roles", [])


def test_notification_p1_blocked_category_queues_during_service() -> None:
    service, whatsapp, bq_client = _build_service()
    now = datetime(2026, 2, 2, 10, 0, tzinfo=timezone.utc)
    decision = service.send_whatsapp(
        NotificationRequest(
            tenant_id="tenant-1",
            site_id="site-1",
            recipient="whatsapp:+123",
            severity="P1",
            category="recurring_charge.new_or_changed",
            message="Recurring charge detected",
        ),
        now_utc=now,
    )

    assert decision.status == "queued"
    assert whatsapp.list_sent() == []
    audit_record = next(record for record in bq_client.queries if "audit_log" in record.sql)
    audit_params = {param.name: param.value for param in audit_record.parameters}
    metadata = audit_params["metadata_json"]
    assert metadata.get("actor_role") == "system" or "system" in metadata.get("actor_roles", [])
