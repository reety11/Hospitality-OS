from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Mapping
from urllib.parse import quote, unquote

from hospo_os.audit_log import AuditLogEntry, AuditLogStore
from hospo_os.auth.identity import IdentityStore, UnboundUserError
from hospo_os.cadence_engine.config import get_effective_cadence_config
from hospo_os.telegram.client import TelegramClient, TelegramInlineButton

CLAIM_CALLBACK_PREFIX = "shift_report_claim"
SECTION_TYPES = ("single", "foh", "boh")

REPORT_STATUS_CLAIMED = "claimed"
REPORT_STATUS_IN_PROGRESS = "in_progress"
REPORT_STATUS_SUBMITTED = "submitted_final"

SECTION_STATUS_OPEN = "open"
SECTION_STATUS_CLAIMED = "claimed"
SECTION_STATUS_IN_PROGRESS = "in_progress"
SECTION_STATUS_SUBMITTED = "submitted"

DEFAULT_CLAIM_HOLD_MINS = 60


@dataclass(frozen=True)
class ShiftReportClaim:
    site_id: str
    service_date: date
    service_name: str
    section_type: str


@dataclass(frozen=True)
class ShiftReportInstance:
    tenant_id: str
    shift_report_id: str
    site_id: str
    service_date: date
    service_name: str
    template_mode: str
    status: str
    created_at: datetime
    created_by_user_id: str | None
    submitted_at: datetime | None
    module_answers_json: Mapping[str, Any] | None = None
    followups_text: str | None = None
    evidence_bundle_json: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class ShiftReportSection:
    tenant_id: str
    shift_report_id: str
    section_id: str
    section_type: str
    status: str
    claimed_by_user_id: str | None
    claimed_at: datetime | None
    started_at: datetime | None
    submitted_at: datetime | None
    module_answers_json: Mapping[str, Any] | None
    followups_text: str | None
    audio_refs_json: Mapping[str, Any] | None
    prompt_chat_id: str | None
    claim_hold_mins: int
    claim_hold_notified_at: datetime | None


@dataclass(frozen=True)
class ShiftReportSession:
    tenant_id: str
    actor_id: str
    shift_report_id: str
    section_id: str
    state: str
    started_at: datetime


class ShiftReportStore:
    def create(self, report: ShiftReportInstance) -> ShiftReportInstance:
        raise NotImplementedError

    def get(self, tenant_id: str, shift_report_id: str) -> ShiftReportInstance | None:
        raise NotImplementedError

    def update(self, report: ShiftReportInstance) -> ShiftReportInstance:
        raise NotImplementedError

    def list_all(self) -> list[ShiftReportInstance]:
        raise NotImplementedError


class ShiftReportSectionStore:
    def create(self, section: ShiftReportSection) -> ShiftReportSection:
        raise NotImplementedError

    def get(
        self,
        tenant_id: str,
        shift_report_id: str,
        section_id: str,
    ) -> ShiftReportSection | None:
        raise NotImplementedError

    def update(self, section: ShiftReportSection) -> ShiftReportSection:
        raise NotImplementedError

    def list_all(self) -> list[ShiftReportSection]:
        raise NotImplementedError

    def list_by_shift_report(
        self,
        tenant_id: str,
        shift_report_id: str,
    ) -> list[ShiftReportSection]:
        raise NotImplementedError

    def find_active_by_user(self, tenant_id: str, user_id: str) -> ShiftReportSection | None:
        raise NotImplementedError


class ShiftReportSessionStore:
    def start(self, session: ShiftReportSession) -> ShiftReportSession:
        raise NotImplementedError

    def peek(self, tenant_id: str, actor_id: str) -> ShiftReportSession | None:
        raise NotImplementedError

    def consume(self, tenant_id: str, actor_id: str) -> ShiftReportSession | None:
        raise NotImplementedError


class InMemoryShiftReportStore(ShiftReportStore):
    def __init__(self) -> None:
        self._reports: dict[tuple[str, str], ShiftReportInstance] = {}

    def create(self, report: ShiftReportInstance) -> ShiftReportInstance:
        key = (report.tenant_id, report.shift_report_id)
        if key in self._reports:
            return self._reports[key]
        self._reports[key] = report
        return report

    def get(self, tenant_id: str, shift_report_id: str) -> ShiftReportInstance | None:
        return self._reports.get((tenant_id, shift_report_id))

    def update(self, report: ShiftReportInstance) -> ShiftReportInstance:
        self._reports[(report.tenant_id, report.shift_report_id)] = report
        return report

    def list_all(self) -> list[ShiftReportInstance]:
        return list(self._reports.values())


class InMemoryShiftReportSectionStore(ShiftReportSectionStore):
    def __init__(self) -> None:
        self._sections: dict[tuple[str, str, str], ShiftReportSection] = {}

    def create(self, section: ShiftReportSection) -> ShiftReportSection:
        key = (section.tenant_id, section.shift_report_id, section.section_id)
        if key in self._sections:
            return self._sections[key]
        self._sections[key] = section
        return section

    def get(
        self,
        tenant_id: str,
        shift_report_id: str,
        section_id: str,
    ) -> ShiftReportSection | None:
        return self._sections.get((tenant_id, shift_report_id, section_id))

    def update(self, section: ShiftReportSection) -> ShiftReportSection:
        self._sections[(section.tenant_id, section.shift_report_id, section.section_id)] = section
        return section

    def list_all(self) -> list[ShiftReportSection]:
        return list(self._sections.values())

    def list_by_shift_report(
        self,
        tenant_id: str,
        shift_report_id: str,
    ) -> list[ShiftReportSection]:
        return [
            section
            for section in self._sections.values()
            if section.tenant_id == tenant_id and section.shift_report_id == shift_report_id
        ]

    def find_active_by_user(self, tenant_id: str, user_id: str) -> ShiftReportSection | None:
        candidates: list[ShiftReportSection] = []
        for section in self._sections.values():
            if section.tenant_id != tenant_id:
                continue
            if section.claimed_by_user_id != user_id:
                continue
            if section.status not in {SECTION_STATUS_CLAIMED, SECTION_STATUS_IN_PROGRESS}:
                continue
            candidates.append(section)
        if not candidates:
            return None
        candidates.sort(
            key=lambda section: (
                section.started_at
                or section.claimed_at
                or datetime.min.replace(tzinfo=timezone.utc)
            ),
            reverse=True,
        )
        return candidates[0]


class InMemoryShiftReportSessionStore(ShiftReportSessionStore):
    def __init__(self) -> None:
        self._sessions: dict[tuple[str, str], ShiftReportSession] = {}

    def start(self, session: ShiftReportSession) -> ShiftReportSession:
        self._sessions[(session.tenant_id, session.actor_id)] = session
        return session

    def peek(self, tenant_id: str, actor_id: str) -> ShiftReportSession | None:
        return self._sessions.get((tenant_id, actor_id))

    def consume(self, tenant_id: str, actor_id: str) -> ShiftReportSession | None:
        return self._sessions.pop((tenant_id, actor_id), None)


class ShiftReportFlowService:
    def __init__(
        self,
        *,
        report_store: ShiftReportStore,
        section_store: ShiftReportSectionStore,
        session_store: ShiftReportSessionStore,
        telegram_client: TelegramClient | None,
        identity_store: IdentityStore,
        audit_log: AuditLogStore,
        cadence_config_provider: Callable[[str, str], Mapping[str, Any]] | None = None,
    ) -> None:
        self._report_store = report_store
        self._section_store = section_store
        self._session_store = session_store
        self._telegram = telegram_client
        self._identity_store = identity_store
        self._audit_log = audit_log
        self._cadence_config_provider = cadence_config_provider or get_effective_cadence_config

    def handle_claim_callback(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        actor_id: str | None,
        chat_id: str | None,
        callback_data: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        claim = parse_shift_report_claim_callback(callback_data)
        if not claim:
            return {"status": "ignored", "reason": "not_shift_report_claim"}
        if not actor_id:
            return {"status": "ignored", "reason": "missing_actor"}

        resolved_site = site_id or claim.site_id
        if not resolved_site:
            return {"status": "ignored", "reason": "missing_site"}

        try:
            binding = self._identity_store.require_binding(tenant_id, actor_id)
        except UnboundUserError:
            self._send_dm(actor_id, "Please complete onboarding before submitting shift reports.")
            return {"status": "denied", "reason": "unbound_user"}

        if binding.site_ids and resolved_site not in binding.site_ids:
            self._send_dm(actor_id, "You're not assigned to this site.")
            return {"status": "denied", "reason": "site_scope"}

        now_utc = _ensure_utc(now)
        shift_report_id = build_shift_report_id(
            resolved_site,
            claim.service_date,
            claim.service_name,
        )
        template_mode = self._resolve_template_mode(tenant_id, resolved_site)

        report = self._report_store.get(tenant_id, shift_report_id)
        if report and report.submitted_at:
            self._send_dm(actor_id, "This shift report has already been submitted.")
            return {"status": "already_submitted", "shift_report_id": shift_report_id}
        if not report:
            report = ShiftReportInstance(
                tenant_id=tenant_id,
                shift_report_id=shift_report_id,
                site_id=resolved_site,
                service_date=claim.service_date,
                service_name=claim.service_name,
                template_mode=template_mode,
                status=REPORT_STATUS_CLAIMED,
                created_at=now_utc,
                created_by_user_id=binding.hospo_user_id,
                submitted_at=None,
            )
            self._report_store.create(report)
        elif report.created_by_user_id is None:
            report = ShiftReportInstance(
                tenant_id=report.tenant_id,
                shift_report_id=report.shift_report_id,
                site_id=report.site_id,
                service_date=report.service_date,
                service_name=report.service_name,
                template_mode=report.template_mode,
                status=report.status,
                created_at=report.created_at,
                created_by_user_id=binding.hospo_user_id,
                submitted_at=report.submitted_at,
                module_answers_json=report.module_answers_json,
                followups_text=report.followups_text,
                evidence_bundle_json=report.evidence_bundle_json,
            )
            self._report_store.update(report)

        section_id = claim.section_type
        existing_section = self._section_store.get(tenant_id, shift_report_id, section_id)
        if existing_section:
            if existing_section.status == SECTION_STATUS_SUBMITTED:
                self._send_dm(actor_id, "This section has already been submitted.")
                return {"status": "already_submitted", "shift_report_id": shift_report_id}
            if existing_section.claimed_by_user_id and (
                existing_section.claimed_by_user_id != binding.hospo_user_id
            ):
                if _is_claim_expired(existing_section, now_utc):
                    existing_section = self._reopen_section_claim(existing_section, now_utc)
                else:
                    self._send_dm(actor_id, "This section is already claimed.")
                    return {"status": "claimed_by_other", "shift_report_id": shift_report_id}
            if existing_section.claimed_by_user_id == binding.hospo_user_id:
                self._ensure_session(actor_id, tenant_id, shift_report_id, section_id, now_utc)
                self._send_dm(actor_id, _claim_dm_text(report, claim.section_type))
                return {"status": "already_claimed", "shift_report_id": shift_report_id}

        claim_hold_mins = self._resolve_claim_hold_mins(tenant_id, resolved_site)
        section = ShiftReportSection(
            tenant_id=tenant_id,
            shift_report_id=shift_report_id,
            section_id=section_id,
            section_type=claim.section_type,
            status=SECTION_STATUS_CLAIMED,
            claimed_by_user_id=binding.hospo_user_id,
            claimed_at=now_utc,
            started_at=None,
            submitted_at=None,
            module_answers_json=None,
            followups_text=None,
            audio_refs_json=None,
            prompt_chat_id=chat_id,
            claim_hold_mins=claim_hold_mins,
            claim_hold_notified_at=None,
        )
        if existing_section:
            self._section_store.update(section)
        else:
            self._section_store.create(section)

        self._ensure_session(actor_id, tenant_id, shift_report_id, section_id, now_utc)
        self._send_dm(actor_id, _claim_dm_text(report, claim.section_type))
        self._log_audit(
            tenant_id=tenant_id,
            site_id=resolved_site,
            actor_id=binding.hospo_user_id,
            action="shift_report_claimed",
            status="success",
            message=None,
            payload={
                "shift_report_id": shift_report_id,
                "section_type": claim.section_type,
                "chat_id": chat_id,
            },
        )
        return {"status": "claimed", "shift_report_id": shift_report_id}

    def handle_dm_message(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        site_id: str | None,
        text: str,
        now: datetime | None = None,
    ) -> dict[str, Any] | None:
        if not actor_id:
            return None
        try:
            binding = self._identity_store.require_binding(tenant_id, actor_id)
        except UnboundUserError:
            self._send_dm(actor_id, "Please complete onboarding before submitting shift reports.")
            return {"status": "denied", "reason": "unbound_user"}

        now_utc = _ensure_utc(now)
        session = self._session_store.peek(tenant_id, actor_id)
        section = None
        if session:
            section = self._section_store.get(
                tenant_id,
                session.shift_report_id,
                session.section_id,
            )
        if not section:
            section = self._section_store.find_active_by_user(tenant_id, binding.hospo_user_id)
            if section:
                self._ensure_session(
                    actor_id,
                    tenant_id,
                    section.shift_report_id,
                    section.section_id,
                    now_utc,
                )

        if not section:
            self._send_dm(actor_id, "No active shift report claim found.")
            return {"status": "not_found"}

        report = self._report_store.get(tenant_id, section.shift_report_id)
        if not report:
            self._send_dm(actor_id, "Shift report not found.")
            return {"status": "not_found"}

        if report.submitted_at:
            self._send_dm(actor_id, "Shift report already submitted.")
            return {"status": "already_submitted"}

        cleaned = text.strip().lower()
        if cleaned in {"start", "begin", "go"}:
            return self._start_section(
                report=report,
                section=section,
                actor_id=binding.hospo_user_id,
                now=now_utc,
            )
        if cleaned in {"submit", "done", "finish"}:
            return self._submit_section(
                report=report,
                section=section,
                actor_id=binding.hospo_user_id,
                now=now_utc,
            )

        if section.status == SECTION_STATUS_CLAIMED:
            self._send_dm(actor_id, "Reply START when you're ready to begin.")
            return {"status": "awaiting_start"}
        if section.status == SECTION_STATUS_IN_PROGRESS:
            self._send_dm(actor_id, "Reply SUBMIT when you're ready to submit the report.")
            return {"status": "awaiting_submit"}

        return None

    def reopen_expired_claims(
        self,
        *,
        tenant_id: str,
        now: datetime | None = None,
        site_id: str | None = None,
    ) -> int:
        now_utc = _ensure_utc(now)
        reopened = 0
        for section in self._section_store.list_all():
            if section.tenant_id != tenant_id:
                continue
            if section.status != SECTION_STATUS_CLAIMED:
                continue
            if section.started_at is not None:
                continue
            if not section.claimed_at:
                continue
            report = self._report_store.get(tenant_id, section.shift_report_id)
            if not report:
                continue
            if site_id and report.site_id != site_id:
                continue
            if not _is_claim_expired(section, now_utc):
                continue
            if section.claim_hold_notified_at is not None:
                continue
            updated = self._reopen_section_claim(section, now_utc)
            reopened += 1
            self._send_group_message(
                updated.prompt_chat_id,
                "Shift report claim expired — please claim if you can.",
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=report.site_id,
                actor_id=None,
                action="shift_report_claim_reopened",
                status="success",
                message=None,
                payload={
                    "shift_report_id": section.shift_report_id,
                    "section_type": section.section_type,
                    "claim_hold_mins": section.claim_hold_mins,
                },
            )
        return reopened

    def _start_section(
        self,
        *,
        report: ShiftReportInstance,
        section: ShiftReportSection,
        actor_id: str,
        now: datetime,
    ) -> dict[str, Any]:
        if section.status == SECTION_STATUS_IN_PROGRESS:
            self._send_dm(actor_id, "You're already in progress. Reply SUBMIT when ready.")
            return {"status": "in_progress", "shift_report_id": report.shift_report_id}
        if section.status == SECTION_STATUS_SUBMITTED:
            self._send_dm(actor_id, "This section has already been submitted.")
            return {"status": "already_submitted", "shift_report_id": report.shift_report_id}

        updated_section = ShiftReportSection(
            tenant_id=section.tenant_id,
            shift_report_id=section.shift_report_id,
            section_id=section.section_id,
            section_type=section.section_type,
            status=SECTION_STATUS_IN_PROGRESS,
            claimed_by_user_id=section.claimed_by_user_id,
            claimed_at=section.claimed_at,
            started_at=section.started_at or now,
            submitted_at=section.submitted_at,
            module_answers_json=section.module_answers_json,
            followups_text=section.followups_text,
            audio_refs_json=section.audio_refs_json,
            prompt_chat_id=section.prompt_chat_id,
            claim_hold_mins=section.claim_hold_mins,
            claim_hold_notified_at=section.claim_hold_notified_at,
        )
        self._section_store.update(updated_section)
        report_status = report.status
        if report_status == REPORT_STATUS_CLAIMED:
            report_status = REPORT_STATUS_IN_PROGRESS
        updated_report = ShiftReportInstance(
            tenant_id=report.tenant_id,
            shift_report_id=report.shift_report_id,
            site_id=report.site_id,
            service_date=report.service_date,
            service_name=report.service_name,
            template_mode=report.template_mode,
            status=report_status,
            created_at=report.created_at,
            created_by_user_id=report.created_by_user_id,
            submitted_at=report.submitted_at,
            module_answers_json=report.module_answers_json,
            followups_text=report.followups_text,
            evidence_bundle_json=report.evidence_bundle_json,
        )
        self._report_store.update(updated_report)
        self._send_dm(actor_id, "You're started. Reply SUBMIT when you're ready to submit.")
        return {"status": "started", "shift_report_id": report.shift_report_id}

    def _submit_section(
        self,
        *,
        report: ShiftReportInstance,
        section: ShiftReportSection,
        actor_id: str,
        now: datetime,
    ) -> dict[str, Any]:
        if section.status == SECTION_STATUS_SUBMITTED:
            self._send_dm(actor_id, "This section has already been submitted.")
            return {"status": "already_submitted", "shift_report_id": report.shift_report_id}

        updated_section = ShiftReportSection(
            tenant_id=section.tenant_id,
            shift_report_id=section.shift_report_id,
            section_id=section.section_id,
            section_type=section.section_type,
            status=SECTION_STATUS_SUBMITTED,
            claimed_by_user_id=section.claimed_by_user_id,
            claimed_at=section.claimed_at,
            started_at=section.started_at or now,
            submitted_at=section.submitted_at or now,
            module_answers_json=section.module_answers_json,
            followups_text=section.followups_text,
            audio_refs_json=section.audio_refs_json,
            prompt_chat_id=section.prompt_chat_id,
            claim_hold_mins=section.claim_hold_mins,
            claim_hold_notified_at=section.claim_hold_notified_at,
        )
        self._section_store.update(updated_section)

        updated_report = report
        if report.template_mode == "foh_boh_split":
            required = {"foh", "boh"}
            submitted = {
                sec.section_type
                for sec in self._section_store.list_by_shift_report(
                    report.tenant_id, report.shift_report_id
                )
                if sec.status == SECTION_STATUS_SUBMITTED
            }
            if required.issubset(submitted):
                updated_report = ShiftReportInstance(
                    tenant_id=report.tenant_id,
                    shift_report_id=report.shift_report_id,
                    site_id=report.site_id,
                    service_date=report.service_date,
                    service_name=report.service_name,
                    template_mode=report.template_mode,
                    status=REPORT_STATUS_SUBMITTED,
                    created_at=report.created_at,
                    created_by_user_id=report.created_by_user_id,
                    submitted_at=report.submitted_at or now,
                    module_answers_json=report.module_answers_json,
                    followups_text=report.followups_text,
                    evidence_bundle_json=report.evidence_bundle_json,
                )
        else:
            updated_report = ShiftReportInstance(
                tenant_id=report.tenant_id,
                shift_report_id=report.shift_report_id,
                site_id=report.site_id,
                service_date=report.service_date,
                service_name=report.service_name,
                template_mode=report.template_mode,
                status=REPORT_STATUS_SUBMITTED,
                created_at=report.created_at,
                created_by_user_id=report.created_by_user_id,
                submitted_at=report.submitted_at or now,
                module_answers_json=report.module_answers_json,
                followups_text=report.followups_text,
                evidence_bundle_json=report.evidence_bundle_json,
            )
        if updated_report != report:
            self._report_store.update(updated_report)

        self._session_store.consume(report.tenant_id, actor_id)
        self._send_dm(actor_id, "Shift report submitted. Thanks!")
        return {"status": "submitted", "shift_report_id": report.shift_report_id}

    def _resolve_template_mode(self, tenant_id: str, site_id: str) -> str:
        try:
            config = self._cadence_config_provider(tenant_id, site_id)
        except Exception:
            return "single"
        shift_reports = config.get("shift_reports") if isinstance(config, Mapping) else None
        if isinstance(shift_reports, Mapping):
            value = shift_reports.get("template_mode")
            if isinstance(value, str) and value.strip():
                return value.strip()
        return "single"

    def _resolve_claim_hold_mins(self, tenant_id: str, site_id: str) -> int:
        try:
            config = self._cadence_config_provider(tenant_id, site_id)
        except Exception:
            return DEFAULT_CLAIM_HOLD_MINS
        shift_reports = config.get("shift_reports") if isinstance(config, Mapping) else None
        if isinstance(shift_reports, Mapping):
            raw = shift_reports.get("claim_hold_mins")
            if isinstance(raw, int) and raw >= 0:
                return raw
            if isinstance(raw, str) and raw.isdigit():
                return int(raw)
        return DEFAULT_CLAIM_HOLD_MINS

    def _reopen_section_claim(
        self,
        section: ShiftReportSection,
        now: datetime,
    ) -> ShiftReportSection:
        updated = ShiftReportSection(
            tenant_id=section.tenant_id,
            shift_report_id=section.shift_report_id,
            section_id=section.section_id,
            section_type=section.section_type,
            status=SECTION_STATUS_OPEN,
            claimed_by_user_id=None,
            claimed_at=None,
            started_at=section.started_at,
            submitted_at=section.submitted_at,
            module_answers_json=section.module_answers_json,
            followups_text=section.followups_text,
            audio_refs_json=section.audio_refs_json,
            prompt_chat_id=section.prompt_chat_id,
            claim_hold_mins=section.claim_hold_mins,
            claim_hold_notified_at=now,
        )
        self._section_store.update(updated)
        return updated

    def _ensure_session(
        self,
        actor_id: str,
        tenant_id: str,
        shift_report_id: str,
        section_id: str,
        now: datetime,
    ) -> None:
        session = ShiftReportSession(
            tenant_id=tenant_id,
            actor_id=actor_id,
            shift_report_id=shift_report_id,
            section_id=section_id,
            state=SECTION_STATUS_CLAIMED,
            started_at=now,
        )
        self._session_store.start(session)

    def _send_dm(self, actor_id: str, text: str) -> None:
        if not self._telegram:
            return
        try:
            self._telegram.send_message(chat_id=str(actor_id), text=text)
        except Exception:
            return

    def _send_group_message(self, chat_id: str | None, text: str) -> None:
        if not chat_id or not self._telegram:
            return
        try:
            self._telegram.send_message(chat_id=str(chat_id), text=text)
        except Exception:
            return

    def _log_audit(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        actor_id: str | None,
        action: str,
        status: str,
        message: str | None,
        payload: Mapping[str, Any],
    ) -> None:
        entry = AuditLogEntry(
            tenant_id=tenant_id,
            site_id=site_id,
            actor_id=actor_id,
            action=action,
            status=status,
            message=message,
            created_at=datetime.now(timezone.utc),
            payload=payload,
        )
        self._audit_log.log(entry)


def build_shift_report_claim_callback(
    *,
    site_id: str,
    service_date: date,
    service_name: str,
    section_type: str,
) -> str:
    encoded_site = quote(site_id, safe="")
    encoded_service = quote(service_name, safe="")
    return "|".join(
        [
            CLAIM_CALLBACK_PREFIX,
            encoded_site,
            service_date.isoformat(),
            encoded_service,
            section_type,
        ]
    )


def parse_shift_report_claim_callback(data: str) -> ShiftReportClaim | None:
    if not data or not data.startswith(CLAIM_CALLBACK_PREFIX + "|"):
        return None
    parts = data.split("|", 4)
    if len(parts) != 5:
        return None
    _prefix, site_id, service_date_raw, service_name_raw, section_type = parts
    try:
        service_date = date.fromisoformat(service_date_raw)
    except ValueError:
        return None
    section_type = section_type.strip().lower()
    if section_type not in SECTION_TYPES:
        return None
    return ShiftReportClaim(
        site_id=unquote(site_id),
        service_date=service_date,
        service_name=unquote(service_name_raw),
        section_type=section_type,
    )


def build_shift_report_claim_buttons(
    *,
    site_id: str,
    service_date: date,
    service_name: str,
    section_type: str,
) -> list[list[TelegramInlineButton]]:
    section_type = section_type.strip().lower()
    buttons: list[list[TelegramInlineButton]] = []
    if section_type == "split":
        buttons.append(
            [
                TelegramInlineButton(
                    text="FOH section (claim)",
                    callback_data=build_shift_report_claim_callback(
                        site_id=site_id,
                        service_date=service_date,
                        service_name=service_name,
                        section_type="foh",
                    ),
                ),
                TelegramInlineButton(
                    text="BOH section (claim)",
                    callback_data=build_shift_report_claim_callback(
                        site_id=site_id,
                        service_date=service_date,
                        service_name=service_name,
                        section_type="boh",
                    ),
                ),
            ]
        )
        return buttons

    if section_type == "foh":
        label = "FOH section (claim)"
    elif section_type == "boh":
        label = "BOH section (claim)"
    else:
        label = "I'll do it"

    buttons.append(
        [
            TelegramInlineButton(
                text=label,
                callback_data=build_shift_report_claim_callback(
                    site_id=site_id,
                    service_date=service_date,
                    service_name=service_name,
                    section_type=section_type if section_type in SECTION_TYPES else "single",
                ),
            )
        ]
    )
    return buttons


def build_shift_report_id(site_id: str, service_date: date, service_name: str) -> str:
    cleaned_site = site_id.strip()
    cleaned_service = service_name.strip()
    return f"shift_report:{cleaned_site}:{service_date.isoformat()}:{cleaned_service}"


def _ensure_utc(value: datetime | None) -> datetime:
    now = value or datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _is_claim_expired(section: ShiftReportSection, now: datetime) -> bool:
    if not section.claimed_at:
        return False
    hold_mins = section.claim_hold_mins
    if hold_mins <= 0:
        return False
    return now - section.claimed_at >= timedelta(minutes=hold_mins)


def _claim_dm_text(report: ShiftReportInstance, section_type: str) -> str:
    label = {
        "single": "full report",
        "foh": "FOH section",
        "boh": "BOH section",
    }.get(section_type, "shift report")
    date_label = report.service_date.isoformat()
    return (
        f"You've claimed the {label} for {report.service_name} on {date_label}. "
        "Reply START when ready."
    )
