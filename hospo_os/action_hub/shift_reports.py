from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping
from uuid import uuid4

from hospo_os.action_hub.candidates import Candidate, CandidateStore
from hospo_os.audit_log import AuditLogEntry, AuditLogStore

ShiftReportPolicyProvider = Callable[[str, str | None], Mapping[str, Any]]


@dataclass(frozen=True)
class ShiftReportFollowup:
    bullet_id: str | None
    text: str
    created_at: datetime | None
    section_type: str | None
    workstream_hint: str | None
    attachments: list[str]
    raw: Mapping[str, Any]


@dataclass(frozen=True)
class ShiftReportFollowupsPayload:
    tenant_id: str
    site_id: str | None
    shift_report_id: str
    service_date: str | None
    meal_period: str | None
    followups: list[ShiftReportFollowup]
    raw_payload: Mapping[str, Any]
    source_agent: str | None = None


@dataclass(frozen=True)
class ShiftReportCaptureSettings:
    enabled: bool
    mode: str
    max_candidates_per_shift_report: int
    safety_bypass_enabled: bool
    overflow_candidate_enabled: bool
    overflow_bucket_id: str
    max_followups_chars_per_item: int


DEFAULT_MAX_CANDIDATES = 5
DEFAULT_OVERFLOW_BUCKET = "ops_overflow"
DEFAULT_MAX_FOLLOWUP_CHARS = 400
DEFAULT_MODE = "candidates_only"

SAFETY_KEYWORDS = (
    "unsafe",
    "hazard",
    "injury",
    "allergen",
    "fire",
    "gas",
    "electric",
    "shock",
    "poison",
    "leak",
    "broken",
    "no hot water",
)
URGENT_KEYWORDS = ("asap", "urgent", "today", "tomorrow", "by friday", "by monday")
OBLIGATION_KEYWORDS = ("must", "need to", "call", "fix", "book", "chase", "order")
SEVERITY_KEYWORDS = ("broken", "leak", "down", "failed", "danger", "unsafe")


class ShiftReportFollowupsService:
    def __init__(
        self,
        *,
        candidate_store: CandidateStore,
        audit_log: AuditLogStore,
        policy_provider: ShiftReportPolicyProvider | None = None,
    ) -> None:
        self._candidate_store = candidate_store
        self._audit_log = audit_log
        self._policy_provider = policy_provider

    def handle_event(self, event: Mapping[str, Any]) -> dict[str, Any] | None:
        name = _event_name(event)
        if name and name != "shift_report.submitted":
            return None
        payload = parse_shift_report_followups_event(event)
        if not payload:
            return None
        return self.process_followups(payload)

    def process_followups(self, payload: ShiftReportFollowupsPayload) -> dict[str, Any]:
        settings = self._resolve_settings(payload.tenant_id, payload.site_id)
        if not settings.enabled or settings.mode == "off":
            return {
                "status": "disabled",
                "shift_report_id": payload.shift_report_id,
            }
        if not payload.followups:
            self._log_audit(
                tenant_id=payload.tenant_id,
                site_id=payload.site_id,
                action="shift_report_followups",
                status="noop",
                message="No followups",
                payload={
                    "shift_report_id": payload.shift_report_id,
                    "created_count": 0,
                    "overflow_created": False,
                },
            )
            return {
                "status": "no_followups",
                "shift_report_id": payload.shift_report_id,
            }

        existing_signatures = _existing_signatures(
            self._candidate_store,
            payload.tenant_id,
            payload.shift_report_id,
        )
        deduped = []
        for index, followup in enumerate(payload.followups):
            signature = _followup_signature(followup, index)
            if signature in existing_signatures:
                continue
            deduped.append((signature, followup, index))

        if not deduped:
            return {
                "status": "deduped",
                "shift_report_id": payload.shift_report_id,
            }

        safety_items: list[tuple[str, ShiftReportFollowup, int]] = []
        remaining: list[tuple[str, ShiftReportFollowup, int]] = []
        for signature, followup, index in deduped:
            if settings.safety_bypass_enabled and _is_safety_followup(followup):
                safety_items.append((signature, followup, index))
            else:
                remaining.append((signature, followup, index))

        ranked = sorted(remaining, key=_rank_followup, reverse=True)
        max_candidates = max(settings.max_candidates_per_shift_report, 0)
        selected = ranked[:max_candidates] if max_candidates > 0 else []
        overflow_items = ranked[max_candidates:] if max_candidates > 0 else ranked

        created: list[Candidate] = []
        safety_signatures = {item[0] for item in safety_items}
        for signature, followup, index in safety_items + selected:
            candidate = self._create_candidate(
                payload,
                followup,
                signature=signature,
                index=index,
                settings=settings,
                is_overflow=False,
                safety_bypass=signature in safety_signatures,
            )
            created.append(candidate)

        overflow_created = False
        if (
            settings.overflow_candidate_enabled
            and overflow_items
            and "overflow" not in existing_signatures
        ):
            overflow_candidate = self._create_overflow_candidate(
                payload,
                overflow_items,
                settings=settings,
            )
            created.append(overflow_candidate)
            overflow_created = True

        bypass_applied = bool(safety_items)
        self._log_audit(
            tenant_id=payload.tenant_id,
            site_id=payload.site_id,
            action="shift_report_followups",
            status="success",
            message=None,
            payload={
                "shift_report_id": payload.shift_report_id,
                "created_count": len(created),
                "overflow_created": overflow_created,
                "safety_bypass_applied": bypass_applied,
                "source_agent": payload.source_agent,
            },
        )
        return {
            "status": "created",
            "shift_report_id": payload.shift_report_id,
            "created_count": len(created),
            "overflow_created": overflow_created,
            "safety_bypass_applied": bypass_applied,
        }

    def _create_candidate(
        self,
        payload: ShiftReportFollowupsPayload,
        followup: ShiftReportFollowup,
        *,
        signature: str,
        index: int,
        settings: ShiftReportCaptureSettings,
        is_overflow: bool,
        safety_bypass: bool,
    ) -> Candidate:
        now = datetime.now(timezone.utc)
        cleaned_text = _truncate(followup.text.strip(), settings.max_followups_chars_per_item)
        title = _fallback_title(cleaned_text)
        severity = "P1" if safety_bypass else "P2"
        attachments = list(followup.attachments or [])
        candidate_task_json: dict[str, Any] = {
            "title": title,
            "summary": cleaned_text,
            "suggested_severity": severity,
            "suggested_assigned_role": _triage_owner_role(
                self._policy_provider,
                payload.tenant_id,
                payload.site_id,
            ),
            "bucket_id": None,
            "confidence": 0.0,
            "requires_operator_edit": True,
            "source_text": cleaned_text,
            "source": {
                "source_type": "shift_report",
                "source_record_id": payload.shift_report_id,
            },
            "attachment_gcs_uris": attachments,
            "evidence_bundle": {
                "source_record_ids": [payload.shift_report_id],
                "confidence": 0.0,
            },
            "source_refs": {
                "shift_report_id": payload.shift_report_id,
                "followup_bullet_ids": [followup.bullet_id] if followup.bullet_id else [],
            },
        }
        created_by_provider_user_id = _first_string(
            followup.raw.get("entered_by_user_id") if isinstance(followup.raw, Mapping) else None,
            followup.raw.get("author_user_id") if isinstance(followup.raw, Mapping) else None,
        )
        candidate = Candidate(
            tenant_id=payload.tenant_id,
            candidate_id=str(uuid4()),
            site_id=payload.site_id,
            created_by_provider=payload.source_agent or "cadence_engine",
            created_by_provider_user_id=created_by_provider_user_id,
            source_type="shift_report",
            source_record_id=payload.shift_report_id,
            candidate_task_json=candidate_task_json,
            status="pending_triage",
            created_at=now,
            updated_at=now,
            resolved_task_id=None,
            dismissed_reason=None,
            metadata={
                "shift_report_id": payload.shift_report_id,
                "followup_signature": signature,
                "followup_index": index,
                "followup_bullet_id": followup.bullet_id,
                "section_type": followup.section_type,
                "workstream_hint": followup.workstream_hint,
                "is_overflow": is_overflow,
                "safety_bypass": safety_bypass,
            },
        )
        self._candidate_store.create(candidate)
        return candidate

    def _create_overflow_candidate(
        self,
        payload: ShiftReportFollowupsPayload,
        overflow_items: list[tuple[str, ShiftReportFollowup, int]],
        *,
        settings: ShiftReportCaptureSettings,
    ) -> Candidate:
        now = datetime.now(timezone.utc)
        lines = []
        bullet_ids: list[str] = []
        for _signature, followup, _index in overflow_items:
            cleaned = _truncate(followup.text.strip(), settings.max_followups_chars_per_item)
            lines.append(f"- {cleaned}")
            if followup.bullet_id:
                bullet_ids.append(followup.bullet_id)
        summary = "Overflow follow-ups:\n" + "\n".join(lines)
        candidate_task_json: dict[str, Any] = {
            "title": "Overflow follow-ups from shift report",
            "summary": summary,
            "suggested_severity": "P3",
            "suggested_assigned_role": _triage_owner_role(
                self._policy_provider,
                payload.tenant_id,
                payload.site_id,
            ),
            "bucket_id": settings.overflow_bucket_id,
            "confidence": 0.0,
            "requires_operator_edit": True,
            "source_text": summary,
            "source": {
                "source_type": "shift_report",
                "source_record_id": payload.shift_report_id,
            },
            "evidence_bundle": {
                "source_record_ids": [payload.shift_report_id],
                "confidence": 0.0,
            },
            "source_refs": {
                "shift_report_id": payload.shift_report_id,
                "followup_bullet_ids": bullet_ids,
            },
            "overflow_count": len(overflow_items),
        }
        candidate = Candidate(
            tenant_id=payload.tenant_id,
            candidate_id=str(uuid4()),
            site_id=payload.site_id,
            created_by_provider=payload.source_agent or "cadence_engine",
            created_by_provider_user_id=None,
            source_type="shift_report",
            source_record_id=payload.shift_report_id,
            candidate_task_json=candidate_task_json,
            status="pending_triage",
            created_at=now,
            updated_at=now,
            resolved_task_id=None,
            dismissed_reason=None,
            metadata={
                "shift_report_id": payload.shift_report_id,
                "followup_signature": "overflow",
                "followup_bullet_ids": bullet_ids,
                "is_overflow": True,
                "overflow_count": len(overflow_items),
            },
        )
        self._candidate_store.create(candidate)
        return candidate

    def _resolve_settings(self, tenant_id: str, site_id: str | None) -> ShiftReportCaptureSettings:
        policy: Mapping[str, Any] = {}
        if self._policy_provider:
            try:
                policy = self._policy_provider(tenant_id, site_id) or {}
            except Exception:
                policy = {}
        return shift_report_settings_from_policy(policy)

    def _log_audit(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        action: str,
        status: str,
        message: str | None,
        payload: Mapping[str, Any],
    ) -> None:
        entry = AuditLogEntry(
            tenant_id=tenant_id,
            site_id=site_id,
            actor_id=None,
            action=action,
            status=status,
            message=message,
            created_at=datetime.now(timezone.utc),
            payload=payload,
        )
        self._audit_log.log(entry)


def shift_report_settings_from_policy(policy: Mapping[str, Any]) -> ShiftReportCaptureSettings:
    capture = policy.get("capture") if isinstance(policy, Mapping) else None
    capture = capture if isinstance(capture, Mapping) else {}
    shift_reports = capture.get("shift_reports") if isinstance(capture, Mapping) else None
    shift_reports = shift_reports if isinstance(shift_reports, Mapping) else {}

    enabled = bool(shift_reports.get("enabled", True))
    mode = str(shift_reports.get("mode", DEFAULT_MODE))
    max_candidates = _safe_int(
        shift_reports.get("max_candidates_per_shift_report"),
        DEFAULT_MAX_CANDIDATES,
    )
    safety_bypass = bool(shift_reports.get("safety_bypass_enabled", True))
    overflow_enabled = bool(shift_reports.get("overflow_candidate_enabled", True))
    overflow_bucket_id = str(shift_reports.get("overflow_bucket_id", DEFAULT_OVERFLOW_BUCKET))
    max_chars = _safe_int(
        shift_reports.get("max_followups_chars_per_item"),
        DEFAULT_MAX_FOLLOWUP_CHARS,
    )
    max_candidates = max(0, min(max_candidates, 50))
    max_chars = max(40, min(max_chars, 2000))
    return ShiftReportCaptureSettings(
        enabled=enabled,
        mode=mode,
        max_candidates_per_shift_report=max_candidates,
        safety_bypass_enabled=safety_bypass,
        overflow_candidate_enabled=overflow_enabled,
        overflow_bucket_id=overflow_bucket_id,
        max_followups_chars_per_item=max_chars,
    )


def parse_shift_report_followups_event(
    event: Mapping[str, Any],
) -> ShiftReportFollowupsPayload | None:
    payload = event.get("payload") if isinstance(event.get("payload"), Mapping) else event
    if not isinstance(payload, Mapping):
        return None
    shift_report_id = _first_string(
        payload.get("shift_report_id"),
        payload.get("shift_report_instance_id"),
        payload.get("source_id"),
    )
    if not shift_report_id:
        return None
    tenant_id = _first_string(payload.get("tenant_id"), event.get("tenant_id"))
    if not tenant_id:
        return None
    site_id = _first_string(payload.get("site_id"), event.get("site_id"))
    service_date = _first_string(
        payload.get("service_date"),
        payload.get("service_date_local"),
        _nested_string(payload.get("period"), "service_date"),
    )
    meal_period = _first_string(
        payload.get("meal_period"),
        payload.get("service_name"),
        payload.get("service_id"),
        _nested_string(payload.get("period"), "service_name"),
    )
    followups_raw = payload.get("followups")
    if not isinstance(followups_raw, list):
        followups_raw = []
    followups: list[ShiftReportFollowup] = []
    for item in followups_raw:
        if not isinstance(item, Mapping):
            continue
        text = _first_string(item.get("text"), item.get("bullet_text"))
        if not text:
            continue
        bullet_id = _first_string(item.get("followup_bullet_id"), item.get("bullet_id"))
        created_at = _parse_timestamp(
            _first_string(item.get("captured_at_utc"), item.get("created_at"))
        )
        section_type = _first_string(item.get("section_type"))
        workstream_hint = _first_string(item.get("workstream_hint"))
        attachments = _extract_attachments(item)
        followups.append(
            ShiftReportFollowup(
                bullet_id=bullet_id,
                text=str(text),
                created_at=created_at,
                section_type=section_type,
                workstream_hint=workstream_hint,
                attachments=attachments,
                raw=item,
            )
        )
    if not followups:
        return ShiftReportFollowupsPayload(
            tenant_id=str(tenant_id),
            site_id=site_id,
            shift_report_id=str(shift_report_id),
            service_date=service_date,
            meal_period=meal_period,
            followups=[],
            raw_payload=payload,
            source_agent=_first_string(event.get("from_agent")),
        )
    return ShiftReportFollowupsPayload(
        tenant_id=str(tenant_id),
        site_id=site_id,
        shift_report_id=str(shift_report_id),
        service_date=service_date,
        meal_period=meal_period,
        followups=followups,
        raw_payload=payload,
        source_agent=_first_string(event.get("from_agent")),
    )


def _extract_attachments(item: Mapping[str, Any]) -> list[str]:
    attachments = item.get("attachments")
    if not isinstance(attachments, list):
        return []
    uris: list[str] = []
    for attachment in attachments:
        if not isinstance(attachment, Mapping):
            continue
        uri = _first_string(
            attachment.get("storage_uri"),
            attachment.get("gcs_uri"),
            attachment.get("uri"),
        )
        if uri:
            uris.append(uri)
    return uris


def _first_string(*values: Any) -> str | None:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _nested_string(container: Any, key: str) -> str | None:
    if isinstance(container, Mapping):
        return _first_string(container.get(key))
    return None


def _event_name(event: Mapping[str, Any]) -> str | None:
    return _first_string(
        event.get("name"),
        event.get("event_type"),
    )


def _parse_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except ValueError:
        return None


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _truncate(text: str, max_len: int) -> str:
    if len(text) <= max_len:
        return text
    return text[:max_len]


def _fallback_title(text: str) -> str:
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return "Follow-up requires review"
    return _truncate(cleaned, 120)


def _is_safety_followup(followup: ShiftReportFollowup) -> bool:
    raw_flag = followup.raw.get("safety_risk") if isinstance(followup.raw, Mapping) else None
    if isinstance(raw_flag, bool) and raw_flag:
        return True
    lower = followup.text.lower()
    return any(keyword in lower for keyword in SAFETY_KEYWORDS)


def _followup_signature(followup: ShiftReportFollowup, index: int) -> str:
    if followup.bullet_id:
        return followup.bullet_id
    normalized = " ".join(followup.text.lower().split())
    return f"idx:{index}:{normalized}"


def _rank_followup(item: tuple[str, ShiftReportFollowup, int]) -> tuple[int, int]:
    _signature, followup, index = item
    score = _score_text(followup.text)
    return (score, -index)


def _score_text(text: str) -> int:
    lower = text.lower()
    score = 0
    score += 3 * sum(1 for keyword in URGENT_KEYWORDS if keyword in lower)
    score += 2 * sum(1 for keyword in SEVERITY_KEYWORDS if keyword in lower)
    score += 1 * sum(1 for keyword in OBLIGATION_KEYWORDS if keyword in lower)
    return score


def _existing_signatures(
    candidate_store: CandidateStore,
    tenant_id: str,
    shift_report_id: str,
) -> set[str]:
    signatures: set[str] = set()
    for candidate in candidate_store.list_all():
        if candidate.tenant_id != tenant_id:
            continue
        if candidate.source_type != "shift_report":
            continue
        if candidate.metadata.get("shift_report_id") != shift_report_id:
            continue
        signature = candidate.metadata.get("followup_signature")
        if isinstance(signature, str):
            signatures.add(signature)
        bullet_ids = candidate.metadata.get("followup_bullet_ids")
        if isinstance(bullet_ids, list):
            for bullet_id in bullet_ids:
                if isinstance(bullet_id, str) and bullet_id.strip():
                    signatures.add(bullet_id.strip())
    return signatures


def _triage_owner_role(
    policy_provider: ShiftReportPolicyProvider | None,
    tenant_id: str,
    site_id: str | None,
) -> str | None:
    if not policy_provider:
        return None
    try:
        policy = policy_provider(tenant_id, site_id) or {}
    except Exception:
        return None
    routing = policy.get("routing") if isinstance(policy, Mapping) else None
    routing = routing if isinstance(routing, Mapping) else {}
    role = routing.get("triage_owner_role")
    return str(role) if role else None
