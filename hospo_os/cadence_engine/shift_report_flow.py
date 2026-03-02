from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Mapping
from urllib.parse import quote, unquote
from uuid import NAMESPACE_URL, uuid4, uuid5

from hospo_os.action_hub.messaging_bindings import ChatBindingStore
from hospo_os.audit_log import AuditLogEntry, AuditLogStore
from hospo_os.auth.identity import IdentityStore, UnboundUserError
from hospo_os.cadence_engine.config import get_effective_cadence_config
from hospo_os.cadence_engine.shift_report_modules import (
    MODULE_LIBRARY,
    ShiftReportMetricsProvider,
    ShiftReportMetricsSnapshot,
    ShiftReportModuleTemplate,
    build_module_prompt,
    resolve_shift_report_module_ids,
)
from hospo_os.cadence_engine.voice_transcription import (
    TRANSCRIPTION_STATUS_COMPLETED,
    TRANSCRIPTION_STATUS_FAILED,
    TRANSCRIPTION_STATUS_PENDING,
    TRANSCRIPTION_STATUS_UNAVAILABLE,
    TranscriptionService,
)
from hospo_os.event_log import EventLogEntry, EventLogStore
from hospo_os.llm.gemini import LlmClient, LlmClientError
from hospo_os.telegram.client import TelegramClient, TelegramInlineButton
from hospo_os.telegram.message_builder import shared_builder

CLAIM_CALLBACK_PREFIX = "shift_report_claim"
RERECORD_CALLBACK_PREFIX = "shift_report_rerecord"
EDIT_CALLBACK_PREFIX = "shift_report_edit"
SUBMIT_CALLBACK_PREFIX = "shift_report_submit"
SECTION_TYPES = ("single", "foh", "boh")

REPORT_STATUS_CLAIMED = "claimed"
REPORT_STATUS_IN_PROGRESS = "in_progress"
REPORT_STATUS_SUBMITTED = "submitted_final"
REPORT_STATUS_PARTIAL = "submitted_partial"

SECTION_STATUS_OPEN = "open"
SECTION_STATUS_CLAIMED = "claimed"
SECTION_STATUS_IN_PROGRESS = "in_progress"
SECTION_STATUS_SUBMITTED = "submitted"
SECTION_STATUS_MISSING = "missing"

DEFAULT_CLAIM_HOLD_MINS = 60
DEFAULT_REWRITE_MAX_OUTPUT_TOKENS = 200
SUMMARY_CHAT_PURPOSES = (
    "shift_report_summary",
    "shift_reports_summary",
    "shift_report_circulation",
)
MAX_SUMMARY_FOLLOWUPS = 3
MAX_SUMMARY_BULLET_LEN = 140

VOICE_RESPONSE_MODE = "voice"
TEXT_RESPONSE_MODE = "text"
VOICE_TRANSCRIPTION_FALLBACK = (
    "Voice transcription is currently unavailable, please type your response."
)


@dataclass(frozen=True)
class ShiftReportClaim:
    site_id: str
    service_date: date
    service_name: str
    section_type: str


@dataclass(frozen=True)
class ShiftReportRerecordRequest:
    shift_report_id: str
    section_id: str
    module_id: str


@dataclass(frozen=True)
class ShiftReportEditRequest:
    shift_report_id: str
    section_id: str
    module_id: str


@dataclass(frozen=True)
class ShiftReportSubmitRequest:
    shift_report_id: str
    section_id: str


@dataclass(frozen=True)
class VoiceAttachmentInfo:
    gs_uri: str
    duration_seconds: int | None = None
    file_size: int | None = None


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
    module_index: int = 0
    override_module_id: str | None = None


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
        chat_bindings: ChatBindingStore | None = None,
        identity_store: IdentityStore,
        audit_log: AuditLogStore,
        cadence_config_provider: Callable[[str, str], Mapping[str, Any]] | None = None,
        metrics_provider: ShiftReportMetricsProvider | None = None,
        transcription_service: TranscriptionService | None = None,
        event_store: EventLogStore | None = None,
        llm_client: LlmClient | None = None,
    ) -> None:
        self._report_store = report_store
        self._section_store = section_store
        self._session_store = session_store
        self._telegram = telegram_client
        self._chat_bindings = chat_bindings
        self._identity_store = identity_store
        self._audit_log = audit_log
        self._cadence_config_provider = cadence_config_provider or get_effective_cadence_config
        self._metrics_provider = metrics_provider
        self._transcription_service = transcription_service
        self._event_store = event_store
        self._llm_client = llm_client

    def handle_claim_callback(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        actor_id: str | None,
        chat_id: str | None,
        callback_data: str,
        now: datetime | None = None,
        auto_start: bool = False,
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

        try:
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
                    if auto_start:
                        return self._start_section(
                            report=report,
                            section=existing_section,
                            actor_id=actor_id,
                            now=now_utc,
                        )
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
            if auto_start:
                return self._start_section(
                    report=report,
                    section=section,
                    actor_id=actor_id,
                    now=now_utc,
                )
            self._ensure_session(actor_id, tenant_id, shift_report_id, section_id, now_utc)
            self._send_dm(actor_id, _claim_dm_text(report, claim.section_type))
            return {"status": "claimed", "shift_report_id": shift_report_id}
        except Exception:
            self._send_dm(actor_id, "Something went wrong claiming the report. Please retry.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=resolved_site,
                actor_id=binding.hospo_user_id,
                action="shift_report_claim_failed",
                status="error",
                message="exception",
                payload={"section_type": claim.section_type},
            )
            return {"status": "error", "reason": "exception"}

    def handle_dm_message(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        site_id: str | None,
        text: str | None,
        attachment_gcs_uris: list[str] | None = None,
        voice_attachment_gcs_uris: list[str] | None = None,
        voice_attachment_metadata: list[VoiceAttachmentInfo] | None = None,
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

        cleaned = text.strip().lower() if isinstance(text, str) else ""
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
        if section.status != SECTION_STATUS_IN_PROGRESS:
            return None

        voice_attachments = (
            [uri for uri in voice_attachment_gcs_uris if isinstance(uri, str)]
            if voice_attachment_gcs_uris
            else []
        )
        attachments = (
            [
                uri
                for uri in (attachment_gcs_uris or [])
                if isinstance(uri, str) and uri not in voice_attachments
            ]
            if attachment_gcs_uris
            else []
        )
        voice_metadata_by_uri: dict[str, VoiceAttachmentInfo] = {}
        if voice_attachment_metadata:
            for meta in voice_attachment_metadata:
                if isinstance(meta, VoiceAttachmentInfo) and meta.gs_uri:
                    voice_metadata_by_uri[meta.gs_uri] = meta
        if voice_attachments:
            return self._capture_voice_answer(
                report=report,
                section=section,
                actor_id=binding.hospo_user_id,
                actor_chat_id=actor_id,
                voice_gcs_uris=voice_attachments,
                voice_metadata_by_uri=voice_metadata_by_uri,
                now=now_utc,
            )
        if isinstance(text, str):
            return self._capture_module_answer(
                report=report,
                section=section,
                actor_id=binding.hospo_user_id,
                actor_chat_id=actor_id,
                text=text,
                attachment_gcs_uris=attachments,
                now=now_utc,
            )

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

    def handle_voice_transcription_result(
        self,
        *,
        tenant_id: str,
        shift_report_id: str,
        section_id: str,
        module_id: str,
        job_id: str,
        status: str,
        transcript: str | None = None,
        error: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        section = self._section_store.get(tenant_id, shift_report_id, section_id)
        report = self._report_store.get(tenant_id, shift_report_id)
        if not section or not report:
            return {"status": "not_found", "shift_report_id": shift_report_id}

        answers = _normalise_module_answers(section.module_answers_json)
        answer = answers.get(module_id)
        if not isinstance(answer, Mapping):
            return {"status": "missing_answer", "module_id": module_id}

        current_job = answer.get("transcription_job_id")
        if current_job and current_job != job_id:
            return {"status": "superseded", "module_id": module_id}
        if (
            answer.get("response_mode") == TEXT_RESPONSE_MODE
            and isinstance(answer.get("response_text"), str)
            and answer.get("response_text")
        ):
            return {"status": "ignored", "reason": "typed_fallback", "module_id": module_id}

        now_utc = _ensure_utc(now)
        updated_answer = dict(answer)
        updated_answer["transcription_status"] = status
        updated_answer["transcription_error"] = error
        updated_answer["transcription_completed_at"] = now_utc.isoformat()
        if status == TRANSCRIPTION_STATUS_COMPLETED and transcript:
            response_type = str(updated_answer.get("response_type") or "text")
            response_text_raw = transcript
            rewrite_settings = self._resolve_rewrite_settings(tenant_id, report.site_id)
            response_text, rewrite_meta = self._rewrite_response_text(
                tenant_id=tenant_id,
                site_id=report.site_id,
                response_text=response_text_raw,
                response_type=response_type,
                settings=rewrite_settings,
            )
            updated_answer["response_text_raw"] = response_text_raw
            updated_answer["response_text"] = response_text
            updated_answer["rewrite"] = rewrite_meta
            updated_answer["transcription_text"] = transcript
            if response_type == "actions":
                updated_answer["bullets"] = _parse_followup_bullets(response_text)
        audio_refs = _normalise_audio_refs(section.audio_refs_json)
        audio_ref = audio_refs.get(module_id)
        if isinstance(audio_ref, Mapping):
            ref_update = dict(audio_ref)
            ref_update["transcription_status"] = status
            ref_update["transcription_error"] = error
            ref_update["transcription_completed_at"] = now_utc.isoformat()
            if status == TRANSCRIPTION_STATUS_COMPLETED and transcript:
                ref_update["transcription_text"] = transcript
            audio_refs[module_id] = ref_update

        updated_section = _apply_module_answer_to_section(
            section,
            updated_answer,
            audio_refs_json=audio_refs,
        )
        self._section_store.update(updated_section)

        updated_report = _apply_module_answer_to_report(report, updated_section, updated_answer)
        if updated_report != report:
            self._report_store.update(updated_report)

        if status in {TRANSCRIPTION_STATUS_FAILED, TRANSCRIPTION_STATUS_UNAVAILABLE}:
            actor_chat_id = None
            if isinstance(audio_ref, Mapping):
                actor_chat_id = audio_ref.get("actor_chat_id")
            if isinstance(actor_chat_id, str) and actor_chat_id:
                self._set_session_override(
                    actor_chat_id=actor_chat_id,
                    report=report,
                    section=section,
                    override_module_id=module_id,
                    now=now_utc,
                )
                self._send_dm(actor_chat_id, VOICE_TRANSCRIPTION_FALLBACK)
            self._log_audit(
                tenant_id=tenant_id,
                site_id=report.site_id,
                actor_id=section.claimed_by_user_id,
                action="cadence_stt_transcription",
                status="failed",
                message=error or status,
                payload={
                    "shift_report_id": shift_report_id,
                    "section_id": section_id,
                    "module_id": module_id,
                    "job_id": job_id,
                },
            )
        return {
            "status": status,
            "shift_report_id": shift_report_id,
            "section_id": section_id,
            "module_id": module_id,
        }

    def handle_rerecord_callback(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        callback_data: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        request = parse_shift_report_rerecord_callback(callback_data)
        if not request:
            return {"status": "ignored", "reason": "not_shift_report_rerecord"}
        if not actor_id:
            return {"status": "ignored", "reason": "missing_actor"}

        try:
            binding = self._identity_store.require_binding(tenant_id, actor_id)
        except UnboundUserError:
            self._send_dm(actor_id, "Please complete onboarding before submitting shift reports.")
            return {"status": "denied", "reason": "unbound_user"}

        section = self._section_store.get(tenant_id, request.shift_report_id, request.section_id)
        report = self._report_store.get(tenant_id, request.shift_report_id)
        if not section or not report:
            self._send_dm(actor_id, "Shift report not found.")
            return {"status": "not_found", "shift_report_id": request.shift_report_id}
        if section.claimed_by_user_id != binding.hospo_user_id:
            self._send_dm(actor_id, "You're not assigned to this report section.")
            return {"status": "denied", "reason": "not_owner"}

        voice_settings = self._resolve_voice_settings(tenant_id, report.site_id)
        if not voice_settings["enabled"]:
            self._send_dm(actor_id, "Voice responses are not enabled for this site.")
            return {"status": "denied", "reason": "voice_disabled"}

        audio_refs = _normalise_audio_refs(section.audio_refs_json)
        audio_ref = audio_refs.get(request.module_id, {})
        rerecords_used = _safe_int(audio_ref.get("rerecords_used"), 0)
        if not voice_settings["allow_rerecord"]:
            self._send_dm(actor_id, "Re-record is not available. Please type your response.")
            return {"status": "denied", "reason": "rerecord_disabled"}
        if rerecords_used >= voice_settings["max_rerecords_per_module"]:
            self._send_dm(actor_id, "Re-record limit reached. Please type your response.")
            return {"status": "denied", "reason": "rerecord_limit"}

        modules = self._resolve_module_templates(report.tenant_id, report.site_id)
        template = next((m for m in modules if m.module_id == request.module_id), None)
        if not template:
            return {"status": "not_found", "module_id": request.module_id}

        now_utc = _ensure_utc(now)
        self._set_session_override(
            actor_chat_id=actor_id,
            report=report,
            section=section,
            override_module_id=request.module_id,
            now=now_utc,
        )
        self._send_dm(actor_id, f"Please re-record your response for {template.title}.")
        return {
            "status": "rerecord_prompted",
            "shift_report_id": request.shift_report_id,
            "section_id": request.section_id,
            "module_id": request.module_id,
        }

    def handle_edit_callback(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        callback_data: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        request = parse_shift_report_edit_callback(callback_data)
        if not request:
            return {"status": "ignored", "reason": "not_shift_report_edit"}
        if not actor_id:
            return {"status": "ignored", "reason": "missing_actor"}

        try:
            binding = self._identity_store.require_binding(tenant_id, actor_id)
        except UnboundUserError:
            self._send_dm(actor_id, "Please complete onboarding before submitting shift reports.")
            return {"status": "denied", "reason": "unbound_user"}

        section = self._section_store.get(tenant_id, request.shift_report_id, request.section_id)
        report = self._report_store.get(tenant_id, request.shift_report_id)
        if not section or not report:
            self._send_dm(actor_id, "Shift report not found.")
            return {"status": "not_found", "shift_report_id": request.shift_report_id}
        if report.submitted_at or section.status == SECTION_STATUS_SUBMITTED:
            self._send_dm(actor_id, "Shift report already submitted.")
            return {"status": "already_submitted", "shift_report_id": request.shift_report_id}
        if section.claimed_by_user_id != binding.hospo_user_id:
            self._send_dm(actor_id, "You're not assigned to this report section.")
            return {"status": "denied", "reason": "not_owner"}

        modules = self._resolve_module_templates(report.tenant_id, report.site_id)
        template = next((m for m in modules if m.module_id == request.module_id), None)
        if not template:
            return {"status": "not_found", "module_id": request.module_id}

        now_utc = _ensure_utc(now)
        self._set_session_override(
            actor_chat_id=actor_id,
            report=report,
            section=section,
            override_module_id=request.module_id,
            now=now_utc,
        )
        self._send_dm(actor_id, f"Please update your response for {template.title}.")
        return {
            "status": "edit_prompted",
            "shift_report_id": request.shift_report_id,
            "section_id": request.section_id,
            "module_id": request.module_id,
        }

    def handle_submit_callback(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        callback_data: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        request = parse_shift_report_submit_callback(callback_data)
        if not request:
            return {"status": "ignored", "reason": "not_shift_report_submit"}
        if not actor_id:
            return {"status": "ignored", "reason": "missing_actor"}

        try:
            binding = self._identity_store.require_binding(tenant_id, actor_id)
        except UnboundUserError:
            self._send_dm(actor_id, "Please complete onboarding before submitting shift reports.")
            return {"status": "denied", "reason": "unbound_user"}

        section = self._section_store.get(tenant_id, request.shift_report_id, request.section_id)
        report = self._report_store.get(tenant_id, request.shift_report_id)
        if not section or not report:
            self._send_dm(actor_id, "Shift report not found.")
            return {"status": "not_found", "shift_report_id": request.shift_report_id}
        if section.claimed_by_user_id != binding.hospo_user_id:
            self._send_dm(actor_id, "You're not assigned to this report section.")
            return {"status": "denied", "reason": "not_owner"}

        now_utc = _ensure_utc(now)
        try:
            return self._submit_section(
                report=report,
                section=section,
                actor_id=binding.hospo_user_id,
                now=now_utc,
            )
        except Exception:
            self._send_dm(actor_id, "Something went wrong submitting the report. Please retry.")
            self._log_audit(
                tenant_id=tenant_id,
                site_id=report.site_id,
                actor_id=binding.hospo_user_id,
                action="shift_report_submit_failed",
                status="error",
                message="exception",
                payload={
                    "shift_report_id": report.shift_report_id,
                    "section_id": section.section_id,
                },
            )
            return {"status": "error", "reason": "exception"}

    def finalize_partial_submission(
        self,
        *,
        tenant_id: str,
        site_id: str,
        service_date: date,
        service_name: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        now_utc = _ensure_utc(now)
        shift_report_id = build_shift_report_id(site_id, service_date, service_name)
        report = self._report_store.get(tenant_id, shift_report_id)
        if not report:
            return {"status": "not_found", "shift_report_id": shift_report_id}
        if report.submitted_at:
            return {"status": "already_submitted", "shift_report_id": shift_report_id}
        if report.template_mode != "foh_boh_split":
            return {"status": "not_split", "shift_report_id": shift_report_id}

        sections = self._section_store.list_by_shift_report(tenant_id, shift_report_id)
        submitted_sections = [
            section for section in sections if section.status == SECTION_STATUS_SUBMITTED
        ]
        submitted_types = {section.section_type for section in submitted_sections}
        required = {"foh", "boh"}
        if not submitted_types:
            return {"status": "no_submissions", "shift_report_id": shift_report_id}
        if required.issubset(submitted_types):
            return {"status": "already_complete", "shift_report_id": shift_report_id}

        missing_sections = sorted(required.difference(submitted_types))
        module_answers: dict[str, Any] = {
            section.section_type: _normalise_module_answers(section.module_answers_json)
            for section in submitted_sections
        }
        for missing in missing_sections:
            module_answers[missing] = {
                "missing": True,
                "missing_reason": "deadline_passed",
                "missing_at": now_utc.isoformat(),
            }
            existing = self._section_store.get(tenant_id, shift_report_id, missing)
            if existing:
                missing_section = ShiftReportSection(
                    tenant_id=existing.tenant_id,
                    shift_report_id=existing.shift_report_id,
                    section_id=existing.section_id,
                    section_type=existing.section_type,
                    status=SECTION_STATUS_MISSING,
                    claimed_by_user_id=existing.claimed_by_user_id,
                    claimed_at=existing.claimed_at,
                    started_at=existing.started_at,
                    submitted_at=existing.submitted_at,
                    module_answers_json=existing.module_answers_json,
                    followups_text=existing.followups_text,
                    audio_refs_json=existing.audio_refs_json,
                    prompt_chat_id=existing.prompt_chat_id,
                    claim_hold_mins=existing.claim_hold_mins,
                    claim_hold_notified_at=existing.claim_hold_notified_at,
                )
                self._section_store.update(missing_section)
            else:
                self._section_store.create(
                    ShiftReportSection(
                        tenant_id=tenant_id,
                        shift_report_id=shift_report_id,
                        section_id=missing,
                        section_type=missing,
                        status=SECTION_STATUS_MISSING,
                        claimed_by_user_id=None,
                        claimed_at=None,
                        started_at=None,
                        submitted_at=None,
                        module_answers_json=None,
                        followups_text=None,
                        audio_refs_json=None,
                        prompt_chat_id=None,
                        claim_hold_mins=DEFAULT_CLAIM_HOLD_MINS,
                        claim_hold_notified_at=None,
                    )
                )

        followups_text = _combine_followups(submitted_sections)
        evidence_bundle = _build_shift_report_evidence_bundle(
            report.shift_report_id,
            module_answers,
            now_utc,
        )
        updated_report = ShiftReportInstance(
            tenant_id=report.tenant_id,
            shift_report_id=report.shift_report_id,
            site_id=report.site_id,
            service_date=report.service_date,
            service_name=report.service_name,
            template_mode=report.template_mode,
            status=REPORT_STATUS_PARTIAL,
            created_at=report.created_at,
            created_by_user_id=report.created_by_user_id,
            submitted_at=now_utc,
            module_answers_json=module_answers,
            followups_text=followups_text,
            evidence_bundle_json=evidence_bundle,
        )
        self._report_store.update(updated_report)
        self._handle_final_submission(
            report=updated_report,
            sections=submitted_sections,
            now=now_utc,
            missing_sections=missing_sections,
        )
        return {
            "status": "submitted_partial",
            "shift_report_id": shift_report_id,
            "missing_sections": missing_sections,
        }

    def _capture_module_answer(
        self,
        *,
        report: ShiftReportInstance,
        section: ShiftReportSection,
        actor_id: str,
        actor_chat_id: str,
        text: str,
        attachment_gcs_uris: list[str],
        now: datetime,
    ) -> dict[str, Any]:
        modules, module_index, template, override_used = self._resolve_module_for_response(
            report, section, actor_chat_id
        )
        if template is None:
            status = "no_modules" if not modules else "modules_complete"
            return {"status": status, "shift_report_id": report.shift_report_id}
        response_text = text.strip()
        if not response_text:
            self._send_dm(actor_chat_id, "Please enter a response for the current module.")
            return {
                "status": "empty_response",
                "shift_report_id": report.shift_report_id,
                "module_id": template.module_id,
            }

        response_text_raw = response_text
        rewrite_settings = self._resolve_rewrite_settings(report.tenant_id, report.site_id)
        response_text, rewrite_meta = self._rewrite_response_text(
            tenant_id=report.tenant_id,
            site_id=report.site_id,
            response_text=response_text,
            response_type=template.response_type,
            settings=rewrite_settings,
        )
        metrics_snapshot = self._resolve_metrics_snapshot(report, template)
        answer = _build_module_answer(
            template=template,
            response_text=response_text,
            response_text_raw=response_text_raw,
            attachment_gcs_uris=attachment_gcs_uris,
            metrics_snapshot=metrics_snapshot,
            now=now,
            response_mode=TEXT_RESPONSE_MODE,
            rewrite_meta=rewrite_meta,
        )
        existing_answers = _normalise_module_answers(section.module_answers_json)
        existing_answer = existing_answers.get(template.module_id)
        if isinstance(existing_answer, Mapping):
            audio_uri = existing_answer.get("audio_gcs_uri")
            if isinstance(audio_uri, str) and audio_uri.strip():
                answer["audio_gcs_uri"] = audio_uri
                for key in (
                    "transcription_job_id",
                    "transcription_status",
                    "transcription_error",
                    "transcription_text",
                ):
                    if key in existing_answer:
                        answer[key] = existing_answer.get(key)

        updated_section = _apply_module_answer_to_section(section, answer)
        self._section_store.update(updated_section)

        updated_report = _apply_module_answer_to_report(report, updated_section, answer)
        if updated_report != report:
            self._report_store.update(updated_report)

        prompt_result = None
        if override_used:
            self._set_session_override(
                actor_chat_id=actor_chat_id,
                report=report,
                section=section,
                override_module_id=None,
                now=now,
            )
            prompt_result = self._prompt_next_module(
                report=updated_report,
                section=updated_section,
                actor_chat_id=actor_chat_id,
                now=now,
            )
        else:
            next_index = module_index + 1
            self._set_session_module_index(
                actor_chat_id=actor_chat_id,
                report=report,
                section=section,
                module_index=next_index,
                now=now,
            )
            prompt_result = self._prompt_next_module(
                report=updated_report,
                section=updated_section,
                actor_chat_id=actor_chat_id,
                now=now,
                module_index=next_index,
            )
        response = {
            "status": "answered",
            "shift_report_id": report.shift_report_id,
            "module_id": template.module_id,
        }
        if prompt_result:
            response["prompt"] = prompt_result
        return response

    def _resolve_module_for_response(
        self,
        report: ShiftReportInstance,
        section: ShiftReportSection,
        actor_chat_id: str,
    ) -> tuple[list[ShiftReportModuleTemplate], int, ShiftReportModuleTemplate | None, bool]:
        modules = self._resolve_module_templates(report.tenant_id, report.site_id)
        if not modules:
            self._send_dm(actor_chat_id, "No shift report modules are configured.")
            return [], 0, None, False

        session = self._session_store.peek(report.tenant_id, actor_chat_id)
        override_module_id = session.override_module_id if session else None
        if override_module_id:
            for index, template in enumerate(modules):
                if template.module_id == override_module_id:
                    return modules, index, template, True

        if session:
            module_index = session.module_index
        else:
            module_index = _next_unanswered_module_index(
                modules,
                _normalise_module_answers(section.module_answers_json),
            )
            if module_index is None:
                module_index = len(modules)
        if module_index >= len(modules):
            self._send_final_review(
                report=report,
                section=section,
                actor_chat_id=actor_chat_id,
            )
            return modules, module_index, None, False
        return modules, module_index, modules[module_index], False

    def _capture_voice_answer(
        self,
        *,
        report: ShiftReportInstance,
        section: ShiftReportSection,
        actor_id: str,
        actor_chat_id: str,
        voice_gcs_uris: list[str],
        voice_metadata_by_uri: Mapping[str, VoiceAttachmentInfo] | None,
        now: datetime,
    ) -> dict[str, Any]:
        modules, module_index, template, override_used = self._resolve_module_for_response(
            report, section, actor_chat_id
        )
        if template is None:
            status = "no_modules" if not modules else "modules_complete"
            return {"status": status, "shift_report_id": report.shift_report_id}

        voice_settings = self._resolve_voice_settings(report.tenant_id, report.site_id)
        if not voice_settings["enabled"]:
            self._send_dm(
                actor_chat_id,
                "Voice responses are not enabled. Please type your response.",
            )
            return {"status": "voice_disabled", "shift_report_id": report.shift_report_id}
        if not _voice_allowed_for_template(template):
            self._send_dm(actor_chat_id, "Please type your response for this module.")
            return {"status": "voice_not_allowed", "module_id": template.module_id}
        if not voice_gcs_uris:
            self._send_dm(actor_chat_id, "No voice note found. Please try again.")
            return {"status": "voice_missing", "module_id": template.module_id}

        voice_uri = voice_gcs_uris[0]
        voice_meta = voice_metadata_by_uri.get(voice_uri) if voice_metadata_by_uri else None
        duration_seconds = voice_meta.duration_seconds if voice_meta else None
        file_size = voice_meta.file_size if voice_meta else None
        max_clip_seconds = _safe_int(voice_settings.get("max_single_clip_seconds"), 60)
        if duration_seconds is not None and duration_seconds > max_clip_seconds:
            self._send_dm(
                actor_chat_id,
                (
                    f"That voice note is {duration_seconds}s. "
                    f"Max is {max_clip_seconds}s. "
                    "Please re-record a shorter clip or type your response."
                ),
            )
            self._log_audit(
                tenant_id=report.tenant_id,
                site_id=report.site_id,
                actor_id=actor_id,
                action="cadence_voice_clip",
                status="rejected",
                message="max_single_clip_seconds",
                payload={
                    "shift_report_id": report.shift_report_id,
                    "section_id": section.section_id,
                    "module_id": template.module_id,
                    "voice_gcs_uri": voice_uri,
                    "duration_seconds": duration_seconds,
                    "file_size_bytes": file_size,
                    "max_single_clip_seconds": max_clip_seconds,
                },
            )
            return {"status": "voice_too_long", "module_id": template.module_id}
        audio_refs = _normalise_audio_refs(section.audio_refs_json)
        existing_ref = audio_refs.get(template.module_id, {})
        rerecords_used = _safe_int(existing_ref.get("rerecords_used"), 0)
        if existing_ref:
            if not voice_settings["allow_rerecord"]:
                self._send_dm(
                    actor_chat_id,
                    "Re-record is not available. Please type your response.",
                )
                return {"status": "rerecord_disabled", "module_id": template.module_id}
            if rerecords_used >= voice_settings["max_rerecords_per_module"]:
                self._send_dm(actor_chat_id, "Re-record limit reached. Please type your response.")
                return {"status": "rerecord_limit", "module_id": template.module_id}

        self._log_audit(
            tenant_id=report.tenant_id,
            site_id=report.site_id,
            actor_id=actor_id,
            action="cadence_voice_clip",
            status="accepted",
            message=None,
            payload={
                "shift_report_id": report.shift_report_id,
                "section_id": section.section_id,
                "module_id": template.module_id,
                "voice_gcs_uri": voice_uri,
                "duration_seconds": duration_seconds,
                "file_size_bytes": file_size,
                "max_single_clip_seconds": max_clip_seconds,
            },
        )

        transcription_status = TRANSCRIPTION_STATUS_PENDING
        job_id = None
        submitted_at = now.isoformat()
        if self._transcription_service:
            job = self._transcription_service.submit(
                voice_uri,
                timeout_seconds=voice_settings["stt_timeout_seconds"],
            )
            job_id = job.job_id
        else:
            transcription_status = TRANSCRIPTION_STATUS_UNAVAILABLE

        transcription_payload = {
            "job_id": job_id,
            "status": transcription_status,
            "error": None,
            "submitted_at": submitted_at,
        }
        answer = _build_module_answer(
            template=template,
            response_text="",
            attachment_gcs_uris=[],
            metrics_snapshot=self._resolve_metrics_snapshot(report, template),
            now=now,
            response_mode=VOICE_RESPONSE_MODE,
            voice_gcs_uri=voice_uri,
            transcription=transcription_payload,
        )
        if duration_seconds is not None:
            answer["audio_duration_seconds"] = duration_seconds
        if file_size is not None:
            answer["audio_file_size_bytes"] = file_size

        superseded_jobs = list(existing_ref.get("superseded_job_ids", [])) if existing_ref else []
        previous_job = (
            existing_ref.get("transcription_job_id") if isinstance(existing_ref, Mapping) else None
        )
        if isinstance(previous_job, str) and previous_job:
            superseded_jobs.append(previous_job)
        new_rerecords_used = rerecords_used + (1 if existing_ref else 0)
        audio_refs[template.module_id] = {
            "module_id": template.module_id,
            "gcs_uri": voice_uri,
            "transcription_job_id": job_id,
            "transcription_status": transcription_status,
            "transcription_error": None,
            "transcription_text": None,
            "transcription_submitted_at": submitted_at,
            "transcription_completed_at": None,
            "duration_seconds": duration_seconds,
            "file_size_bytes": file_size,
            "recorded_at": now.isoformat(),
            "actor_chat_id": actor_chat_id,
            "rerecords_used": new_rerecords_used,
            "superseded_job_ids": superseded_jobs,
        }
        if transcription_status == TRANSCRIPTION_STATUS_UNAVAILABLE:
            self._log_audit(
                tenant_id=report.tenant_id,
                site_id=report.site_id,
                actor_id=actor_id,
                action="cadence_stt_transcription",
                status="failed",
                message="transcription_unavailable",
                payload={
                    "shift_report_id": report.shift_report_id,
                    "section_id": section.section_id,
                    "module_id": template.module_id,
                    "voice_gcs_uri": voice_uri,
                    "duration_seconds": duration_seconds,
                },
            )

        updated_section = _apply_module_answer_to_section(
            section,
            answer,
            audio_refs_json=audio_refs,
        )
        self._section_store.update(updated_section)

        updated_report = _apply_module_answer_to_report(report, updated_section, answer)
        if updated_report != report:
            self._report_store.update(updated_report)

        if transcription_status == TRANSCRIPTION_STATUS_UNAVAILABLE:
            self._set_session_override(
                actor_chat_id=actor_chat_id,
                report=report,
                section=section,
                override_module_id=template.module_id,
                now=now,
            )
            self._send_dm(actor_chat_id, VOICE_TRANSCRIPTION_FALLBACK)
            return {
                "status": "voice_unavailable",
                "shift_report_id": report.shift_report_id,
                "module_id": template.module_id,
            }

        buttons = None
        if (
            voice_settings["allow_rerecord"]
            and voice_settings["max_rerecords_per_module"] > new_rerecords_used
        ):
            buttons = [
                [
                    TelegramInlineButton(
                        text="Re-record",
                        callback_data=build_shift_report_rerecord_callback(
                            shift_report_id=report.shift_report_id,
                            section_id=section.section_id,
                            module_id=template.module_id,
                        ),
                    )
                ]
            ]
        self._send_dm_with_buttons(
            actor_chat_id,
            "Voice note received. Transcribing now — you can keep going.",
            buttons,
        )

        prompt_result = None
        if override_used:
            self._set_session_override(
                actor_chat_id=actor_chat_id,
                report=report,
                section=section,
                override_module_id=None,
                now=now,
            )
            prompt_result = self._prompt_next_module(
                report=updated_report,
                section=updated_section,
                actor_chat_id=actor_chat_id,
                now=now,
            )
        else:
            next_index = module_index + 1
            self._set_session_module_index(
                actor_chat_id=actor_chat_id,
                report=report,
                section=section,
                module_index=next_index,
                now=now,
            )
            prompt_result = self._prompt_next_module(
                report=updated_report,
                section=updated_section,
                actor_chat_id=actor_chat_id,
                now=now,
                module_index=next_index,
            )

        response = {
            "status": "voice_answered",
            "shift_report_id": report.shift_report_id,
            "module_id": template.module_id,
        }
        if prompt_result:
            response["prompt"] = prompt_result
        return response

    def _prompt_next_module(
        self,
        *,
        report: ShiftReportInstance,
        section: ShiftReportSection,
        actor_chat_id: str,
        now: datetime,
        module_index: int | None = None,
    ) -> dict[str, Any] | None:
        modules = self._resolve_module_templates(report.tenant_id, report.site_id)
        if not modules:
            self._send_dm(actor_chat_id, "No shift report modules are configured.")
            return {"status": "no_modules", "shift_report_id": report.shift_report_id}

        answers = _normalise_module_answers(section.module_answers_json)
        resolved_index = module_index
        if resolved_index is None:
            session = self._session_store.peek(report.tenant_id, actor_chat_id)
            if session and session.shift_report_id == report.shift_report_id:
                resolved_index = session.module_index
            if resolved_index is None:
                resolved_index = _next_unanswered_module_index(modules, answers)
        if resolved_index is None:
            resolved_index = len(modules)

        if resolved_index >= len(modules):
            return self._send_final_review(
                report=report,
                section=section,
                actor_chat_id=actor_chat_id,
            )

        template = modules[resolved_index]
        metrics_snapshot = self._resolve_metrics_snapshot(report, template)
        prompt = build_module_prompt(template, metrics=metrics_snapshot)
        self._send_dm(actor_chat_id, prompt)
        self._set_session_module_index(
            actor_chat_id=actor_chat_id,
            report=report,
            section=section,
            module_index=resolved_index,
            now=now,
        )
        return {
            "status": "prompted",
            "shift_report_id": report.shift_report_id,
            "module_id": template.module_id,
            "response_type": template.response_type,
        }

    def _resolve_module_templates(
        self,
        tenant_id: str,
        site_id: str,
    ) -> list[ShiftReportModuleTemplate]:
        try:
            config = self._cadence_config_provider(tenant_id, site_id)
            module_ids = resolve_shift_report_module_ids(config)
        except Exception:
            module_ids = [
                "service_overview",
                "ops_issues",
                "boh_quality",
                "followups_actions",
            ]
        templates: list[ShiftReportModuleTemplate] = []
        for module_id in module_ids:
            template = MODULE_LIBRARY.get(module_id)
            if template:
                templates.append(template)
        return templates

    def _resolve_metrics_snapshot(
        self,
        report: ShiftReportInstance,
        template: ShiftReportModuleTemplate,
    ) -> ShiftReportMetricsSnapshot | None:
        if not template.uses_metrics or not self._metrics_provider:
            return None
        try:
            snapshot = self._metrics_provider(
                report.tenant_id,
                report.site_id,
                report.service_date,
                report.service_name,
            )
            return snapshot
        except Exception:
            return None

    def _set_session_module_index(
        self,
        *,
        actor_chat_id: str,
        report: ShiftReportInstance,
        section: ShiftReportSection,
        module_index: int,
        now: datetime,
    ) -> None:
        existing = self._session_store.peek(report.tenant_id, actor_chat_id)
        override_module_id = existing.override_module_id if existing else None
        session = ShiftReportSession(
            tenant_id=report.tenant_id,
            actor_id=actor_chat_id,
            shift_report_id=report.shift_report_id,
            section_id=section.section_id,
            state=SECTION_STATUS_IN_PROGRESS,
            started_at=now,
            module_index=module_index,
            override_module_id=override_module_id,
        )
        self._session_store.start(session)

    def _set_session_override(
        self,
        *,
        actor_chat_id: str,
        report: ShiftReportInstance,
        section: ShiftReportSection,
        override_module_id: str | None,
        now: datetime,
    ) -> None:
        existing = self._session_store.peek(report.tenant_id, actor_chat_id)
        module_index = existing.module_index if existing else 0
        session = ShiftReportSession(
            tenant_id=report.tenant_id,
            actor_id=actor_chat_id,
            shift_report_id=report.shift_report_id,
            section_id=section.section_id,
            state=SECTION_STATUS_IN_PROGRESS,
            started_at=now,
            module_index=module_index,
            override_module_id=override_module_id,
        )
        self._session_store.start(session)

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
        self._ensure_session(
            actor_id,
            report.tenant_id,
            report.shift_report_id,
            section.section_id,
            now,
        )
        prompt_result = self._prompt_next_module(
            report=updated_report,
            section=updated_section,
            actor_chat_id=actor_id,
            now=now,
        )
        response = {"status": "started", "shift_report_id": report.shift_report_id}
        if prompt_result:
            response["prompt"] = prompt_result
        return response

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

        modules = self._resolve_module_templates(report.tenant_id, report.site_id)
        section_answers = _normalise_module_answers(section.module_answers_json)
        missing_index = _next_unanswered_module_index(modules, section_answers)
        if missing_index is not None:
            self._send_dm(actor_id, "Please finish the remaining modules before submitting.")
            prompt_result = self._prompt_next_module(
                report=report,
                section=section,
                actor_chat_id=actor_id,
                now=now,
                module_index=missing_index,
            )
            response = {"status": "incomplete", "shift_report_id": report.shift_report_id}
            if prompt_result:
                response["prompt"] = prompt_result
            return response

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
            sections = self._section_store.list_by_shift_report(
                report.tenant_id,
                report.shift_report_id,
            )
            submitted = {
                sec.section_type for sec in sections if sec.status == SECTION_STATUS_SUBMITTED
            }
            if required.issubset(submitted):
                module_answers = {
                    sec.section_type: _normalise_module_answers(sec.module_answers_json)
                    for sec in sections
                }
                followups_text = _combine_followups(sections)
                evidence_bundle = _build_shift_report_evidence_bundle(
                    report.shift_report_id,
                    module_answers,
                    now,
                )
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
                    module_answers_json=module_answers,
                    followups_text=followups_text,
                    evidence_bundle_json=evidence_bundle,
                )
        else:
            module_answers = _normalise_module_answers(updated_section.module_answers_json)
            followups_text = updated_section.followups_text
            evidence_bundle = _build_shift_report_evidence_bundle(
                report.shift_report_id,
                {"single": module_answers},
                now,
            )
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
                module_answers_json=module_answers,
                followups_text=followups_text,
                evidence_bundle_json=evidence_bundle,
            )
        if updated_report != report:
            self._report_store.update(updated_report)
            submitted_sections = (
                [sec for sec in sections if sec.status == SECTION_STATUS_SUBMITTED]
                if report.template_mode == "foh_boh_split"
                else [updated_section]
            )
            self._handle_final_submission(
                report=updated_report,
                sections=submitted_sections,
                now=now,
                missing_sections=[],
            )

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

    def _resolve_voice_settings(self, tenant_id: str, site_id: str) -> dict[str, Any]:
        defaults = {
            "enabled": True,
            "allow_rerecord": True,
            "max_rerecords_per_module": 1,
            "stt_timeout_seconds": 60,
            "max_single_clip_seconds": 60,
        }
        try:
            config = self._cadence_config_provider(tenant_id, site_id)
        except Exception:
            return defaults
        shift_reports = config.get("shift_reports") if isinstance(config, Mapping) else None
        voice = shift_reports.get("voice") if isinstance(shift_reports, Mapping) else None
        if not isinstance(voice, Mapping):
            return defaults
        enabled = bool(voice.get("enabled", defaults["enabled"]))
        allow_rerecord = bool(voice.get("allow_rerecord", defaults["allow_rerecord"]))
        max_rerecords = _safe_int(
            voice.get("max_rerecords_per_module"),
            defaults["max_rerecords_per_module"],
        )
        timeout = _safe_int(voice.get("stt_timeout_seconds"), defaults["stt_timeout_seconds"])
        max_single_clip = _safe_int(
            voice.get("max_single_clip_seconds"),
            defaults["max_single_clip_seconds"],
        )
        return {
            "enabled": enabled,
            "allow_rerecord": allow_rerecord,
            "max_rerecords_per_module": max(max_rerecords, 0),
            "stt_timeout_seconds": max(timeout, 1),
            "max_single_clip_seconds": max(max_single_clip, 1),
        }

    def _resolve_rewrite_settings(self, tenant_id: str, site_id: str) -> dict[str, Any]:
        defaults = {
            "enabled": False,
            "max_output_tokens": DEFAULT_REWRITE_MAX_OUTPUT_TOKENS,
        }
        try:
            config = self._cadence_config_provider(tenant_id, site_id)
        except Exception:
            return defaults
        shift_reports = config.get("shift_reports") if isinstance(config, Mapping) else None
        rewrite = shift_reports.get("rewrite") if isinstance(shift_reports, Mapping) else None
        if not isinstance(rewrite, Mapping):
            return defaults
        enabled = bool(rewrite.get("enabled", defaults["enabled"]))
        max_output_tokens = _safe_int(
            rewrite.get("max_output_tokens"),
            defaults["max_output_tokens"],
        )
        return {
            "enabled": enabled,
            "max_output_tokens": max(max_output_tokens, 1),
        }

    def _rewrite_response_text(
        self,
        *,
        tenant_id: str,
        site_id: str,
        response_text: str,
        response_type: str,
        settings: Mapping[str, Any],
    ) -> tuple[str, dict[str, Any]]:
        if not settings.get("enabled", False):
            return response_text, {"status": "disabled"}
        if not self._llm_client:
            return response_text, {"status": "missing_client"}
        prompt = _build_rewrite_prompt(response_text, response_type)
        try:
            llm_response = self._llm_client.generate(
                prompt,
                max_output_tokens=_safe_int(
                    settings.get("max_output_tokens"),
                    DEFAULT_REWRITE_MAX_OUTPUT_TOKENS,
                ),
            )
        except LlmClientError as exc:
            return response_text, {"status": "error", "error": str(exc)}
        rewritten = llm_response.output_text.strip()
        if not rewritten:
            return response_text, {"status": "empty", "model": llm_response.model}
        if response_type == "actions" and not _parse_followup_bullets(rewritten):
            return response_text, {
                "status": "fallback",
                "model": llm_response.model,
                "error": "no_actions_parsed",
            }
        usage = llm_response.usage
        return rewritten, {
            "status": "rewritten",
            "model": llm_response.model,
            "usage": {
                "prompt_tokens": usage.prompt_tokens,
                "completion_tokens": usage.completion_tokens,
                "total_tokens": usage.total_tokens,
            },
        }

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
        existing = self._session_store.peek(tenant_id, actor_id)
        module_index = 0
        override_module_id = None
        if (
            existing
            and existing.shift_report_id == shift_report_id
            and existing.section_id == section_id
        ):
            module_index = existing.module_index
            override_module_id = existing.override_module_id
        session = ShiftReportSession(
            tenant_id=tenant_id,
            actor_id=actor_id,
            shift_report_id=shift_report_id,
            section_id=section_id,
            state=SECTION_STATUS_CLAIMED,
            started_at=now,
            module_index=module_index,
            override_module_id=override_module_id,
        )
        self._session_store.start(session)

    def _send_final_review(
        self,
        *,
        report: ShiftReportInstance,
        section: ShiftReportSection,
        actor_chat_id: str,
    ) -> dict[str, Any]:
        modules = self._resolve_module_templates(report.tenant_id, report.site_id)
        if not modules:
            self._send_dm(actor_chat_id, "No shift report modules are configured.")
            return {"status": "no_modules", "shift_report_id": report.shift_report_id}

        answers = _normalise_module_answers(section.module_answers_json)
        audio_refs = _normalise_audio_refs(section.audio_refs_json)
        review_text = _build_review_text(
            report=report,
            section=section,
            modules=modules,
            answers=answers,
        )
        voice_settings = self._resolve_voice_settings(report.tenant_id, report.site_id)
        buttons = _build_review_buttons(
            report=report,
            section=section,
            modules=modules,
            audio_refs=audio_refs,
            voice_settings=voice_settings,
        )
        self._send_dm_with_buttons(actor_chat_id, review_text, buttons)
        return {"status": "review_sent", "shift_report_id": report.shift_report_id}

    def _send_dm(self, actor_id: str, text: str) -> None:
        if not self._telegram:
            return
        prepared = shared_builder().prepare(text)
        try:
            self._telegram.send_message(chat_id=str(actor_id), text=prepared)
        except Exception:
            return

    def _send_dm_with_buttons(
        self,
        actor_id: str,
        text: str,
        buttons: list[list[TelegramInlineButton]] | None,
    ) -> None:
        if not self._telegram:
            return
        prepared = shared_builder().prepare(text)
        try:
            self._telegram.send_message(
                chat_id=str(actor_id),
                text=prepared,
                reply_markup=buttons,
            )
        except Exception:
            return

    def _send_group_message(self, chat_id: str | None, text: str) -> None:
        if not chat_id or not self._telegram:
            return
        prepared = shared_builder().prepare(text)
        try:
            self._telegram.send_message(chat_id=str(chat_id), text=prepared)
        except Exception:
            return

    def _handle_final_submission(
        self,
        *,
        report: ShiftReportInstance,
        sections: list[ShiftReportSection],
        now: datetime,
        missing_sections: list[str],
    ) -> None:
        summary = _build_shift_report_summary(
            report=report,
            sections=sections,
            missing_sections=missing_sections,
        )
        summary_recipients = self._send_shift_report_summary(
            report=report,
            summary=summary,
        )
        if missing_sections:
            self._notify_gm_partial(
                report=report,
                missing_sections=missing_sections,
                summary_recipient_ids=summary_recipients,
            )
        self._emit_shift_report_event(
            report=report,
            sections=sections,
            summary=summary,
            now=now,
            missing_sections=missing_sections,
        )
        self._log_audit(
            tenant_id=report.tenant_id,
            site_id=report.site_id,
            actor_id=report.created_by_user_id,
            action="shift_report_finalised",
            status="partial" if missing_sections else "success",
            message=None,
            payload={
                "shift_report_id": report.shift_report_id,
                "status": report.status,
                "missing_sections": missing_sections,
            },
        )

    def _send_shift_report_summary(
        self,
        *,
        report: ShiftReportInstance,
        summary: str,
    ) -> set[str]:
        sent: set[str] = set()
        group_chat_id = self._resolve_summary_group_chat_id(report.tenant_id, report.site_id)
        if group_chat_id:
            self._send_group_message(group_chat_id, summary)
            return sent
        roles = self._resolve_circulation_roles(report.tenant_id, report.site_id)
        for role in roles:
            bindings = self._identity_store.find_all_by_role(
                tenant_id=report.tenant_id,
                role=role,
                site_id=report.site_id,
            )
            for binding in bindings:
                if binding.telegram_user_id in sent:
                    continue
                self._send_dm(binding.telegram_user_id, summary)
                sent.add(binding.telegram_user_id)
        return sent

    def _notify_gm_partial(
        self,
        *,
        report: ShiftReportInstance,
        missing_sections: list[str],
        summary_recipient_ids: set[str],
    ) -> None:
        gm_binding = self._identity_store.find_first_by_role(
            tenant_id=report.tenant_id,
            role="GM",
            site_id=report.site_id,
        )
        if not gm_binding:
            return
        if gm_binding.telegram_user_id in summary_recipient_ids:
            return
        label = ", ".join(section.upper() for section in missing_sections)
        message = (
            f"Shift report partial at deadline for {report.service_name} "
            f"{report.service_date.isoformat()}. Missing section(s): {label}."
        )
        self._send_dm(gm_binding.telegram_user_id, message)

    def _resolve_circulation_roles(self, tenant_id: str, site_id: str) -> list[str]:
        try:
            config = self._cadence_config_provider(tenant_id, site_id)
        except Exception:
            return []
        circulation = config.get("circulation") if isinstance(config, Mapping) else None
        circulation = circulation if isinstance(circulation, Mapping) else {}
        roles = circulation.get("shift_report_recipient_roles")
        if not isinstance(roles, list):
            return []
        return [str(role) for role in roles if isinstance(role, str) and role.strip()]

    def _resolve_summary_group_chat_id(self, tenant_id: str, site_id: str) -> str | None:
        if not self._chat_bindings:
            return None
        purposes = {purpose.lower() for purpose in SUMMARY_CHAT_PURPOSES}
        for binding in self._chat_bindings.list_all():
            if binding.tenant_id != tenant_id:
                continue
            if binding.site_id != site_id:
                continue
            if binding.provider != "telegram":
                continue
            if binding.chat_purpose.lower() in purposes:
                return binding.chat_id
        return None

    def _emit_shift_report_event(
        self,
        *,
        report: ShiftReportInstance,
        sections: list[ShiftReportSection],
        summary: str,
        now: datetime,
        missing_sections: list[str],
    ) -> None:
        if not self._event_store:
            return
        followups = _extract_followups(report, sections)
        payload: dict[str, Any] = {
            "schema": "hospo_os.shift_report_followups_envelope.v0_1",
            "source_type": "shift_report",
            "source_id": report.shift_report_id,
            "shift_report_id": report.shift_report_id,
            "site_id": report.site_id,
            "service_date": report.service_date.isoformat(),
            "service_name": report.service_name,
            "period": {
                "service_date": report.service_date.isoformat(),
                "service_name": report.service_name,
                "week_start_date": None,
            },
            "followups": followups,
            "context": {
                "report_summary": summary,
                "report_status": report.status,
                "missing_sections": missing_sections,
            },
            "to_agent": "action_hub",
        }
        event = EventLogEntry(
            event_id=str(uuid4()),
            event_type="shift_report.submitted",
            occurred_at=now,
            received_at=now,
            tenant_id=report.tenant_id,
            site_id=report.site_id,
            source_system="cadence_engine",
            source_record_id=report.shift_report_id,
            correlation_id=report.shift_report_id,
            idempotency_key=f"shift_report.submitted:{report.shift_report_id}",
            payload=payload,
        )
        self._event_store.record(event)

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


def build_shift_report_rerecord_callback(
    *,
    shift_report_id: str,
    section_id: str,
    module_id: str,
) -> str:
    encoded_report = quote(shift_report_id, safe="")
    encoded_section = quote(section_id, safe="")
    encoded_module = quote(module_id, safe="")
    return "|".join(
        [
            RERECORD_CALLBACK_PREFIX,
            encoded_report,
            encoded_section,
            encoded_module,
        ]
    )


def parse_shift_report_rerecord_callback(data: str) -> ShiftReportRerecordRequest | None:
    if not data or not data.startswith(RERECORD_CALLBACK_PREFIX + "|"):
        return None
    parts = data.split("|", 3)
    if len(parts) != 4:
        return None
    _prefix, report_id, section_id, module_id = parts
    report_id = unquote(report_id).strip()
    section_id = unquote(section_id).strip()
    module_id = unquote(module_id).strip()
    if not report_id or not section_id or not module_id:
        return None
    return ShiftReportRerecordRequest(
        shift_report_id=report_id,
        section_id=section_id,
        module_id=module_id,
    )


def build_shift_report_edit_callback(
    *,
    shift_report_id: str,
    section_id: str,
    module_id: str,
) -> str:
    encoded_report = quote(shift_report_id, safe="")
    encoded_section = quote(section_id, safe="")
    encoded_module = quote(module_id, safe="")
    return "|".join(
        [
            EDIT_CALLBACK_PREFIX,
            encoded_report,
            encoded_section,
            encoded_module,
        ]
    )


def parse_shift_report_edit_callback(data: str) -> ShiftReportEditRequest | None:
    if not data or not data.startswith(EDIT_CALLBACK_PREFIX + "|"):
        return None
    parts = data.split("|", 3)
    if len(parts) != 4:
        return None
    _prefix, report_id, section_id, module_id = parts
    report_id = unquote(report_id).strip()
    section_id = unquote(section_id).strip()
    module_id = unquote(module_id).strip()
    if not report_id or not section_id or not module_id:
        return None
    return ShiftReportEditRequest(
        shift_report_id=report_id,
        section_id=section_id,
        module_id=module_id,
    )


def build_shift_report_submit_callback(
    *,
    shift_report_id: str,
    section_id: str,
) -> str:
    encoded_report = quote(shift_report_id, safe="")
    encoded_section = quote(section_id, safe="")
    return "|".join(
        [
            SUBMIT_CALLBACK_PREFIX,
            encoded_report,
            encoded_section,
        ]
    )


def parse_shift_report_submit_callback(data: str) -> ShiftReportSubmitRequest | None:
    if not data or not data.startswith(SUBMIT_CALLBACK_PREFIX + "|"):
        return None
    parts = data.split("|", 2)
    if len(parts) != 3:
        return None
    _prefix, report_id, section_id = parts
    report_id = unquote(report_id).strip()
    section_id = unquote(section_id).strip()
    if not report_id or not section_id:
        return None
    return ShiftReportSubmitRequest(
        shift_report_id=report_id,
        section_id=section_id,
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


def _build_review_text(
    *,
    report: ShiftReportInstance,
    section: ShiftReportSection,
    modules: list[ShiftReportModuleTemplate],
    answers: Mapping[str, Any],
) -> str:
    header_label = {
        "single": "shift report",
        "foh": "FOH section",
        "boh": "BOH section",
    }.get(section.section_type, "shift report")
    lines = [
        (
            "Draft ready - review your "
            f"{header_label} for {report.service_name} {report.service_date.isoformat()}."
        ),
        "Tap Edit to update a module. Tap Submit when you're ready.",
        "",
    ]
    for index, template in enumerate(modules, start=1):
        answer = answers.get(template.module_id)
        response_text = _review_response_text(answer)
        response_text = _truncate_review_text(response_text)
        lines.append(f"{index}) {template.title}")
        lines.append(response_text)
        lines.append("")
    return "\n".join(line.rstrip() for line in lines).strip()


def _review_response_text(answer: Mapping[str, Any] | None) -> str:
    if not isinstance(answer, Mapping):
        return "No response captured yet."
    response_text = str(answer.get("response_text") or "").strip()
    if response_text:
        return response_text
    transcription_text = str(answer.get("transcription_text") or "").strip()
    if transcription_text:
        return transcription_text
    status = answer.get("transcription_status")
    if status == TRANSCRIPTION_STATUS_PENDING:
        return "Transcription pending..."
    if status in {TRANSCRIPTION_STATUS_FAILED, TRANSCRIPTION_STATUS_UNAVAILABLE}:
        return "Transcription failed. Tap Edit to add your response."
    return "No response captured yet."


def _truncate_review_text(text: str, limit: int = 500) -> str:
    if len(text) <= limit:
        return text
    suffix = "... (truncated)"
    if len(suffix) >= limit:
        return suffix[:limit]
    return f"{text[: limit - len(suffix)].rstrip()}{suffix}"


def _build_review_buttons(
    *,
    report: ShiftReportInstance,
    section: ShiftReportSection,
    modules: list[ShiftReportModuleTemplate],
    audio_refs: Mapping[str, Any],
    voice_settings: Mapping[str, Any],
) -> list[list[TelegramInlineButton]]:
    buttons: list[list[TelegramInlineButton]] = []
    for template in modules:
        row = [
            TelegramInlineButton(
                text=f"Edit {_shorten_button_label(template.title)}",
                callback_data=build_shift_report_edit_callback(
                    shift_report_id=report.shift_report_id,
                    section_id=section.section_id,
                    module_id=template.module_id,
                ),
            )
        ]
        if _review_rerecord_allowed(template, audio_refs.get(template.module_id), voice_settings):
            row.append(
                TelegramInlineButton(
                    text="Re-record",
                    callback_data=build_shift_report_rerecord_callback(
                        shift_report_id=report.shift_report_id,
                        section_id=section.section_id,
                        module_id=template.module_id,
                    ),
                )
            )
        buttons.append(row)

    submit_label = "Submit report"
    if section.section_type in {"foh", "boh"}:
        submit_label = f"Submit {section.section_type.upper()}"
    buttons.append(
        [
            TelegramInlineButton(
                text=submit_label,
                callback_data=build_shift_report_submit_callback(
                    shift_report_id=report.shift_report_id,
                    section_id=section.section_id,
                ),
            )
        ]
    )
    return buttons


def _shorten_button_label(text: str, max_len: int = 20) -> str:
    cleaned = text.strip()
    if len(cleaned) <= max_len:
        return cleaned
    return f"{cleaned[: max_len - 3].rstrip()}..."


def _review_rerecord_allowed(
    template: ShiftReportModuleTemplate,
    audio_ref: Any,
    voice_settings: Mapping[str, Any],
) -> bool:
    if not isinstance(voice_settings, Mapping):
        return False
    if not voice_settings.get("enabled", False):
        return False
    if not voice_settings.get("allow_rerecord", False):
        return False
    if not _voice_allowed_for_template(template):
        return False
    if not isinstance(audio_ref, Mapping):
        return False
    audio_uri = audio_ref.get("gcs_uri")
    if not isinstance(audio_uri, str) or not audio_uri.strip():
        return False
    rerecords_used = _safe_int(audio_ref.get("rerecords_used"), 0)
    max_rerecords = _safe_int(voice_settings.get("max_rerecords_per_module"), 0)
    return rerecords_used < max_rerecords


def _build_module_answer(
    *,
    template: ShiftReportModuleTemplate,
    response_text: str,
    response_text_raw: str | None = None,
    attachment_gcs_uris: list[str],
    metrics_snapshot: ShiftReportMetricsSnapshot | None,
    now: datetime,
    response_mode: str = TEXT_RESPONSE_MODE,
    voice_gcs_uri: str | None = None,
    transcription: Mapping[str, Any] | None = None,
    rewrite_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    answer: dict[str, Any] = {
        "module_id": template.module_id,
        "response_type": template.response_type,
        "response_text": response_text,
        "attachments": attachment_gcs_uris if template.allow_attachments else [],
        "entered_at": now.isoformat(),
        "response_mode": response_mode,
    }
    if response_text_raw is not None:
        answer["response_text_raw"] = response_text_raw
    if rewrite_meta is not None:
        answer["rewrite"] = dict(rewrite_meta)
    if response_mode == VOICE_RESPONSE_MODE and voice_gcs_uri:
        answer["audio_gcs_uri"] = voice_gcs_uri
        if transcription:
            answer["transcription_job_id"] = transcription.get("job_id")
            answer["transcription_status"] = transcription.get("status")
            answer["transcription_error"] = transcription.get("error")
            answer["transcription_text"] = transcription.get("text")
            answer["transcription_submitted_at"] = transcription.get("submitted_at")
            answer["transcription_completed_at"] = transcription.get("completed_at")
    if template.response_type == "actions":
        answer["bullets"] = _parse_followup_bullets(response_text)
    if template.uses_metrics:
        snapshot = metrics_snapshot or ShiftReportMetricsSnapshot(
            covers=None,
            sales_gbp=None,
            bookings=None,
            weather=None,
        )
        answer["metrics"] = snapshot.as_dict()
    return answer


def _build_rewrite_prompt(response_text: str, response_type: str) -> str:
    response_type = response_type.strip().lower() or "text"
    instructions = [
        "Rewrite the shift report response in clear, concise English.",
        "Do not add or remove facts. Preserve numbers, dates, and names.",
        "Keep the meaning the same. If it is already clear, keep it mostly unchanged.",
    ]
    if response_type == "actions":
        instructions.append(
            "Output one action per line. No extra commentary. Keep actions in the same order.",
        )
    prompt = "\n".join(instructions)
    return f"{prompt}\n\nResponse type: {response_type}\nOriginal response:\n{response_text}"


def _parse_followup_bullets(text: str) -> list[str]:
    lines: list[str] = []
    for raw_line in text.splitlines():
        cleaned = raw_line.strip()
        if not cleaned:
            continue
        if cleaned.startswith("-") or cleaned.startswith("*"):
            cleaned = cleaned[1:].strip()
        if cleaned:
            lines.append(cleaned)
    return lines


def _apply_module_answer_to_section(
    section: ShiftReportSection,
    answer: Mapping[str, Any],
    *,
    audio_refs_json: Mapping[str, Any] | None = None,
) -> ShiftReportSection:
    module_answers = _normalise_module_answers(section.module_answers_json)
    module_id = answer.get("module_id")
    if isinstance(module_id, str):
        module_answers[module_id] = dict(answer)
    followups_text = section.followups_text
    if answer.get("response_type") == "actions":
        response_text = answer.get("response_text")
        if isinstance(response_text, str):
            followups_text = response_text.strip()
    return ShiftReportSection(
        tenant_id=section.tenant_id,
        shift_report_id=section.shift_report_id,
        section_id=section.section_id,
        section_type=section.section_type,
        status=section.status,
        claimed_by_user_id=section.claimed_by_user_id,
        claimed_at=section.claimed_at,
        started_at=section.started_at,
        submitted_at=section.submitted_at,
        module_answers_json=module_answers,
        followups_text=followups_text,
        audio_refs_json=audio_refs_json if audio_refs_json is not None else section.audio_refs_json,
        prompt_chat_id=section.prompt_chat_id,
        claim_hold_mins=section.claim_hold_mins,
        claim_hold_notified_at=section.claim_hold_notified_at,
    )


def _apply_module_answer_to_report(
    report: ShiftReportInstance,
    section: ShiftReportSection,
    answer: Mapping[str, Any],
) -> ShiftReportInstance:
    section_answers = _normalise_module_answers(section.module_answers_json)
    module_answers: Mapping[str, Any]
    followups_text = report.followups_text
    if report.template_mode == "foh_boh_split":
        existing: dict[str, Any] = {}
        if isinstance(report.module_answers_json, Mapping):
            existing = dict(report.module_answers_json)
        existing[section.section_type] = section_answers
        module_answers = existing
    else:
        module_answers = section_answers
        if answer.get("response_type") == "actions" and section.followups_text:
            followups_text = section.followups_text
    return ShiftReportInstance(
        tenant_id=report.tenant_id,
        shift_report_id=report.shift_report_id,
        site_id=report.site_id,
        service_date=report.service_date,
        service_name=report.service_name,
        template_mode=report.template_mode,
        status=report.status,
        created_at=report.created_at,
        created_by_user_id=report.created_by_user_id,
        submitted_at=report.submitted_at,
        module_answers_json=module_answers,
        followups_text=followups_text,
        evidence_bundle_json=report.evidence_bundle_json,
    )


def _normalise_module_answers(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    if isinstance(payload, Mapping):
        normalised: dict[str, Any] = {}
        for key, value in payload.items():
            if isinstance(value, Mapping):
                normalised[str(key)] = dict(value)
            else:
                normalised[str(key)] = value
        return normalised
    return {}


def _normalise_audio_refs(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    if isinstance(payload, Mapping):
        normalised: dict[str, Any] = {}
        for key, value in payload.items():
            if isinstance(value, Mapping):
                normalised[str(key)] = dict(value)
            else:
                normalised[str(key)] = value
        return normalised
    return {}


def _voice_allowed_for_template(template: ShiftReportModuleTemplate) -> bool:
    return template.response_type in {"text", "actions"}


def _safe_int(value: Any, default: int) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value)
    return default


def _is_answer_complete(answer: Mapping[str, Any] | None) -> bool:
    if not isinstance(answer, Mapping):
        return False
    text = answer.get("response_text")
    if answer.get("response_mode") == VOICE_RESPONSE_MODE:
        audio_uri = answer.get("audio_gcs_uri")
        status = answer.get("transcription_status")
        if isinstance(audio_uri, str) and audio_uri.strip():
            if status in {TRANSCRIPTION_STATUS_FAILED, TRANSCRIPTION_STATUS_UNAVAILABLE} and not (
                isinstance(text, str) and text.strip()
            ):
                return False
            return True
    if isinstance(text, str) and text.strip():
        return True
    return False


def _next_unanswered_module_index(
    modules: list[ShiftReportModuleTemplate],
    answers: Mapping[str, Any],
) -> int | None:
    for index, template in enumerate(modules):
        answer = answers.get(template.module_id)
        if not _is_answer_complete(answer):
            return index
    return None


def _combine_followups(sections: list[ShiftReportSection]) -> str | None:
    entries: list[str] = []
    for section in sections:
        if section.status != SECTION_STATUS_SUBMITTED:
            continue
        if not section.followups_text:
            continue
        label = section.section_type.upper()
        entries.append(f"{label}: {section.followups_text.strip()}")
    if not entries:
        return None
    if len(entries) == 1:
        return entries[0].split(": ", 1)[1]
    return "\n".join(entries)


def _build_shift_report_evidence_bundle(
    shift_report_id: str,
    module_answers_by_section: Mapping[str, Mapping[str, Any]],
    now: datetime,
) -> dict[str, Any]:
    attachments: list[str] = []
    metric_sources: list[dict[str, Any]] = []
    metrics: dict[str, Any] = {}
    for section_id, answers in module_answers_by_section.items():
        for module_id, answer in answers.items():
            if not isinstance(answer, Mapping):
                continue
            module_attachments = answer.get("attachments")
            if isinstance(module_attachments, list):
                for uri in module_attachments:
                    if isinstance(uri, str) and uri.strip():
                        attachments.append(uri)
            audio_uri = answer.get("audio_gcs_uri")
            if isinstance(audio_uri, str) and audio_uri.strip():
                attachments.append(audio_uri)
            metrics_payload = answer.get("metrics")
            if isinstance(metrics_payload, Mapping):
                metrics_key = f"{section_id}:{module_id}"
                metrics[metrics_key] = dict(metrics_payload)
                sources = metrics_payload.get("sources")
                if isinstance(sources, list):
                    for source in sources:
                        if isinstance(source, Mapping):
                            metric_sources.append(dict(source))
    attachment_links = [{"type": "gcs_uri", "uri": uri} for uri in attachments]
    return {
        "source_record_ids": [shift_report_id],
        "attachment_gcs_uris": attachments,
        "evidence_links": attachment_links,
        "metric_sources": metric_sources,
        "metrics": metrics,
        "generated_at": now.isoformat(),
    }


def _extract_followups(
    report: ShiftReportInstance,
    sections: list[ShiftReportSection],
) -> list[dict[str, Any]]:
    followups: list[dict[str, Any]] = []
    sorted_sections = sorted(sections, key=lambda section: section.section_type)
    for section in sorted_sections:
        answers = _normalise_module_answers(section.module_answers_json)
        answer = answers.get("followups_actions")
        if not isinstance(answer, Mapping):
            continue
        bullets = answer.get("bullets")
        if not isinstance(bullets, list):
            bullets = _parse_followup_bullets(str(answer.get("response_text") or ""))
        attachments = _build_followup_attachments(answer)
        created_at = answer.get("entered_at")
        if not isinstance(created_at, str) and section.submitted_at:
            created_at = section.submitted_at.isoformat()
        for index, bullet in enumerate(bullets):
            if not isinstance(bullet, str):
                continue
            cleaned = bullet.strip()
            if not cleaned:
                continue
            bullet_id = _followup_bullet_id(
                report.shift_report_id,
                section.section_type,
                index,
                cleaned,
            )
            followups.append(
                {
                    "bullet_id": bullet_id,
                    "followup_bullet_id": bullet_id,
                    "bullet_index": index + 1,
                    "bullet_text": cleaned,
                    "text": cleaned,
                    "entered_by_user_id": section.claimed_by_user_id,
                    "section_type": section.section_type,
                    "created_at": created_at,
                    "captured_at_utc": created_at,
                    "attachments": attachments,
                }
            )
    return followups


def _build_followup_attachments(answer: Mapping[str, Any]) -> list[dict[str, Any]]:
    attachments = answer.get("attachments")
    if not isinstance(attachments, list):
        return []
    payloads: list[dict[str, Any]] = []
    for uri in attachments:
        if not isinstance(uri, str) or not uri.strip():
            continue
        payloads.append(
            {
                "attachment_id": _followup_attachment_id(uri),
                "source": "SHIFT_REPORT",
                "storage_uri": uri,
            }
        )
    return payloads


def _followup_attachment_id(uri: str) -> str:
    base = f"shift_report_attachment:{uri.strip()}"
    return f"att_{uuid5(NAMESPACE_URL, base).hex}"


def _followup_bullet_id(
    shift_report_id: str,
    section_type: str,
    index: int,
    text: str,
) -> str:
    normalized = " ".join(text.lower().split())
    base = f"{shift_report_id}:{section_type}:{index}:{normalized}"
    return f"fu_{uuid5(NAMESPACE_URL, base).hex}"


def _build_shift_report_summary(
    *,
    report: ShiftReportInstance,
    sections: list[ShiftReportSection],
    missing_sections: list[str],
) -> str:
    status_label = "PARTIAL" if missing_sections else "SUBMITTED"
    lines = [
        f"Shift report {status_label}: {report.service_name} {report.service_date.isoformat()}",
        f"Site: {report.site_id}",
    ]
    metrics_line = _metrics_summary_line(sections)
    if metrics_line:
        lines.append(metrics_line)
    if missing_sections:
        label = ", ".join(section.upper() for section in missing_sections)
        lines.append(f"Missing section(s): {label}")
    followups = _extract_followups(report, sections)
    if followups:
        lines.append(f"Follow ups ({len(followups)}):")
        for item in followups[:MAX_SUMMARY_FOLLOWUPS]:
            section_label = item.get("section_type")
            prefix = ""
            if section_label and str(section_label).lower() != "single":
                prefix = f"{str(section_label).upper()}: "
            text = _truncate_text(str(item.get("bullet_text") or ""), MAX_SUMMARY_BULLET_LEN)
            lines.append(f"- {prefix}{text}")
    else:
        lines.append("Follow ups: none")
    return "\n".join(lines)


def _metrics_summary_line(sections: list[ShiftReportSection]) -> str | None:
    for section in sorted(sections, key=lambda item: item.section_type):
        answers = _normalise_module_answers(section.module_answers_json)
        for answer in answers.values():
            if not isinstance(answer, Mapping):
                continue
            metrics = answer.get("metrics")
            if not isinstance(metrics, Mapping):
                continue
            covers = _format_metric(metrics.get("covers"))
            sales = _format_metric(metrics.get("sales_gbp"))
            bookings = _format_metric(metrics.get("bookings"))
            weather = _format_metric(metrics.get("weather"))
            return f"Covers: {covers} | Sales: {sales} | Bookings: {bookings} | Weather: {weather}"
    return None


def _format_metric(value: Any) -> str:
    if value is None:
        return "n/a"
    return str(value)


def _truncate_text(text: str, max_len: int) -> str:
    if len(text) <= max_len:
        return text
    return text[: max_len - 3].rstrip() + "..."
