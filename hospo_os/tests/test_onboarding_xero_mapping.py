from __future__ import annotations

from datetime import datetime, timezone

from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore
from hospo_os.event_log import InMemoryEventLogStore
from hospo_os.onboarding.xero_mapping import (
    CALLBACK_ACTION_CHOOSE,
    CALLBACK_ACTION_NEEDS_CLIENT,
    CALLBACK_SCOPE_CLIENT,
    CALLBACK_SCOPE_PROVIDER,
    InMemoryClarificationStore,
    InMemoryMappingDecisionStore,
    MappingDecision,
    XeroMappingService,
    build_clarification_callback,
    build_duplicate_clusters,
    extract_xero_contacts,
    normalize_supplier_name,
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
    token: str,
) -> None:
    identity.issue_invite(
        token=token,
        tenant_id=tenant_id,
        roles=roles,
        site_ids=site_ids,
        created_by="system",
    )
    identity.claim_invite(token, telegram_user_id, hospo_user_id)


def test_normalize_supplier_name() -> None:
    assert normalize_supplier_name("Acme Pty. Ltd") == "acme pty ltd"
    assert normalize_supplier_name(" ACME   CO ") == "acme co"


def test_build_duplicate_clusters_exact() -> None:
    records = [
        {"ContactID": "c1", "Name": "Acme Pty Ltd"},
        {"ContactID": "c2", "Name": "ACME PTY. LTD"},
        {"ContactID": "c3", "Name": "Different"},
    ]
    contacts = extract_xero_contacts(records)
    clusters = build_duplicate_clusters(contacts)
    assert len(clusters) == 1
    cluster = clusters[0]
    assert cluster.match_type == "exact"
    assert cluster.normalized_name == "acme pty ltd"
    assert {candidate.contact_id for candidate in cluster.candidates} == {"c1", "c2"}


def test_run_mapping_creates_clarification_and_sends_provider_dm() -> None:
    identity = IdentityStore()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="provider-1",
        roles=("provider_onboarding_admin",),
        site_ids=("site-1",),
        token="prov-token",
    )
    telegram = InMemoryTelegramClient()
    audit_log = InMemoryAuditLogStore()
    event_log = InMemoryEventLogStore()
    clarification_store = InMemoryClarificationStore()
    mapping_store = InMemoryMappingDecisionStore()
    service = XeroMappingService(
        identity_store=identity,
        telegram_client=telegram,
        clarification_store=clarification_store,
        mapping_store=mapping_store,
        audit_log=audit_log,
        event_store=event_log,
        config_provider=lambda _tenant_id, _site_id: {
            "clarifications": {"max_open_clarifications": 5, "provider_first": True}
        },
        llm_client=None,
    )

    records = [
        {"ContactID": "c1", "Name": "Acme Pty Ltd"},
        {"ContactID": "c2", "Name": "ACME PTY. LTD"},
    ]
    result = service.run_mapping(
        tenant_id="tenant-1",
        site_id="site-1",
        xero_snapshot_id="snap-1",
        records=records,
        now_utc=datetime(2026, 1, 28, tzinfo=timezone.utc),
    )

    assert result.clarifications
    assert telegram.list_sent()
    assert "dedupe" in telegram.list_sent()[0].text.lower()


def test_provider_escalation_to_client_sends_prompt() -> None:
    identity = IdentityStore()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="provider-1",
        roles=("provider_onboarding_admin",),
        site_ids=("site-1",),
        token="prov-token",
    )
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="84",
        hospo_user_id="client-1",
        roles=("client_admin",),
        site_ids=("site-1",),
        token="client-token",
    )
    telegram = InMemoryTelegramClient()
    audit_log = InMemoryAuditLogStore()
    event_log = InMemoryEventLogStore()
    clarification_store = InMemoryClarificationStore()
    mapping_store = InMemoryMappingDecisionStore()
    service = XeroMappingService(
        identity_store=identity,
        telegram_client=telegram,
        clarification_store=clarification_store,
        mapping_store=mapping_store,
        audit_log=audit_log,
        event_store=event_log,
        config_provider=lambda _tenant_id, _site_id: {
            "clarifications": {"max_open_clarifications": 5, "provider_first": True}
        },
        llm_client=None,
    )

    records = [
        {"ContactID": "c1", "Name": "Acme Pty Ltd"},
        {"ContactID": "c2", "Name": "ACME PTY. LTD"},
    ]
    result = service.run_mapping(
        tenant_id="tenant-1",
        site_id="site-1",
        xero_snapshot_id="snap-1",
        records=records,
        now_utc=datetime(2026, 1, 28, tzinfo=timezone.utc),
    )
    clarification_id = result.clarifications[0].clarification_id

    callback = build_clarification_callback(
        CALLBACK_SCOPE_PROVIDER,
        clarification_id,
        CALLBACK_ACTION_NEEDS_CLIENT,
        None,
    )
    response = service.handle_callback(
        tenant_id="tenant-1",
        telegram_user_id="42",
        callback_data=callback,
        chat_id="42",
    )

    assert response
    assert response["status"] == "escalated"
    sent = telegram.list_sent()
    assert any(message.chat_id == "84" for message in sent)
    stored = clarification_store.get("tenant-1", clarification_id)
    assert stored is not None
    assert stored.status == "needs_client_input"


def test_mapping_decision_supersedes_previous() -> None:
    store = InMemoryMappingDecisionStore()
    now = datetime(2026, 1, 28, tzinfo=timezone.utc)
    first = MappingDecision(
        tenant_id="tenant-1",
        decision_id="d1",
        decision_type="xero_contact_dedupe",
        entity_key="acme",
        choice_id="c1",
        decided_by_user_id="provider-1",
        decided_at=now,
    )
    store.record(first)

    second = MappingDecision(
        tenant_id="tenant-1",
        decision_id="d2",
        decision_type="xero_contact_dedupe",
        entity_key="acme",
        choice_id="c2",
        decided_by_user_id="provider-1",
        decided_at=now,
    )
    store.record(second)

    all_decisions = {decision.decision_id: decision for decision in store.list_all()}
    assert all_decisions["d1"].superseded_at is not None
    assert all_decisions["d2"].supersedes_decision_id == "d1"


def test_client_choice_resolves_clarification() -> None:
    identity = IdentityStore()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="provider-1",
        roles=("provider_onboarding_admin",),
        site_ids=("site-1",),
        token="prov-token",
    )
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="84",
        hospo_user_id="client-1",
        roles=("client_admin",),
        site_ids=("site-1",),
        token="client-token",
    )
    telegram = InMemoryTelegramClient()
    audit_log = InMemoryAuditLogStore()
    event_log = InMemoryEventLogStore()
    clarification_store = InMemoryClarificationStore()
    mapping_store = InMemoryMappingDecisionStore()
    service = XeroMappingService(
        identity_store=identity,
        telegram_client=telegram,
        clarification_store=clarification_store,
        mapping_store=mapping_store,
        audit_log=audit_log,
        event_store=event_log,
        config_provider=lambda _tenant_id, _site_id: {
            "clarifications": {"max_open_clarifications": 5, "provider_first": False}
        },
        llm_client=None,
    )

    records = [
        {"ContactID": "c1", "Name": "Acme Pty Ltd"},
        {"ContactID": "c2", "Name": "ACME PTY. LTD"},
    ]
    result = service.run_mapping(
        tenant_id="tenant-1",
        site_id="site-1",
        xero_snapshot_id="snap-1",
        records=records,
        now_utc=datetime(2026, 1, 28, tzinfo=timezone.utc),
    )
    clarification_id = result.clarifications[0].clarification_id
    callback = build_clarification_callback(
        CALLBACK_SCOPE_CLIENT,
        clarification_id,
        CALLBACK_ACTION_CHOOSE,
        "c1",
    )
    response = service.handle_callback(
        tenant_id="tenant-1",
        telegram_user_id="84",
        callback_data=callback,
        chat_id="84",
    )
    stored = clarification_store.get("tenant-1", clarification_id)
    assert response
    assert response["status"] == "resolved"
    assert stored is not None
    assert stored.status == "resolved"
    assert mapping_store.list_all()
