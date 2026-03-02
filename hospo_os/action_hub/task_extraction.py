from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping
from uuid import uuid4

from hospo_os.action_hub.attachments import AttachmentStore
from hospo_os.action_hub.source_messages import SourceMessage
from hospo_os.action_hub.task_drafts import (
    TaskDraft,
    TaskDraftStore,
    build_expires_at,
    new_draft_id,
)
from hospo_os.agent_runs import AgentRunEntry, AgentRunStore
from hospo_os.audit_log import AuditLogEntry, AuditLogStore
from hospo_os.llm.gemini import LlmClient, LlmClientError, LlmResponse
from hospo_os.llm.validator import LlmValidationError, validate_with_repair

SCHEMA_PATH = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "schemas"
    / "action_hub_llm_task_extract.schema.json"
)


@dataclass(frozen=True)
class TaskExtractionInput:
    tenant_id: str
    site_id: str | None
    source_type: str
    source_record_id: str
    raw_text: str
    created_by_provider: str
    created_by_provider_user_id: str | None
    evidence_links: list[str] | None = None
    suggested_bucket_id: str | None = None
    suggested_assigned_role: str | None = None
    suggested_severity: str | None = None
    suggested_due_date: str | None = None
    suggested_due_time_local: str | None = None
    attachment_gcs_uris: list[str] | None = None


@dataclass(frozen=True)
class TaskExtractionSettings:
    enabled: bool
    max_output_tokens: int
    require_human_confirmation: bool
    max_json_repair_attempts: int
    draft_expiry_days: int


@dataclass(frozen=True)
class EmailForward:
    tenant_id: str
    site_id: str | None
    message_id: str
    from_email: str
    subject: str | None
    operator_comment: str | None
    body_excerpt: str | None
    attachments: list[EmailAttachment] | None = None
    attachment_gcs_uris: list[str] | None = None


@dataclass(frozen=True)
class EmailAttachment:
    file_name: str | None
    content_type: str
    data: bytes


@dataclass(frozen=True)
class LlmTelemetry:
    model: str | None
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    latency_ms: int
    calls: int
    validation_attempts: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "latency_ms": self.latency_ms,
            "calls": self.calls,
            "validation_attempts": self.validation_attempts,
        }


class TaskDraftService:
    def __init__(
        self,
        *,
        llm_client: LlmClient,
        draft_store: TaskDraftStore,
        agent_runs: AgentRunStore,
        audit_log: AuditLogStore,
        settings: TaskExtractionSettings,
        settings_provider: Callable[[str, str | None], TaskExtractionSettings] | None = None,
        schema: dict[str, Any] | None = None,
        attachment_store: AttachmentStore | None = None,
    ) -> None:
        self._llm_client = llm_client
        self._draft_store = draft_store
        self._agent_runs = agent_runs
        self._audit_log = audit_log
        self._settings = settings
        self._settings_provider = settings_provider
        self._schema = schema or load_task_extract_schema()
        self._attachment_store = attachment_store

    def create_draft(self, capture: TaskExtractionInput) -> TaskDraft:
        existing = self._draft_store.find_by_source(
            capture.tenant_id, capture.source_type, capture.source_record_id
        )
        if existing:
            return existing

        settings = self._resolve_settings(capture)
        started_at = datetime.now(timezone.utc)
        llm_payload: dict[str, Any] | None = None
        telemetry = LlmTelemetry(
            model=None,
            prompt_tokens=0,
            completion_tokens=0,
            total_tokens=0,
            latency_ms=0,
            calls=0,
            validation_attempts=0,
        )
        error_summary: str | None = None
        llm_status = "disabled"

        if settings.enabled and capture.raw_text.strip():
            try:
                llm_payload, telemetry = self._call_llm_with_repair(capture, settings)
                llm_status = "validated"
            except (LlmValidationError, LlmClientError, json.JSONDecodeError) as exc:
                error_summary = str(exc)
                llm_status = "fallback"
        else:
            llm_status = "fallback"

        requires_operator_edit = llm_status != "validated"
        if llm_payload is None:
            llm_payload = _fallback_payload(
                capture.raw_text,
                capture.suggested_severity,
            )

        draft_task_json = _build_draft_task_json(
            capture,
            llm_payload,
            requires_operator_edit,
            llm_status,
            telemetry,
        )
        draft_id = new_draft_id()
        created_at = started_at
        expires_at = build_expires_at(created_at, settings.draft_expiry_days)
        draft = TaskDraft(
            tenant_id=capture.tenant_id,
            draft_id=draft_id,
            site_id=capture.site_id,
            created_by_provider=capture.created_by_provider,
            created_by_provider_user_id=capture.created_by_provider_user_id,
            source_type=capture.source_type,
            source_record_id=capture.source_record_id,
            draft_task_json=draft_task_json,
            status="pending_confirm",
            created_at=created_at,
            expires_at=expires_at,
        )
        self._draft_store.create(draft)
        self._log_agent_run(
            capture=capture,
            draft=draft,
            telemetry=telemetry,
            status=llm_status,
            error_summary=error_summary,
        )
        self._log_audit(
            capture=capture,
            draft=draft,
            telemetry=telemetry,
            status=llm_status,
            error_summary=error_summary,
        )
        return draft

    def create_draft_from_tagged_message(
        self,
        message: SourceMessage,
        *,
        bot_username: str | None,
    ) -> TaskDraft | None:
        if not is_explicit_capture(message.message_text, bot_username):
            return None
        evidence_links: list[str] = []
        if message.raw_gcs_uri:
            evidence_links.append(message.raw_gcs_uri)
        if message.attachment_gcs_uris:
            evidence_links.extend(message.attachment_gcs_uris)
        capture = TaskExtractionInput(
            tenant_id=message.tenant_id,
            site_id=message.site_id,
            source_type="telegram_tagged",
            source_record_id=message.provider_message_id,
            raw_text=message.message_text or "",
            created_by_provider=message.provider,
            created_by_provider_user_id=message.from_id,
            evidence_links=evidence_links or None,
            attachment_gcs_uris=message.attachment_gcs_uris or None,
        )
        return self.create_draft(capture)

    def create_draft_from_email_forward(
        self,
        forward: EmailForward,
        *,
        attachments: list[EmailAttachment] | None = None,
        attachment_gcs_uris: list[str] | None = None,
    ) -> TaskDraft:
        attachments = attachments or forward.attachments
        attachment_gcs_uris = attachment_gcs_uris or forward.attachment_gcs_uris
        stored_uris: list[str] = list(attachment_gcs_uris or [])
        if attachments and self._attachment_store:
            for index, attachment in enumerate(attachments, start=1):
                stored = self._attachment_store.store_email_attachment(
                    tenant_id=forward.tenant_id,
                    site_id=forward.site_id,
                    message_id=forward.message_id,
                    attachment_id=str(index),
                    file_name=attachment.file_name,
                    data=attachment.data,
                    content_type=attachment.content_type,
                )
                stored_uris.append(stored.gs_uri)
        raw_text = _build_email_raw_text(
            forward.operator_comment,
            forward.subject,
            forward.body_excerpt,
        )
        capture = TaskExtractionInput(
            tenant_id=forward.tenant_id,
            site_id=forward.site_id,
            source_type="email_forward",
            source_record_id=forward.message_id,
            raw_text=raw_text,
            created_by_provider="email",
            created_by_provider_user_id=forward.from_email,
            evidence_links=stored_uris or None,
            attachment_gcs_uris=stored_uris or None,
        )
        return self.create_draft(capture)

    def _call_llm_with_repair(
        self,
        capture: TaskExtractionInput,
        settings: TaskExtractionSettings,
    ) -> tuple[dict[str, Any], LlmTelemetry]:
        responses: list[LlmResponse] = []
        latency_ms = 0

        def call_llm(prompt: str) -> str:
            nonlocal latency_ms
            start = time.monotonic()
            response = self._llm_client.generate(
                prompt,
                max_output_tokens=settings.max_output_tokens,
            )
            latency_ms += int((time.monotonic() - start) * 1000)
            responses.append(response)
            return response.output_text

        prompt = _build_task_extract_prompt(capture)
        initial_output = call_llm(prompt)

        def repair_fn(raw_text: str, error_message: str) -> Any:
            repair_prompt = _build_repair_prompt(raw_text, error_message)
            return call_llm(repair_prompt)

        result = validate_with_repair(
            initial_output,
            self._schema,
            settings.max_json_repair_attempts,
            repair_fn=repair_fn,
        )
        telemetry = _summarize_responses(responses, latency_ms, result.attempts)
        return result.payload, telemetry

    def _resolve_settings(self, capture: TaskExtractionInput) -> TaskExtractionSettings:
        if not self._settings_provider:
            return self._settings
        try:
            return self._settings_provider(capture.tenant_id, capture.site_id)
        except Exception:
            return self._settings

    def _log_agent_run(
        self,
        *,
        capture: TaskExtractionInput,
        draft: TaskDraft,
        telemetry: LlmTelemetry,
        status: str,
        error_summary: str | None,
    ) -> None:
        entry = AgentRunEntry(
            tenant_id=capture.tenant_id,
            run_id=str(uuid4()),
            agent_id="action_hub",
            run_type="llm_task_extract",
            started_at=draft.created_at,
            ended_at=draft.created_at,
            status=status,
            input_ref=f"{capture.source_type}:{capture.source_record_id}",
            output_ref=f"draft:{draft.draft_id}",
            token_usage=telemetry.as_dict(),
            error_summary=error_summary,
            metadata={"site_id": capture.site_id},
        )
        self._agent_runs.record(entry)

    def _log_audit(
        self,
        *,
        capture: TaskExtractionInput,
        draft: TaskDraft,
        telemetry: LlmTelemetry,
        status: str,
        error_summary: str | None,
    ) -> None:
        entry = AuditLogEntry(
            tenant_id=capture.tenant_id,
            site_id=capture.site_id,
            actor_id=capture.created_by_provider_user_id,
            action="llm_task_extract",
            status=status,
            message=error_summary,
            created_at=draft.created_at,
            payload={
                "draft_id": draft.draft_id,
                "source_type": capture.source_type,
                "source_record_id": capture.source_record_id,
                "token_usage": telemetry.as_dict(),
            },
        )
        self._audit_log.log(entry)


def load_task_extract_schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text())


def task_extraction_settings_from_policy(
    policy: Mapping[str, Any],
    llm_runtime: Mapping[str, Any] | None = None,
) -> TaskExtractionSettings:
    llm_policy = (policy.get("llm") or {}).get("task_extraction") or {}
    capture_policy = (policy.get("capture") or {}).get("telegram") or {}
    dm_confirmation = capture_policy.get("dm_confirmation") or {}
    max_json_repair_attempts = (llm_runtime or {}).get("max_json_repair_attempts", 2)
    return TaskExtractionSettings(
        enabled=bool(llm_policy.get("enabled", True)),
        max_output_tokens=int(llm_policy.get("max_output_tokens", 600)),
        require_human_confirmation=bool(llm_policy.get("require_human_confirmation", True)),
        max_json_repair_attempts=int(max_json_repair_attempts),
        draft_expiry_days=int(dm_confirmation.get("draft_expiry_days", 1)),
    )


def is_explicit_capture(text: str | None, bot_username: str | None) -> bool:
    if not text:
        return False
    lowered = text.lower()
    if bot_username:
        mention = f"@{bot_username.lower()}"
        if mention in lowered:
            return True
    return lowered.strip().startswith("/task")


def _build_task_extract_prompt(capture: TaskExtractionInput) -> str:
    guidance = {
        "title": "short task title",
        "summary": "optional brief summary",
        "suggested_severity": "P0|P1|P2|P3",
        "suggested_due_date": "YYYY-MM-DD or null if not explicit",
        "suggested_due_time_local": "HH:MM or null",
        "suggested_assigned_role": "role or null",
        "bucket_id": "bucket id or null",
        "confidence": "0-1",
        "questions_for_operator": "array of up to 3 questions",
    }
    prompt = {
        "task": "Extract a task draft from the text and return JSON only.",
        "schema_hint": guidance,
        "source": {
            "text": capture.raw_text,
            "suggested_bucket_id": capture.suggested_bucket_id,
            "suggested_assigned_role": capture.suggested_assigned_role,
            "suggested_severity": capture.suggested_severity,
            "suggested_due_date": capture.suggested_due_date,
            "suggested_due_time_local": capture.suggested_due_time_local,
        },
        "constraints": [
            "Return only JSON matching action_hub_llm_task_extract schema.",
            "Set suggested_due_date only if explicit in text.",
            "Never invent site or role if missing.",
        ],
    }
    return json.dumps(prompt, ensure_ascii=True)


def _build_repair_prompt(raw_text: str, error_message: str) -> str:
    prompt = {
        "task": "Fix the JSON to satisfy the schema. Return JSON only.",
        "error": error_message,
        "raw_json": raw_text,
    }
    return json.dumps(prompt, ensure_ascii=True)


def _build_draft_task_json(
    capture: TaskExtractionInput,
    llm_payload: Mapping[str, Any],
    requires_operator_edit: bool,
    llm_status: str,
    telemetry: LlmTelemetry,
) -> dict[str, Any]:
    evidence_links = list(capture.evidence_links or [])
    attachment_gcs_uris = list(capture.attachment_gcs_uris or [])
    for uri in attachment_gcs_uris:
        if uri and uri not in evidence_links:
            evidence_links.append(uri)
    evidence_bundle = _build_evidence_bundle(
        attachment_gcs_uris,
        source_record_id=capture.source_record_id,
        confidence=llm_payload.get("confidence"),
    )
    return {
        "title": llm_payload.get("title"),
        "summary": llm_payload.get("summary", ""),
        "suggested_severity": llm_payload.get("suggested_severity"),
        "suggested_due_date": llm_payload.get("suggested_due_date"),
        "suggested_due_time_local": llm_payload.get("suggested_due_time_local"),
        "suggested_assigned_role": llm_payload.get("suggested_assigned_role")
        or capture.suggested_assigned_role,
        "bucket_id": llm_payload.get("bucket_id") or capture.suggested_bucket_id,
        "confidence": llm_payload.get("confidence", 0.0),
        "questions_for_operator": llm_payload.get("questions_for_operator", []),
        "evidence_excerpt": llm_payload.get("evidence_excerpt"),
        "evidence_links": evidence_links,
        "attachment_gcs_uris": attachment_gcs_uris,
        "evidence_bundle": evidence_bundle,
        "extracted_entities": llm_payload.get("extracted_entities", {}),
        "requires_operator_edit": requires_operator_edit,
        "llm_status": llm_status,
        "source_text": capture.raw_text,
        "source": {
            "source_type": capture.source_type,
            "source_record_id": capture.source_record_id,
            "created_by_provider": capture.created_by_provider,
            "created_by_provider_user_id": capture.created_by_provider_user_id,
        },
        "telemetry": telemetry.as_dict(),
    }


def _build_evidence_bundle(
    attachment_gcs_uris: list[str],
    *,
    source_record_id: str,
    confidence: Any,
) -> dict[str, Any] | None:
    cleaned = [uri for uri in attachment_gcs_uris if isinstance(uri, str) and uri.strip()]
    if not cleaned:
        return None
    confidence_value = confidence if isinstance(confidence, (int, float)) else 0.0
    return {
        "evidence_links": [{"type": "gcs_uri", "uri": uri} for uri in cleaned],
        "source_record_ids": [source_record_id],
        "computed_impact_gbp": 0.0,
        "confidence": float(confidence_value),
        "recommended_next_step": "Review attachment evidence.",
    }


def _fallback_payload(raw_text: str, suggested_severity: str | None) -> dict[str, Any]:
    title = _fallback_title(raw_text)
    return {
        "title": title,
        "summary": _truncate(raw_text.strip(), 600),
        "suggested_severity": suggested_severity or "P2",
        "confidence": 0.0,
        "questions_for_operator": ["Please review and edit task details."],
    }


def _fallback_title(raw_text: str) -> str:
    cleaned = " ".join(raw_text.strip().split())
    if not cleaned:
        return "Task requires review"
    return _truncate(cleaned, 120)


def _truncate(text: str, max_len: int) -> str:
    if len(text) <= max_len:
        return text
    return text[:max_len]


def _summarize_responses(
    responses: list[LlmResponse],
    latency_ms: int,
    validation_attempts: int,
) -> LlmTelemetry:
    prompt_tokens = _sum_tokens([resp.usage.prompt_tokens for resp in responses])
    completion_tokens = _sum_tokens([resp.usage.completion_tokens for resp in responses])
    total_tokens = _sum_tokens([resp.usage.total_tokens for resp in responses])
    model = responses[-1].model if responses else None
    return LlmTelemetry(
        model=model,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        latency_ms=latency_ms,
        calls=len(responses),
        validation_attempts=validation_attempts,
    )


def _sum_tokens(values: list[int | None]) -> int:
    return sum(value for value in values if isinstance(value, int))


def _build_email_raw_text(comment: str | None, subject: str | None, body: str | None) -> str:
    parts = []
    if comment:
        parts.append(comment.strip())
    if subject:
        parts.append(f"Subject: {subject.strip()}")
    if body:
        parts.append(body.strip())
    return "\n\n".join(part for part in parts if part)
