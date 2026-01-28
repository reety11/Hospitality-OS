from __future__ import annotations

from datetime import date, datetime, timezone

from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore
from hospo_os.cadence_engine.shift_report_flow import (
    InMemoryShiftReportSectionStore,
    InMemoryShiftReportSessionStore,
    InMemoryShiftReportStore,
    ShiftReportFlowService,
    build_shift_report_claim_callback,
    build_shift_report_id,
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
        token="invite-token",
        tenant_id=tenant_id,
        roles=roles,
        site_ids=site_ids,
        created_by="system",
    )
    identity.claim_invite("invite-token", telegram_user_id, hospo_user_id)


def _build_flow(
    *,
    identity: IdentityStore,
    telegram: InMemoryTelegramClient,
    report_store: InMemoryShiftReportStore | None = None,
    section_store: InMemoryShiftReportSectionStore | None = None,
    session_store: InMemoryShiftReportSessionStore | None = None,
) -> ShiftReportFlowService:
    return ShiftReportFlowService(
        report_store=report_store or InMemoryShiftReportStore(),
        section_store=section_store or InMemoryShiftReportSectionStore(),
        session_store=session_store or InMemoryShiftReportSessionStore(),
        telegram_client=telegram,
        identity_store=identity,
        audit_log=InMemoryAuditLogStore(),
    )


def test_shift_report_claim_starts_dm_and_creates_records() -> None:
    identity = IdentityStore()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-42",
        roles=("gm",),
        site_ids=("site-1",),
    )
    telegram = InMemoryTelegramClient()
    report_store = InMemoryShiftReportStore()
    section_store = InMemoryShiftReportSectionStore()
    session_store = InMemoryShiftReportSessionStore()
    flow = _build_flow(
        identity=identity,
        telegram=telegram,
        report_store=report_store,
        section_store=section_store,
        session_store=session_store,
    )

    callback_data = build_shift_report_claim_callback(
        site_id="site-1",
        service_date=date(2026, 1, 26),
        service_name="dinner",
        section_type="single",
    )
    result = flow.handle_claim_callback(
        tenant_id="tenant-1",
        site_id=None,
        actor_id="42",
        chat_id="-100",
        callback_data=callback_data,
        now=datetime(2026, 1, 26, 22, 30, tzinfo=timezone.utc),
    )

    assert result["status"] == "claimed"
    reports = report_store.list_all()
    assert len(reports) == 1
    report = reports[0]
    assert report.shift_report_id == build_shift_report_id("site-1", date(2026, 1, 26), "dinner")
    assert report.created_by_user_id == "hospo-42"

    sections = section_store.list_all()
    assert len(sections) == 1
    section = sections[0]
    assert section.status == "claimed"
    assert section.claimed_by_user_id == "hospo-42"

    dm_messages = telegram.list_sent()
    assert len(dm_messages) == 1
    assert dm_messages[0].chat_id == "42"
    assert "Reply START" in dm_messages[0].text

    assert session_store.peek("tenant-1", "42") is not None


def test_shift_report_dm_resume_after_interruption() -> None:
    identity = IdentityStore()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-42",
        roles=("gm",),
        site_ids=("site-1",),
    )
    telegram = InMemoryTelegramClient()
    report_store = InMemoryShiftReportStore()
    section_store = InMemoryShiftReportSectionStore()
    flow = _build_flow(
        identity=identity,
        telegram=telegram,
        report_store=report_store,
        section_store=section_store,
    )

    callback_data = build_shift_report_claim_callback(
        site_id="site-1",
        service_date=date(2026, 1, 26),
        service_name="lunch",
        section_type="single",
    )
    flow.handle_claim_callback(
        tenant_id="tenant-1",
        site_id=None,
        actor_id="42",
        chat_id="-100",
        callback_data=callback_data,
        now=datetime(2026, 1, 26, 15, 30, tzinfo=timezone.utc),
    )

    resumed = _build_flow(
        identity=identity,
        telegram=telegram,
        report_store=report_store,
        section_store=section_store,
        session_store=InMemoryShiftReportSessionStore(),
    )

    start_result = resumed.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="start",
        now=datetime(2026, 1, 26, 15, 35, tzinfo=timezone.utc),
    )
    assert start_result
    assert start_result["status"] == "started"

    submit_result = resumed.handle_dm_message(
        tenant_id="tenant-1",
        actor_id="42",
        site_id="site-1",
        text="submit",
        now=datetime(2026, 1, 26, 15, 50, tzinfo=timezone.utc),
    )
    assert submit_result
    assert submit_result["status"] == "submitted"

    report = report_store.list_all()[0]
    assert report.status == "submitted_final"
    assert report.submitted_at is not None


def test_shift_report_claim_idempotent_for_same_actor() -> None:
    identity = IdentityStore()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-42",
        roles=("gm",),
        site_ids=("site-1",),
    )
    telegram = InMemoryTelegramClient()
    report_store = InMemoryShiftReportStore()
    section_store = InMemoryShiftReportSectionStore()
    flow = _build_flow(
        identity=identity,
        telegram=telegram,
        report_store=report_store,
        section_store=section_store,
    )

    callback_data = build_shift_report_claim_callback(
        site_id="site-1",
        service_date=date(2026, 1, 26),
        service_name="dinner",
        section_type="single",
    )
    first = flow.handle_claim_callback(
        tenant_id="tenant-1",
        site_id=None,
        actor_id="42",
        chat_id="-100",
        callback_data=callback_data,
        now=datetime(2026, 1, 26, 22, 30, tzinfo=timezone.utc),
    )
    second = flow.handle_claim_callback(
        tenant_id="tenant-1",
        site_id=None,
        actor_id="42",
        chat_id="-100",
        callback_data=callback_data,
        now=datetime(2026, 1, 26, 22, 31, tzinfo=timezone.utc),
    )

    assert first["status"] == "claimed"
    assert second["status"] in {"already_claimed", "claimed"}
    assert len(report_store.list_all()) == 1
    assert len(section_store.list_all()) == 1


def test_claim_hold_reopens_once_without_spam() -> None:
    identity = IdentityStore()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-42",
        roles=("gm",),
        site_ids=("site-1",),
    )
    telegram = InMemoryTelegramClient()
    report_store = InMemoryShiftReportStore()
    section_store = InMemoryShiftReportSectionStore()
    session_store = InMemoryShiftReportSessionStore()
    flow = _build_flow(
        identity=identity,
        telegram=telegram,
        report_store=report_store,
        section_store=section_store,
        session_store=session_store,
    )

    report_id = build_shift_report_id("site-1", date(2026, 1, 26), "dinner")
    flow.handle_claim_callback(
        tenant_id="tenant-1",
        site_id=None,
        actor_id="42",
        chat_id="-100",
        callback_data=build_shift_report_claim_callback(
            site_id="site-1",
            service_date=date(2026, 1, 26),
            service_name="dinner",
            section_type="single",
        ),
        now=datetime(2026, 1, 26, 22, 0, tzinfo=timezone.utc),
    )

    reopened = flow.reopen_expired_claims(
        tenant_id="tenant-1",
        now=datetime(2026, 1, 26, 23, 5, tzinfo=timezone.utc),
    )
    assert reopened == 1
    section = section_store.list_all()[0]
    assert section.shift_report_id == report_id
    assert section.status == "open"
    assert section.claimed_by_user_id is None
    assert section.claim_hold_notified_at is not None

    reopened_again = flow.reopen_expired_claims(
        tenant_id="tenant-1",
        now=datetime(2026, 1, 26, 23, 10, tzinfo=timezone.utc),
    )
    assert reopened_again == 0

    messages = telegram.list_sent()
    expired_messages = [msg for msg in messages if "claim expired" in msg.text.lower()]
    assert len(expired_messages) == 1
