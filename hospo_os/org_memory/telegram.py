from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping
from uuid import uuid4

from hospo_os.action_hub.candidates import Candidate, CandidateStore, new_candidate_id
from hospo_os.action_hub.task_drafts import (
    TaskDraft,
    TaskDraftStore,
    build_expires_at,
    new_draft_id,
)
from hospo_os.action_hub.telegram_confirmation import (
    build_confirmation_buttons,
    build_task_card_preview,
)
from hospo_os.auth.identity import IdentityStore, UnboundUserError, UserBinding
from hospo_os.auth.rbac import UserContext
from hospo_os.llm.gemini import LlmClient, LlmClientError
from hospo_os.llm.validator import LlmValidationError, validate_with_repair
from hospo_os.org_memory.answers import (
    InMemoryOrgMemoryAnswerStore,
    OrgMemoryAnswerRecord,
    OrgMemoryAnswerStore,
)
from hospo_os.org_memory.documents import OrgMemoryDocumentStore, generate_org_memory_signed_url
from hospo_os.org_memory.feedback import (
    InMemoryOrgMemoryFeedbackStore,
    OrgMemoryFeedbackRecord,
    OrgMemoryFeedbackStore,
)
from hospo_os.org_memory.retrieval import (
    OrgMemoryRetrievalFilters,
    OrgMemoryRetrievalService,
    RetrievalSettings,
)
from hospo_os.storage.gcs import GcsClient
from hospo_os.telegram.client import TelegramClient, TelegramInlineButton

NO_EVIDENCE_TEXT = "I don't know (no evidence found in your Hospo-OS knowledge base)."
DEFAULT_SIGNED_URL_TTL_SECONDS = 3600
DEFAULT_MAX_ANSWER_CHARS = 2200
DEFAULT_MAX_OUTPUT_TOKENS = 600
DEFAULT_FEEDBACK_CHANNEL = "telegram"
DEFAULT_TASK_DRAFT_EXPIRY_DAYS = 1

SCHEMA_PATH = (
    Path(__file__).resolve().parents[2] / "docs" / "schemas" / "org_memory_llm_answer.schema.json"
)

ASK_COMMANDS = {"/ask", "/search", "/sop"}
FILTER_KEYS = {"site", "source", "from", "to"}
ORG_MEMORY_CALLBACK_PREFIX = "org_memory"
ORG_MEMORY_TASK_SOURCE_TYPE = "org_memory_answer"

SOURCE_FILTER_MAP = {
    "uploaded_docs": "uploaded_doc",
    "uploaded_doc": "uploaded_doc",
    "shift_reports": "shift_report",
    "shift_report": "shift_report",
    "weekly_reviews": "weekly_review",
    "weekly_review": "weekly_review",
    "tasks": "task",
    "task": "task",
    "forecasts": "forecast",
    "forecast": "forecast",
    "finance_docs": "finance_doc",
    "finance_doc": "finance_doc",
}

ALLOWED_LLM_SOURCE_TYPES = {
    "uploaded_doc",
    "shift_report",
    "weekly_review",
    "task",
    "forecast_note",
}
LLM_SOURCE_TYPE_MAP = {
    "forecast": "forecast_note",
}

HELPFUL_ACTION = "helpful"
UNHELPFUL_ACTION = "unhelpful"
CREATE_GAP_ACTION = "create_gap"
CREATE_TASK_ACTION = "create_task"
ORG_MEMORY_CANCEL_ACTION = "cancel"


@dataclass(frozen=True)
class OrgMemoryAskCommand:
    command: str
    query: str
    site_id: str | None
    source_types: tuple[str, ...] | None
    start_at: datetime | None
    end_at: datetime | None


@dataclass(frozen=True)
class OrgMemoryEvidence:
    chunk_id: str
    source_type: str
    source_id: str
    doc_id: str
    doc_version: int
    title: str
    excerpt: str
    doc_gs_uri: str | None
    doc_allowed_roles: tuple[str, ...] | None
    doc_file_name: str | None


@dataclass(frozen=True)
class OrgMemoryAnswer:
    text: str
    llm_used: bool


class OrgMemoryClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class OrgMemoryTelegramService:
    def __init__(
        self,
        *,
        telegram_client: TelegramClient,
        identity_store: IdentityStore,
        retrieval_service: OrgMemoryRetrievalService,
        document_store: OrgMemoryDocumentStore,
        gcs: GcsClient,
        config_provider: Callable[[str, str | None], Mapping[str, Any]],
        llm_client: LlmClient | None = None,
        schema: Mapping[str, Any] | None = None,
        signed_url_ttl_seconds: int = DEFAULT_SIGNED_URL_TTL_SECONDS,
        clock: OrgMemoryClock | None = None,
        answer_store: OrgMemoryAnswerStore | None = None,
        feedback_store: OrgMemoryFeedbackStore | None = None,
        candidate_store: CandidateStore | None = None,
        task_draft_store: TaskDraftStore | None = None,
    ) -> None:
        self._telegram = telegram_client
        self._identity_store = identity_store
        self._retrieval = retrieval_service
        self._documents = document_store
        self._gcs = gcs
        self._config_provider = config_provider
        self._llm_client = llm_client
        self._schema = dict(schema) if schema is not None else load_llm_answer_schema()
        self._signed_url_ttl_seconds = signed_url_ttl_seconds
        self._clock = clock or OrgMemoryClock()
        self._answer_store = answer_store or InMemoryOrgMemoryAnswerStore()
        self._feedback_store = feedback_store or InMemoryOrgMemoryFeedbackStore()
        self._candidate_store = candidate_store
        self._task_draft_store = task_draft_store

    def handle_command(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        actor_id: str | None,
        chat_id: str | None,
        text: str | None,
    ) -> dict[str, Any] | None:
        if not text or not actor_id:
            return None
        parsed = parse_ask_command(text)
        if parsed is None:
            return None

        try:
            binding = self._identity_store.require_binding(tenant_id, actor_id)
        except UnboundUserError:
            self._telegram.send_message(
                chat_id=chat_id or actor_id,
                text="That user is not onboarded.",
            )
            return {"status": "denied", "reason": "unbound_user"}

        resolved_site_id = _resolve_site_id(parsed.site_id, site_id, binding)
        if parsed.site_id and not _binding_allows_site(binding, parsed.site_id):
            self._telegram.send_message(
                chat_id=chat_id or actor_id,
                text="You are not allowed to access that site.",
            )
            return {"status": "denied", "reason": "site_forbidden"}
        if not resolved_site_id:
            self._telegram.send_message(
                chat_id=chat_id or actor_id,
                text="Please specify a site to search.",
            )
            return {"status": "denied", "reason": "missing_site"}
        if not parsed.query:
            self._telegram.send_message(
                chat_id=chat_id or actor_id,
                text="Usage: /ask <question>",
            )
            return {"status": "invalid", "reason": "missing_query"}

        config = dict(self._config_provider(tenant_id, resolved_site_id) or {})
        if not _is_org_memory_enabled(config):
            self._telegram.send_message(
                chat_id=chat_id or actor_id,
                text="Org memory is disabled for this site.",
            )
            return {"status": "disabled", "reason": "org_memory_disabled"}

        user = UserContext(
            tenant_id=binding.tenant_id,
            user_id=binding.hospo_user_id,
            roles=binding.roles,
            site_ids=binding.site_ids,
            active=binding.active,
        )

        filters = OrgMemoryRetrievalFilters(
            site_id=resolved_site_id,
            source_types=parsed.source_types,
            start_at=parsed.start_at,
            end_at=parsed.end_at,
        )
        now = self._clock.now()
        result = self._retrieval.retrieve(
            tenant_id=tenant_id,
            user=user,
            query_text=parsed.query,
            filters=filters,
            config=config,
            now=now,
        )
        answer_id = uuid4().hex
        query_id = result.retrieval_id

        max_sources = _safe_max_sources(config, len(result.results))
        evidence = self._build_evidence(result.results, tenant_id, max_sources)
        evidence_summary = _build_evidence_summary(evidence)
        evidence_bundle = _build_evidence_bundle(evidence)
        if not evidence:
            self._answer_store.record(
                OrgMemoryAnswerRecord(
                    tenant_id=tenant_id,
                    answer_id=answer_id,
                    query_id=query_id,
                    site_id=resolved_site_id,
                    user_id=binding.hospo_user_id,
                    channel=DEFAULT_FEEDBACK_CHANNEL,
                    question_text=parsed.query,
                    answer_text=None,
                    status="no_evidence",
                    evidence_summary=evidence_summary,
                    evidence_bundle=evidence_bundle,
                    created_at=now,
                    metadata={"evidence_count": 0},
                )
            )
            self._send_no_evidence(
                chat_id or actor_id,
                answer_id=answer_id,
                config=config,
            )
            return {
                "status": "no_evidence",
                "evidence_count": 0,
                "answer_id": answer_id,
                "query_id": query_id,
            }

        answer = self._build_answer(parsed.query, evidence, config, binding.roles)
        self._answer_store.record(
            OrgMemoryAnswerRecord(
                tenant_id=tenant_id,
                answer_id=answer_id,
                query_id=query_id,
                site_id=resolved_site_id,
                user_id=binding.hospo_user_id,
                channel=DEFAULT_FEEDBACK_CHANNEL,
                question_text=parsed.query,
                answer_text=answer.text,
                status="answered",
                evidence_summary=evidence_summary,
                evidence_bundle=evidence_bundle,
                created_at=now,
                metadata={
                    "llm_used": answer.llm_used,
                    "evidence_count": len(evidence),
                },
            )
        )
        reply_markup = _build_answer_buttons(answer_id, config)
        self._telegram.send_message(
            chat_id=chat_id or actor_id,
            text=answer.text,
            reply_markup=reply_markup,
        )
        return {
            "status": "answered",
            "llm_used": answer.llm_used,
            "evidence_count": len(evidence),
            "answer_id": answer_id,
            "query_id": query_id,
        }

    def handle_callback(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        chat_id: str | None,
        message_id: str | None,
        callback_data: str,
    ) -> dict[str, Any] | None:
        if not callback_data:
            return None
        parts = callback_data.split(":")
        if len(parts) < 2 or parts[0] != ORG_MEMORY_CALLBACK_PREFIX:
            return None
        action = parts[1].strip()
        answer_id = parts[2].strip() if len(parts) > 2 else ""
        if action in {HELPFUL_ACTION, UNHELPFUL_ACTION}:
            return self._handle_feedback_action(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                answer_id=answer_id,
                action=action,
            )
        if action == CREATE_GAP_ACTION:
            return self._handle_create_gap_action(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                answer_id=answer_id,
            )
        if action == ORG_MEMORY_CANCEL_ACTION:
            if chat_id or actor_id:
                self._telegram.send_message(chat_id=chat_id or actor_id, text="Cancelled.")
            return {"status": "cancelled"}
        if action == CREATE_TASK_ACTION:
            return self._handle_create_task_action(
                tenant_id=tenant_id,
                actor_id=actor_id,
                chat_id=chat_id,
                answer_id=answer_id,
            )
        return {"status": "ignored"}

    def _handle_feedback_action(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        chat_id: str | None,
        answer_id: str,
        action: str,
    ) -> dict[str, Any]:
        if not actor_id:
            return {"status": "ignored", "reason": "missing_actor"}
        if not answer_id:
            return {"status": "invalid", "reason": "missing_answer_id"}
        try:
            binding = self._identity_store.require_binding(tenant_id, actor_id)
        except UnboundUserError:
            return {"status": "ignored", "reason": "unbound_user"}
        answer = self._answer_store.get(tenant_id, answer_id)
        if not answer:
            if chat_id or actor_id:
                self._telegram.send_message(chat_id=chat_id or actor_id, text="Answer not found.")
            return {"status": "not_found", "answer_id": answer_id}
        now = self._clock.now()
        is_helpful = action == HELPFUL_ACTION
        feedback = OrgMemoryFeedbackRecord(
            tenant_id=tenant_id,
            feedback_id=uuid4().hex,
            answer_id=answer_id,
            query_id=answer.query_id,
            created_at=now,
            user_id=binding.hospo_user_id,
            channel=DEFAULT_FEEDBACK_CHANNEL,
            feedback_type=action,
            is_helpful=is_helpful,
            feedback_text=None,
            metadata={
                "answer_status": answer.status,
                "site_id": answer.site_id,
            },
        )
        self._feedback_store.record(feedback)
        if chat_id or actor_id:
            self._telegram.send_message(
                chat_id=chat_id or actor_id,
                text="Thanks for the feedback.",
            )
        return {
            "status": "recorded",
            "feedback_id": feedback.feedback_id,
            "answer_id": answer_id,
        }

    def _handle_create_gap_action(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        chat_id: str | None,
        answer_id: str,
    ) -> dict[str, Any]:
        if not actor_id:
            return {"status": "ignored", "reason": "missing_actor"}
        if not answer_id:
            return {"status": "invalid", "reason": "missing_answer_id"}
        if self._candidate_store is None:
            if chat_id or actor_id:
                self._telegram.send_message(
                    chat_id=chat_id or actor_id,
                    text="Knowledge gap handoff is not available.",
                )
            return {"status": "disabled", "reason": "missing_candidate_store"}
        try:
            binding = self._identity_store.require_binding(tenant_id, actor_id)
        except UnboundUserError:
            return {"status": "ignored", "reason": "unbound_user"}
        answer = self._answer_store.get(tenant_id, answer_id)
        if not answer:
            if chat_id or actor_id:
                self._telegram.send_message(chat_id=chat_id or actor_id, text="Answer not found.")
            return {"status": "not_found", "answer_id": answer_id}
        config = {}
        if answer.site_id:
            config = dict(self._config_provider(tenant_id, answer.site_id) or {})
        settings = _knowledge_gap_settings(config)
        if not settings.allow_create_candidate:
            if chat_id or actor_id:
                self._telegram.send_message(
                    chat_id=chat_id or actor_id,
                    text="Knowledge gap handoff is disabled for this site.",
                )
            return {"status": "disabled", "reason": "knowledge_gap_disabled"}

        existing = self._candidate_store.find_by_source(
            tenant_id,
            source_type="org_memory_knowledge_gap",
            source_record_id=answer_id,
        )
        if existing:
            if chat_id or actor_id:
                self._telegram.send_message(
                    chat_id=chat_id or actor_id,
                    text="Knowledge gap already logged.",
                )
            return {"status": "exists", "candidate_id": existing.candidate_id}

        now = self._clock.now()
        candidate = _build_knowledge_gap_candidate(
            tenant_id=tenant_id,
            site_id=answer.site_id,
            answer=answer,
            created_by_provider_user_id=binding.hospo_user_id,
            settings=settings,
            created_at=now,
        )
        self._candidate_store.create(candidate)
        if chat_id or actor_id:
            self._telegram.send_message(chat_id=chat_id or actor_id, text="Knowledge gap created.")
        return {"status": "created", "candidate_id": candidate.candidate_id}

    def _handle_create_task_action(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        chat_id: str | None,
        answer_id: str,
    ) -> dict[str, Any]:
        if not actor_id:
            return {"status": "ignored", "reason": "missing_actor"}
        if not answer_id:
            return {"status": "invalid", "reason": "missing_answer_id"}
        if self._task_draft_store is None:
            if chat_id or actor_id:
                self._telegram.send_message(
                    chat_id=chat_id or actor_id,
                    text="Task handoff is not available.",
                )
            return {"status": "disabled", "reason": "missing_task_draft_store"}
        try:
            self._identity_store.require_binding(tenant_id, actor_id)
        except UnboundUserError:
            return {"status": "ignored", "reason": "unbound_user"}
        answer = self._answer_store.get(tenant_id, answer_id)
        if not answer:
            if chat_id or actor_id:
                self._telegram.send_message(chat_id=chat_id or actor_id, text="Answer not found.")
            return {"status": "not_found", "answer_id": answer_id}
        config = {}
        if answer.site_id:
            config = dict(self._config_provider(tenant_id, answer.site_id) or {})
        settings = _action_hub_handoff_settings(config)
        if not settings.allow_create_task_from_answer:
            if chat_id or actor_id:
                self._telegram.send_message(
                    chat_id=chat_id or actor_id,
                    text="Task handoff is disabled for this site.",
                )
            return {"status": "disabled", "reason": "action_hub_disabled"}

        existing = self._task_draft_store.find_by_source(
            tenant_id,
            ORG_MEMORY_TASK_SOURCE_TYPE,
            answer_id,
        )
        if existing:
            if chat_id or actor_id:
                self._telegram.send_message(
                    chat_id=chat_id or actor_id,
                    text="Task draft already created. Check your DMs to confirm.",
                )
            return {"status": "exists", "draft_id": existing.draft_id}

        now = self._clock.now()
        draft = _build_task_draft_from_answer(
            tenant_id=tenant_id,
            site_id=answer.site_id,
            answer=answer,
            created_by_provider_user_id=actor_id,
            settings=settings,
            created_at=now,
        )
        self._task_draft_store.create(draft)
        if settings.require_dm_confirm:
            preview = build_task_card_preview(draft)
            buttons = build_confirmation_buttons(draft.draft_id)
            if chat_id or actor_id:
                self._telegram.send_message(
                    chat_id=chat_id or actor_id,
                    text=preview,
                    reply_markup=buttons,
                )
            return {"status": "created", "draft_id": draft.draft_id, "confirmation": "dm"}
        if chat_id or actor_id:
            self._telegram.send_message(
                chat_id=chat_id or actor_id,
                text="Task draft created in Action Hub.",
            )
        return {"status": "created", "draft_id": draft.draft_id}

    def _send_no_evidence(self, chat_id: str, *, answer_id: str, config: Mapping[str, Any]) -> None:
        buttons = _build_no_evidence_buttons(answer_id, config)
        self._telegram.send_message(chat_id=chat_id, text=NO_EVIDENCE_TEXT, reply_markup=buttons)

    def _build_evidence(
        self,
        results: Iterable[Any],
        tenant_id: str,
        max_sources: int,
    ) -> list[OrgMemoryEvidence]:
        evidence: list[OrgMemoryEvidence] = []
        for result in list(results)[:max_sources]:
            chunk = result.chunk
            doc_record = _find_doc_record(
                self._documents, tenant_id, chunk.doc_id, chunk.doc_version
            )
            title = _chunk_title(chunk, doc_record)
            source_id = chunk.source_id or chunk.doc_id
            evidence.append(
                OrgMemoryEvidence(
                    chunk_id=chunk.chunk_id,
                    source_type=chunk.source_type,
                    source_id=str(source_id),
                    doc_id=chunk.doc_id,
                    doc_version=chunk.doc_version,
                    title=title,
                    excerpt=_truncate_excerpt(chunk.text_excerpt),
                    doc_gs_uri=_doc_gs_uri(chunk.source_type, doc_record),
                    doc_allowed_roles=(doc_record.allowed_roles if doc_record else None),
                    doc_file_name=(doc_record.file_name if doc_record else None),
                )
            )
        return evidence

    def _build_answer(
        self,
        query: str,
        evidence: list[OrgMemoryEvidence],
        config: Mapping[str, Any],
        requester_roles: Iterable[str],
    ) -> OrgMemoryAnswer:
        answer_settings = _answer_generation_settings(config)
        llm_enabled = (
            answer_settings.enabled and answer_settings.llm_enabled and self._llm_client is not None
        )
        llm_payload: dict[str, Any] | None = None

        if llm_enabled and _llm_sources_supported(evidence):
            llm_payload = self._call_llm(query, evidence, answer_settings)

        if llm_payload:
            text = _render_llm_answer(
                llm_payload,
                evidence,
                requester_roles,
                self._gcs,
                self._signed_url_ttl_seconds,
                answer_settings.max_answer_chars,
            )
            return OrgMemoryAnswer(text=text, llm_used=True)

        text = _render_retrieval_answer(
            evidence,
            requester_roles,
            self._gcs,
            self._signed_url_ttl_seconds,
            answer_settings.max_answer_chars,
        )
        return OrgMemoryAnswer(text=text, llm_used=False)

    def _call_llm(
        self,
        query: str,
        evidence: list[OrgMemoryEvidence],
        settings: AnswerGenerationSettings,
    ) -> dict[str, Any] | None:
        if self._llm_client is None:
            return None
        prompt = _build_llm_prompt(query, evidence, settings.max_answer_chars)
        try:
            response = self._llm_client.generate(
                prompt,
                max_output_tokens=_max_output_tokens(settings.max_answer_chars),
            )
        except LlmClientError:
            return None

        try:
            validation = validate_with_repair(
                response.output_text,
                self._schema,
                max_attempts=0,
                repair_fn=None,
            )
        except LlmValidationError:
            return None

        normalized = _normalize_llm_payload(
            validation.payload,
            evidence,
            settings.require_citations,
            settings.deny_without_citations,
            settings.max_answer_chars,
        )
        return normalized


@dataclass(frozen=True)
class AnswerGenerationSettings:
    enabled: bool
    llm_enabled: bool
    require_citations: bool
    deny_without_citations: bool
    max_answer_chars: int


@dataclass(frozen=True)
class KnowledgeGapSettings:
    allow_create_candidate: bool
    default_owner_role: str
    default_due_date_days: int


@dataclass(frozen=True)
class TaskHandoffSettings:
    allow_create_task_from_answer: bool
    require_dm_confirm: bool
    default_due_date_days: int


def _answer_generation_settings(config: Mapping[str, Any]) -> AnswerGenerationSettings:
    answer_gen = config.get("answer_generation", {})
    answer_gen = answer_gen if isinstance(answer_gen, Mapping) else {}
    enabled = bool(answer_gen.get("enabled", True))
    llm_enabled = bool(answer_gen.get("llm_enabled", True))
    require_citations = bool(answer_gen.get("require_citations", True))
    deny_without_citations = bool(answer_gen.get("deny_without_citations", True))
    max_answer_chars = int(answer_gen.get("max_answer_chars", DEFAULT_MAX_ANSWER_CHARS))
    return AnswerGenerationSettings(
        enabled=enabled,
        llm_enabled=llm_enabled,
        require_citations=require_citations,
        deny_without_citations=deny_without_citations,
        max_answer_chars=max_answer_chars,
    )


def _knowledge_gap_settings(config: Mapping[str, Any]) -> KnowledgeGapSettings:
    handoffs = config.get("handoffs", {})
    if not isinstance(handoffs, Mapping):
        handoffs = {}
    gap = handoffs.get("knowledge_gap", {})
    if not isinstance(gap, Mapping):
        gap = {}
    allow_create = bool(gap.get("allow_create_candidate", True))
    default_owner_role = str(gap.get("default_owner_role") or "GM")
    default_due_date_days = int(gap.get("default_due_date_days", 7))
    return KnowledgeGapSettings(
        allow_create_candidate=allow_create,
        default_owner_role=default_owner_role,
        default_due_date_days=default_due_date_days,
    )


def _action_hub_handoff_settings(config: Mapping[str, Any]) -> TaskHandoffSettings:
    handoffs = config.get("handoffs", {})
    if not isinstance(handoffs, Mapping):
        handoffs = {}
    action_hub = handoffs.get("action_hub", {})
    if not isinstance(action_hub, Mapping):
        action_hub = {}
    allow_create = bool(action_hub.get("allow_create_task_from_answer", True))
    require_dm_confirm = bool(action_hub.get("require_dm_confirm", True))
    default_due_date_days = int(action_hub.get("default_due_date_days", 2))
    return TaskHandoffSettings(
        allow_create_task_from_answer=allow_create,
        require_dm_confirm=require_dm_confirm,
        default_due_date_days=default_due_date_days,
    )


def _allow_create_task_from_answer(config: Mapping[str, Any]) -> bool:
    return _action_hub_handoff_settings(config).allow_create_task_from_answer


def _safe_max_sources(config: Mapping[str, Any], fallback: int) -> int:
    try:
        settings = RetrievalSettings.from_config(config)
    except Exception:
        return max(0, fallback)
    return max(1, min(settings.max_sources, fallback))


def _build_answer_buttons(
    answer_id: str,
    config: Mapping[str, Any],
) -> list[list[TelegramInlineButton]]:
    buttons: list[list[TelegramInlineButton]] = [
        [
            TelegramInlineButton(
                text="Helpful",
                callback_data=f"{ORG_MEMORY_CALLBACK_PREFIX}:{HELPFUL_ACTION}:{answer_id}",
            ),
            TelegramInlineButton(
                text="Not helpful",
                callback_data=f"{ORG_MEMORY_CALLBACK_PREFIX}:{UNHELPFUL_ACTION}:{answer_id}",
            ),
        ]
    ]
    handoff_row: list[TelegramInlineButton] = []
    if _knowledge_gap_settings(config).allow_create_candidate:
        handoff_row.append(
            TelegramInlineButton(
                text="Create knowledge gap",
                callback_data=f"{ORG_MEMORY_CALLBACK_PREFIX}:{CREATE_GAP_ACTION}:{answer_id}",
            )
        )
    if _allow_create_task_from_answer(config):
        handoff_row.append(
            TelegramInlineButton(
                text="Create task",
                callback_data=f"{ORG_MEMORY_CALLBACK_PREFIX}:{CREATE_TASK_ACTION}:{answer_id}",
            )
        )
    if handoff_row:
        buttons.append(handoff_row)
    return buttons


def _build_no_evidence_buttons(
    answer_id: str,
    config: Mapping[str, Any],
) -> list[list[TelegramInlineButton]]:
    buttons: list[list[TelegramInlineButton]] = []
    row: list[TelegramInlineButton] = []
    if _knowledge_gap_settings(config).allow_create_candidate:
        row.append(
            TelegramInlineButton(
                text="Create knowledge gap",
                callback_data=f"{ORG_MEMORY_CALLBACK_PREFIX}:{CREATE_GAP_ACTION}:{answer_id}",
            )
        )
    if _allow_create_task_from_answer(config):
        row.append(
            TelegramInlineButton(
                text="Create task",
                callback_data=f"{ORG_MEMORY_CALLBACK_PREFIX}:{CREATE_TASK_ACTION}:{answer_id}",
            )
        )
    if row:
        buttons.append(row)
    buttons.append(
        [
            TelegramInlineButton(
                text="Cancel",
                callback_data=(
                    f"{ORG_MEMORY_CALLBACK_PREFIX}:{ORG_MEMORY_CANCEL_ACTION}:{answer_id}"
                ),
            )
        ]
    )
    return buttons


def _resolve_site_id(
    parsed_site_id: str | None,
    fallback_site_id: str | None,
    binding: UserBinding,
) -> str | None:
    if parsed_site_id:
        return parsed_site_id
    if fallback_site_id:
        return fallback_site_id
    if len(binding.site_ids) == 1:
        return binding.site_ids[0]
    return None


def _binding_allows_site(binding: UserBinding, site_id: str) -> bool:
    if not binding.site_ids:
        return False
    return site_id in binding.site_ids


def _is_org_memory_enabled(config: Mapping[str, Any]) -> bool:
    return bool(config.get("enabled", True))


def parse_ask_command(text: str) -> OrgMemoryAskCommand | None:
    parts = text.strip().split()
    if not parts:
        return None
    command = parts[0].split("@", 1)[0].lower()
    if command not in ASK_COMMANDS:
        return None

    query_tokens: list[str] = []
    site_id: str | None = None
    source_types: list[str] = []
    start_at: datetime | None = None
    end_at: datetime | None = None

    for token in parts[1:]:
        key, sep, value = token.partition(":")
        lowered = key.lower()
        if sep and lowered in FILTER_KEYS:
            if not value:
                continue
            if lowered == "site":
                site_id = value
                continue
            if lowered == "source":
                source_types.extend(_parse_source_filter(value))
                continue
            if lowered == "from":
                parsed = _parse_datetime(value)
                if parsed:
                    start_at = parsed
                continue
            if lowered == "to":
                parsed = _parse_datetime(value)
                if parsed:
                    end_at = parsed
                continue
        query_tokens.append(token)

    normalized_sources = tuple(dict.fromkeys(source_types)) if source_types else None
    return OrgMemoryAskCommand(
        command=command,
        query=" ".join(query_tokens).strip(),
        site_id=site_id,
        source_types=normalized_sources,
        start_at=start_at,
        end_at=end_at,
    )


def _parse_source_filter(value: str) -> list[str]:
    sources: list[str] = []
    for raw in value.split(","):
        cleaned = raw.strip().lower()
        if not cleaned:
            continue
        mapped = SOURCE_FILTER_MAP.get(cleaned)
        if mapped:
            sources.append(mapped)
    return sources


def _parse_datetime(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _truncate_excerpt(text: str, limit: int = 300) -> str:
    cleaned = text.strip()
    if len(cleaned) <= limit:
        return cleaned
    trimmed = cleaned[:limit].rsplit(" ", 1)[0]
    if not trimmed:
        trimmed = cleaned[:limit]
    return f"{trimmed}…"


def _build_evidence_summary(
    evidence: list[OrgMemoryEvidence],
    *,
    max_items: int = 3,
) -> str:
    if not evidence:
        return "No evidence found."
    lines: list[str] = []
    for item in evidence[: max(1, max_items)]:
        lines.append(f"- {item.title}: {item.excerpt}")
    return "\n".join(lines)


def _build_evidence_bundle(
    evidence: list[OrgMemoryEvidence],
) -> list[dict[str, Any]] | None:
    if not evidence:
        return None
    return [
        {
            "chunk_id": item.chunk_id,
            "source_type": item.source_type,
            "source_id": item.source_id,
            "title": item.title,
            "excerpt": item.excerpt,
        }
        for item in evidence
    ]


def _max_output_tokens(max_answer_chars: int) -> int:
    estimate = max_answer_chars // 4
    return max(200, min(DEFAULT_MAX_OUTPUT_TOKENS, estimate))


def _llm_sources_supported(evidence: list[OrgMemoryEvidence]) -> bool:
    return all(_llm_source_type(item.source_type) is not None for item in evidence)


def _llm_source_type(source_type: str) -> str | None:
    if source_type in ALLOWED_LLM_SOURCE_TYPES:
        return source_type
    mapped = LLM_SOURCE_TYPE_MAP.get(source_type)
    if mapped in ALLOWED_LLM_SOURCE_TYPES:
        return mapped
    return None


def _build_llm_prompt(
    query: str,
    evidence: list[OrgMemoryEvidence],
    max_answer_chars: int,
) -> str:
    prompt = {
        "task": "Answer the question using only the evidence. Return JSON only.",
        "question": query,
        "max_answer_chars": max_answer_chars,
        "evidence": [
            {
                "chunk_id": item.chunk_id,
                "source_type": _llm_source_type(item.source_type),
                "source_id": item.source_id,
                "title": item.title,
                "excerpt": item.excerpt,
            }
            for item in evidence
        ],
        "constraints": [
            "Only use the provided evidence; do not add outside knowledge.",
            "Citations must reference chunk_id values from evidence.",
            "Return JSON matching org_memory_llm_answer schema.",
        ],
    }
    return json.dumps(prompt, ensure_ascii=True)


def _normalize_llm_payload(
    payload: Mapping[str, Any],
    evidence: list[OrgMemoryEvidence],
    require_citations: bool,
    deny_without_citations: bool,
    max_answer_chars: int,
) -> dict[str, Any] | None:
    answer = payload.get("answer_markdown")
    if not isinstance(answer, str) or not answer.strip():
        return None

    evidence_map = {item.chunk_id: item for item in evidence}
    citations_in = payload.get("citations", [])
    citations: list[dict[str, Any]] = []

    if isinstance(citations_in, list):
        for entry in citations_in:
            if not isinstance(entry, Mapping):
                continue
            chunk_id = entry.get("chunk_id")
            if not isinstance(chunk_id, str):
                continue
            item = evidence_map.get(chunk_id)
            if not item:
                continue
            source_type = _llm_source_type(item.source_type)
            if source_type is None:
                continue
            citations.append(
                {
                    "chunk_id": item.chunk_id,
                    "source_type": source_type,
                    "source_id": item.source_id,
                    "title": item.title,
                    "excerpt": item.excerpt,
                }
            )

    if (require_citations or deny_without_citations) and not citations:
        return None

    normalized_answer = answer.strip()
    if len(normalized_answer) > max_answer_chars:
        normalized_answer = normalized_answer[:max_answer_chars].rstrip()

    return {
        "answer_markdown": normalized_answer,
        "confidence": payload.get("confidence", 0.0),
        "citations": citations,
        "safety_flags": payload.get("safety_flags", {}),
    }


def _render_llm_answer(
    payload: Mapping[str, Any],
    evidence: list[OrgMemoryEvidence],
    requester_roles: Iterable[str],
    gcs: GcsClient,
    ttl_seconds: int,
    max_answer_chars: int,
) -> str:
    answer = payload.get("answer_markdown")
    if not isinstance(answer, str):
        return ""
    lines = [answer.strip()]
    citations = payload.get("citations", [])
    if isinstance(citations, list) and citations:
        lines.append("")
        lines.append("Sources:")
        evidence_map = {item.chunk_id: item for item in evidence}
        for idx, citation in enumerate(citations, start=1):
            if not isinstance(citation, Mapping):
                continue
            chunk_id = citation.get("chunk_id")
            if not isinstance(chunk_id, str):
                continue
            item = evidence_map.get(chunk_id)
            if not item:
                continue
            line = f"{idx}. {item.title}"
            if item.source_id:
                line += f" ({item.source_type} {item.source_id})"
            signed = _signed_url_for_evidence(item, requester_roles, gcs, ttl_seconds)
            if signed:
                line += f" {signed}"
            lines.append(line)

    return _truncate_answer("\n".join(lines), max_answer_chars)


def _render_retrieval_answer(
    evidence: list[OrgMemoryEvidence],
    requester_roles: Iterable[str],
    gcs: GcsClient,
    ttl_seconds: int,
    max_answer_chars: int,
) -> str:
    lines = ["Evidence found:"]
    for idx, item in enumerate(evidence, start=1):
        line = f"{idx}. {item.title}: {item.excerpt}"
        signed = _signed_url_for_evidence(item, requester_roles, gcs, ttl_seconds)
        if signed:
            line += f" ({signed})"
        lines.append(line)
    return _truncate_answer("\n".join(lines), max_answer_chars)


def _truncate_answer(text: str, max_answer_chars: int) -> str:
    if len(text) <= max_answer_chars:
        return text
    trimmed = text[:max_answer_chars].rstrip()
    return trimmed


def _signed_url_for_evidence(
    evidence: OrgMemoryEvidence,
    requester_roles: Iterable[str],
    gcs: GcsClient,
    ttl_seconds: int,
) -> str | None:
    if not evidence.doc_gs_uri or not evidence.doc_allowed_roles:
        return None
    try:
        return generate_org_memory_signed_url(
            gcs=gcs,
            gs_uri=evidence.doc_gs_uri,
            ttl_seconds=ttl_seconds,
            requester_roles=requester_roles,
            allowed_roles=evidence.doc_allowed_roles,
            is_service_account=False,
        )
    except PermissionError:
        return None


def _knowledge_gap_title(question_text: str) -> str:
    cleaned = " ".join(question_text.strip().split())
    if not cleaned:
        return "Knowledge gap reported"
    if len(cleaned) <= 120:
        return f"Knowledge gap: {cleaned}"
    return f"Knowledge gap: {cleaned[:117]}…"


def _knowledge_gap_summary(question_text: str, evidence_summary: str | None) -> str:
    lines = [f"Question: {question_text.strip()}"]
    if evidence_summary:
        lines.append("Evidence:")
        lines.append(evidence_summary)
    return "\n".join(lines)


def _knowledge_gap_due_date(created_at: datetime, days: int) -> str | None:
    if days <= 0:
        return None
    due_date = (created_at + timedelta(days=days)).date()
    return due_date.isoformat()


def _task_due_date(created_at: datetime, days: int) -> str | None:
    if days <= 0:
        return None
    due_date = (created_at + timedelta(days=days)).date()
    return due_date.isoformat()


def _task_title(question_text: str) -> str:
    cleaned = " ".join(question_text.strip().split())
    if not cleaned:
        return "Task from org memory"
    if len(cleaned) <= 120:
        return f"Follow up: {cleaned}"
    return f"Follow up: {cleaned[:117]}…"


def _task_summary(question_text: str, evidence_summary: str | None) -> str:
    lines = [f"Question: {question_text.strip()}"]
    if evidence_summary:
        lines.append("Evidence:")
        lines.append(evidence_summary)
    return "\n".join(lines)


def _build_action_hub_evidence_bundle(
    answer: OrgMemoryAnswerRecord,
) -> dict[str, Any]:
    citations = list(answer.evidence_bundle or [])
    evidence_links: list[dict[str, Any]] = []
    for citation in citations:
        if not isinstance(citation, Mapping):
            continue
        link = _citation_link(citation)
        if link:
            evidence_links.append({"type": "other", "uri": link})
    return {
        "evidence_links": evidence_links,
        "source_record_ids": [answer.answer_id],
        "computed_impact_gbp": 0.0,
        "confidence": 0.0,
        "recommended_next_step": "Review org memory citations.",
        "citations": citations,
    }


def _citation_link(citation: Mapping[str, Any]) -> str | None:
    chunk_id = citation.get("chunk_id")
    if not isinstance(chunk_id, str) or not chunk_id.strip():
        return None
    source_type = citation.get("source_type")
    source_id = citation.get("source_id")
    source_type_value = source_type if isinstance(source_type, str) and source_type else "unknown"
    source_id_value = source_id if isinstance(source_id, str) and source_id else "unknown"
    return f"org_memory://{source_type_value}/{source_id_value}#chunk={chunk_id}"


def _build_task_draft_from_answer(
    *,
    tenant_id: str,
    site_id: str | None,
    answer: OrgMemoryAnswerRecord,
    created_by_provider_user_id: str | None,
    settings: TaskHandoffSettings,
    created_at: datetime,
) -> TaskDraft:
    due_date = _task_due_date(created_at, settings.default_due_date_days)
    evidence_bundle = _build_action_hub_evidence_bundle(answer)
    draft_task_json: dict[str, Any] = {
        "title": _task_title(answer.question_text),
        "summary": _task_summary(answer.question_text, answer.evidence_summary),
        "suggested_severity": "P2",
        "suggested_due_date": due_date,
        "suggested_due_time_local": None,
        "suggested_assigned_role": None,
        "bucket_id": None,
        "confidence": 0.0,
        "questions_for_operator": ["Please review and edit task details."],
        "evidence_excerpt": answer.evidence_summary,
        "evidence_links": [],
        "attachment_gcs_uris": [],
        "evidence_bundle": evidence_bundle,
        "requires_operator_edit": True,
        "llm_status": "org_memory",
        "source_text": answer.question_text,
        "source": {
            "source_type": ORG_MEMORY_TASK_SOURCE_TYPE,
            "source_record_id": answer.answer_id,
            "created_by_provider": "org_memory",
            "created_by_provider_user_id": created_by_provider_user_id,
        },
    }
    draft_id = new_draft_id()
    expires_at = build_expires_at(created_at, DEFAULT_TASK_DRAFT_EXPIRY_DAYS)
    return TaskDraft(
        tenant_id=tenant_id,
        draft_id=draft_id,
        site_id=site_id,
        created_by_provider="org_memory",
        created_by_provider_user_id=created_by_provider_user_id,
        source_type=ORG_MEMORY_TASK_SOURCE_TYPE,
        source_record_id=answer.answer_id,
        draft_task_json=draft_task_json,
        status="pending_confirm",
        created_at=created_at,
        expires_at=expires_at,
    )


def _build_knowledge_gap_candidate(
    *,
    tenant_id: str,
    site_id: str | None,
    answer: OrgMemoryAnswerRecord,
    created_by_provider_user_id: str | None,
    settings: KnowledgeGapSettings,
    created_at: datetime,
) -> Candidate:
    summary = _knowledge_gap_summary(answer.question_text, answer.evidence_summary)
    due_date = _knowledge_gap_due_date(created_at, settings.default_due_date_days)
    candidate_task_json: dict[str, Any] = {
        "title": _knowledge_gap_title(answer.question_text),
        "summary": summary,
        "suggested_severity": "P2",
        "suggested_assigned_role": settings.default_owner_role,
        "suggested_due_date": due_date,
        "confidence": 0.0,
        "requires_operator_edit": True,
        "source_text": answer.question_text,
        "source": {
            "source_type": "org_memory",
            "source_record_id": answer.answer_id,
        },
        "evidence_excerpt": answer.evidence_summary,
        "evidence_bundle": {
            "source_record_ids": [answer.answer_id],
            "confidence": 0.0,
        },
    }
    return Candidate(
        tenant_id=tenant_id,
        candidate_id=new_candidate_id(),
        site_id=site_id,
        created_by_provider="org_memory",
        created_by_provider_user_id=created_by_provider_user_id,
        source_type="org_memory_knowledge_gap",
        source_record_id=answer.answer_id,
        candidate_task_json=candidate_task_json,
        status="pending_triage",
        created_at=created_at,
        updated_at=created_at,
        resolved_task_id=None,
        dismissed_reason=None,
        metadata={
            "answer_id": answer.answer_id,
            "query_id": answer.query_id,
            "question_text": answer.question_text,
        },
    )


def _doc_gs_uri(source_type: str, record: Any | None) -> str | None:
    if source_type != "uploaded_doc" or record is None:
        return None
    return record.raw_gcs_uri


def _chunk_title(chunk: Any, record: Any | None) -> str:
    if record:
        if record.title:
            return record.title
        if record.file_name:
            return record.file_name
    source_id = chunk.source_id or chunk.doc_id
    source_label = chunk.source_type.replace("_", " ").title()
    return f"{source_label} {source_id}"


def _find_doc_record(
    store: OrgMemoryDocumentStore,
    tenant_id: str,
    doc_id: str,
    doc_version: int,
) -> Any | None:
    for record in store.list_versions(tenant_id, doc_id):
        if record.version == doc_version:
            return record
    return None


def load_llm_answer_schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
