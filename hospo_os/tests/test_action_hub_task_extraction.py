from __future__ import annotations

import json
from datetime import datetime, timezone

from hospo_os.action_hub.attachments import AttachmentStore
from hospo_os.action_hub.source_messages import SourceMessage
from hospo_os.action_hub.task_drafts import InMemoryTaskDraftStore
from hospo_os.action_hub.task_extraction import (
    EmailAttachment,
    EmailForward,
    TaskDraftService,
    TaskExtractionSettings,
)
from hospo_os.agent_runs import InMemoryAgentRunStore
from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.llm.gemini import InMemoryLlmClient, LlmResponse, LlmUsage
from hospo_os.storage.gcs import InMemoryGcsClient


def _base_settings() -> TaskExtractionSettings:
    return TaskExtractionSettings(
        enabled=True,
        max_output_tokens=200,
        require_human_confirmation=True,
        max_json_repair_attempts=1,
        draft_expiry_days=7,
    )


def _make_message(text: str) -> SourceMessage:
    return SourceMessage(
        tenant_id="tenant-1",
        site_id="site-1",
        provider="telegram",
        provider_message_id="msg-1",
        message_kind="message",
        chat_id="chat-1",
        from_id="user-1",
        thread_id=None,
        reply_to_provider_message_id=None,
        received_at=datetime.now(timezone.utc),
        message_text=text,
        media_count=None,
        raw_gcs_uri="gs://raw/message.json",
        attachment_gcs_uris=[],
    )


def test_task_extraction_creates_draft_from_tagged_message() -> None:
    payload = {
        "title": "Fix freezer",
        "summary": "Freezer is not cooling.",
        "suggested_severity": "P1",
        "suggested_due_date": "2026-01-31",
        "confidence": 0.82,
        "questions_for_operator": [],
    }
    response = LlmResponse(
        output_text=json.dumps(payload),
        model="gemini-test",
        usage=LlmUsage(prompt_tokens=12, completion_tokens=20, total_tokens=32),
    )
    llm_client = InMemoryLlmClient([response])
    draft_store = InMemoryTaskDraftStore()
    agent_runs = InMemoryAgentRunStore()
    audit_log = InMemoryAuditLogStore()
    service = TaskDraftService(
        llm_client=llm_client,
        draft_store=draft_store,
        agent_runs=agent_runs,
        audit_log=audit_log,
        settings=_base_settings(),
    )

    message = _make_message("@hospo_bot please fix freezer")
    draft = service.create_draft_from_tagged_message(message, bot_username="hospo_bot")

    assert draft is not None
    assert draft.status == "pending_confirm"
    assert draft.draft_task_json["title"] == "Fix freezer"
    assert draft.draft_task_json["llm_status"] == "validated"
    assert draft.draft_task_json["requires_operator_edit"] is False
    assert len(agent_runs.list_all()) == 1
    assert len(audit_log.list_all()) == 1


def test_task_extraction_falls_back_on_invalid_llm() -> None:
    response = LlmResponse(
        output_text="not-json",
        model="gemini-test",
        usage=LlmUsage(prompt_tokens=5, completion_tokens=2, total_tokens=7),
    )
    llm_client = InMemoryLlmClient([response])
    draft_store = InMemoryTaskDraftStore()
    agent_runs = InMemoryAgentRunStore()
    audit_log = InMemoryAuditLogStore()
    settings = TaskExtractionSettings(
        enabled=True,
        max_output_tokens=200,
        require_human_confirmation=True,
        max_json_repair_attempts=0,
        draft_expiry_days=3,
    )
    service = TaskDraftService(
        llm_client=llm_client,
        draft_store=draft_store,
        agent_runs=agent_runs,
        audit_log=audit_log,
        settings=settings,
    )

    message = _make_message("@hospo_bot broken freezer")
    draft = service.create_draft_from_tagged_message(message, bot_username="hospo_bot")

    assert draft is not None
    assert draft.draft_task_json["llm_status"] == "fallback"
    assert draft.draft_task_json["requires_operator_edit"] is True
    assert draft.draft_task_json["confidence"] == 0.0
    assert agent_runs.list_all()[0].status == "fallback"
    assert audit_log.list_all()[0].status == "fallback"


def test_task_extraction_from_email_forward() -> None:
    payload = {
        "title": "Order more napkins",
        "summary": "Stock is low for napkins.",
        "suggested_severity": "P2",
        "confidence": 0.6,
        "questions_for_operator": ["Which supplier should we use?"],
    }
    response = LlmResponse(
        output_text=json.dumps(payload),
        model="gemini-test",
        usage=LlmUsage(prompt_tokens=9, completion_tokens=11, total_tokens=20),
    )
    llm_client = InMemoryLlmClient([response])
    draft_store = InMemoryTaskDraftStore()
    agent_runs = InMemoryAgentRunStore()
    audit_log = InMemoryAuditLogStore()
    gcs = InMemoryGcsClient()
    attachment_store = AttachmentStore(gcs=gcs, bucket="evidence-bucket")
    service = TaskDraftService(
        llm_client=llm_client,
        draft_store=draft_store,
        agent_runs=agent_runs,
        audit_log=audit_log,
        settings=_base_settings(),
        attachment_store=attachment_store,
    )

    forward = EmailForward(
        tenant_id="tenant-1",
        site_id="site-1",
        message_id="email-1",
        from_email="owner@example.com",
        subject="Supplies",
        operator_comment="Please action",
        body_excerpt="We are running out of napkins.",
    )
    attachments = [
        EmailAttachment(
            file_name="menu.pdf",
            content_type="application/pdf",
            data=b"pdf-bytes",
        )
    ]
    draft = service.create_draft_from_email_forward(forward, attachments=attachments)

    assert draft.source_type == "email_forward"
    assert "Subject: Supplies" in draft.draft_task_json["source_text"]
    assert draft.draft_task_json["attachment_gcs_uris"]
    stored_uri = draft.draft_task_json["attachment_gcs_uris"][0]
    assert stored_uri.startswith("gs://evidence-bucket/")
    assert gcs.get_bytes(stored_uri) == b"pdf-bytes"
    bundle = draft.draft_task_json["evidence_bundle"]
    assert bundle["evidence_links"][0]["type"] == "gcs_uri"
