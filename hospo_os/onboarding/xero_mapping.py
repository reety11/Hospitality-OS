from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping, Sequence
from uuid import uuid4

from hospo_os.audit_log import AuditLogEntry, AuditLogStore
from hospo_os.auth.identity import IdentityStore, UnboundUserError
from hospo_os.auth.rbac import RBACError, UserContext, assert_role_allowed
from hospo_os.event_log import EventLogEntry, EventLogStore
from hospo_os.llm.gemini import LlmClient, LlmClientError, LlmResponse
from hospo_os.telegram.client import TelegramClient, TelegramInlineButton

CLARIFICATION_STATUS_OPEN = "open"
CLARIFICATION_STATUS_ESCALATED = "needs_client_input"
CLARIFICATION_STATUS_RESOLVED = "resolved"

DECISION_TYPE_XERO_CONTACT_DEDUPE = "xero_contact_dedupe"

CALLBACK_PREFIX = "onb_clarify"
CALLBACK_SCOPE_PROVIDER = "prov"
CALLBACK_SCOPE_CLIENT = "client"
CALLBACK_ACTION_NEEDS_CLIENT = "needs_client"
CALLBACK_ACTION_CHOOSE = "choose"
CALLBACK_DELIMITER = "|"

MAX_LLM_TOKENS = 120

STOP_WORDS = {
    "pty",
    "ltd",
    "limited",
    "co",
    "company",
    "inc",
    "llc",
    "plc",
    "the",
    "group",
    "holdings",
}


@dataclass(frozen=True)
class XeroContact:
    contact_id: str
    name: str
    normalized_name: str
    core_key: str
    raw: Mapping[str, Any]


@dataclass(frozen=True)
class DuplicateCluster:
    cluster_id: str
    match_type: str
    normalized_name: str
    candidates: tuple[XeroContact, ...]
    explanation: str | None = None


@dataclass(frozen=True)
class ClarificationRequest:
    tenant_id: str
    clarification_id: str
    status: str
    question: str
    asked_to_user_id: str | None
    asked_at: datetime
    evidence: Mapping[str, Any]
    resolution: Mapping[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "clarification_id": self.clarification_id,
            "status": self.status,
            "question": self.question,
            "asked_to_user_id": self.asked_to_user_id,
            "asked_at": self.asked_at.isoformat(),
            "evidence": dict(self.evidence),
            "resolution": dict(self.resolution) if self.resolution else None,
        }


class ClarificationStore:
    def record(self, request: ClarificationRequest) -> tuple[ClarificationRequest, bool]:
        raise NotImplementedError

    def get(self, tenant_id: str, clarification_id: str) -> ClarificationRequest | None:
        raise NotImplementedError

    def update(self, request: ClarificationRequest) -> ClarificationRequest:
        raise NotImplementedError

    def list_open(self, tenant_id: str) -> list[ClarificationRequest]:
        raise NotImplementedError

    def list_all(self) -> list[ClarificationRequest]:
        raise NotImplementedError


class InMemoryClarificationStore(ClarificationStore):
    def __init__(self) -> None:
        self._records: dict[tuple[str, str], ClarificationRequest] = {}

    def record(self, request: ClarificationRequest) -> tuple[ClarificationRequest, bool]:
        key = (request.tenant_id, request.clarification_id)
        existing = self._records.get(key)
        if existing:
            return existing, False
        self._records[key] = request
        return request, True

    def get(self, tenant_id: str, clarification_id: str) -> ClarificationRequest | None:
        return self._records.get((tenant_id, clarification_id))

    def update(self, request: ClarificationRequest) -> ClarificationRequest:
        key = (request.tenant_id, request.clarification_id)
        self._records[key] = request
        return request

    def list_open(self, tenant_id: str) -> list[ClarificationRequest]:
        open_states = {CLARIFICATION_STATUS_OPEN, CLARIFICATION_STATUS_ESCALATED}
        return [
            request
            for request in self._records.values()
            if request.tenant_id == tenant_id and request.status in open_states
        ]

    def list_all(self) -> list[ClarificationRequest]:
        return list(self._records.values())


@dataclass(frozen=True)
class MappingDecision:
    tenant_id: str
    decision_id: str
    decision_type: str
    entity_key: str
    choice_id: str
    decided_by_user_id: str
    decided_at: datetime
    supersedes_decision_id: str | None = None
    superseded_at: datetime | None = None
    metadata: Mapping[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "decision_id": self.decision_id,
            "decision_type": self.decision_type,
            "entity_key": self.entity_key,
            "choice_id": self.choice_id,
            "decided_by_user_id": self.decided_by_user_id,
            "decided_at": self.decided_at.isoformat(),
            "supersedes_decision_id": self.supersedes_decision_id,
            "superseded_at": self.superseded_at.isoformat() if self.superseded_at else None,
            "metadata": dict(self.metadata) if self.metadata else None,
        }


class MappingDecisionStore:
    def record(self, decision: MappingDecision) -> MappingDecision:
        raise NotImplementedError

    def get_active(
        self, tenant_id: str, decision_type: str, entity_key: str
    ) -> MappingDecision | None:
        raise NotImplementedError

    def list_all(self) -> list[MappingDecision]:
        raise NotImplementedError


class InMemoryMappingDecisionStore(MappingDecisionStore):
    def __init__(self) -> None:
        self._decisions: dict[str, MappingDecision] = {}
        self._active: dict[tuple[str, str, str], str] = {}

    def record(self, decision: MappingDecision) -> MappingDecision:
        key = (decision.tenant_id, decision.decision_type, decision.entity_key)
        existing_id = self._active.get(key)
        if existing_id:
            existing = self._decisions[existing_id]
            if (
                existing.choice_id == decision.choice_id
                and existing.decided_by_user_id == decision.decided_by_user_id
                and existing.superseded_at is None
            ):
                return existing
            superseded = replace(existing, superseded_at=decision.decided_at)
            self._decisions[existing_id] = superseded
            decision = replace(decision, supersedes_decision_id=existing_id)
        self._decisions[decision.decision_id] = decision
        self._active[key] = decision.decision_id
        return decision

    def get_active(
        self, tenant_id: str, decision_type: str, entity_key: str
    ) -> MappingDecision | None:
        existing_id = self._active.get((tenant_id, decision_type, entity_key))
        if not existing_id:
            return None
        return self._decisions.get(existing_id)

    def list_all(self) -> list[MappingDecision]:
        return list(self._decisions.values())


@dataclass(frozen=True)
class MappingRunResult:
    tenant_id: str
    xero_snapshot_id: str
    clusters: tuple[DuplicateCluster, ...]
    clarifications: tuple[ClarificationRequest, ...]
    skipped_due_to_limit: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "xero_snapshot_id": self.xero_snapshot_id,
            "clusters": [
                {
                    "cluster_id": cluster.cluster_id,
                    "match_type": cluster.match_type,
                    "normalized_name": cluster.normalized_name,
                    "candidates": [
                        {
                            "contact_id": candidate.contact_id,
                            "name": candidate.name,
                            "normalized_name": candidate.normalized_name,
                        }
                        for candidate in cluster.candidates
                    ],
                    "explanation": cluster.explanation,
                }
                for cluster in self.clusters
            ],
            "clarifications": [request.as_dict() for request in self.clarifications],
            "skipped_due_to_limit": self.skipped_due_to_limit,
        }


class XeroMappingService:
    def __init__(
        self,
        *,
        identity_store: IdentityStore,
        telegram_client: TelegramClient,
        clarification_store: ClarificationStore,
        mapping_store: MappingDecisionStore,
        audit_log: AuditLogStore,
        event_store: EventLogStore | None,
        config_provider: CallableConfigProvider,
        llm_client: LlmClient | None = None,
    ) -> None:
        self._identity_store = identity_store
        self._telegram = telegram_client
        self._clarifications = clarification_store
        self._mappings = mapping_store
        self._audit_log = audit_log
        self._event_store = event_store
        self._config_provider = config_provider
        self._llm_client = llm_client

    def run_mapping(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        xero_snapshot_id: str,
        records: Sequence[Mapping[str, Any]],
        now_utc: datetime | None = None,
    ) -> MappingRunResult:
        resolved_now = now_utc or datetime.now(timezone.utc)
        contacts = extract_xero_contacts(records)
        clusters = build_duplicate_clusters(contacts)
        clusters = self._attach_explanations(
            tenant_id=tenant_id,
            site_id=site_id,
            clusters=clusters,
            now=resolved_now,
        )
        config = _safe_config(self._config_provider, tenant_id, site_id)
        clarifications_cfg = config.get("clarifications", {}) if isinstance(config, Mapping) else {}
        max_open = _coerce_int(clarifications_cfg.get("max_open_clarifications"), default=30)
        provider_first = _coerce_bool(clarifications_cfg.get("provider_first"), default=True)

        open_count = len(self._clarifications.list_open(tenant_id))
        created_requests: list[ClarificationRequest] = []
        skipped = 0
        for cluster in clusters:
            if open_count >= max_open:
                skipped += 1
                continue
            clarification_id = build_clarification_id(tenant_id, xero_snapshot_id, cluster)
            evidence = build_cluster_evidence(cluster=cluster, snapshot_id=xero_snapshot_id)
            question = build_clarification_question(cluster)
            provider_binding = self._identity_store.find_first_by_role(
                tenant_id=tenant_id,
                role="provider_onboarding_admin",
                site_id=site_id,
            )
            asked_to = provider_binding.hospo_user_id if provider_binding else None
            clarification = ClarificationRequest(
                tenant_id=tenant_id,
                clarification_id=clarification_id,
                status=CLARIFICATION_STATUS_OPEN,
                question=question,
                asked_to_user_id=asked_to,
                asked_at=resolved_now,
                evidence=evidence,
                resolution=None,
            )
            stored, created = self._clarifications.record(clarification)
            if created:
                open_count += 1
                self._log_audit(
                    tenant_id=tenant_id,
                    site_id=site_id,
                    actor_id=asked_to,
                    action="onboarding_clarification_created",
                    status="success",
                    message="Clarification created for Xero mapping",
                    payload={
                        "clarification_id": clarification_id,
                        "cluster_id": cluster.cluster_id,
                        "match_type": cluster.match_type,
                        "normalized_name": cluster.normalized_name,
                    },
                    created_at=resolved_now,
                )
                if provider_first and provider_binding:
                    self._send_provider_prompt(
                        binding=provider_binding,
                        cluster=cluster,
                        clarification_id=clarification_id,
                        snapshot_id=xero_snapshot_id,
                    )
                elif not provider_first:
                    self._send_client_prompt(
                        tenant_id=tenant_id,
                        site_id=site_id,
                        clarification_id=clarification_id,
                        cluster=cluster,
                        snapshot_id=xero_snapshot_id,
                    )
            created_requests.append(stored)

        return MappingRunResult(
            tenant_id=tenant_id,
            xero_snapshot_id=xero_snapshot_id,
            clusters=tuple(clusters),
            clarifications=tuple(created_requests),
            skipped_due_to_limit=skipped,
        )

    def handle_callback(
        self,
        *,
        tenant_id: str,
        telegram_user_id: str | None,
        callback_data: str | None,
        chat_id: str | None,
    ) -> dict[str, Any] | None:
        parsed = parse_clarification_callback(callback_data)
        if not parsed:
            return None
        if not telegram_user_id:
            return {"status": "ignored", "reason": "missing_user"}
        scope, clarification_id, action, choice_id = parsed
        try:
            binding = self._identity_store.require_binding(tenant_id, telegram_user_id)
        except UnboundUserError:
            return {"status": "denied", "reason": "unbound_user"}

        user = UserContext(
            tenant_id=binding.tenant_id,
            user_id=binding.hospo_user_id,
            roles=binding.roles,
            site_ids=binding.site_ids,
            active=binding.active,
        )

        clarification = self._clarifications.get(tenant_id, clarification_id)
        if not clarification:
            return {"status": "not_found", "clarification_id": clarification_id}

        if scope == CALLBACK_SCOPE_PROVIDER:
            try:
                assert_role_allowed("onboarding_clarification_provider", user)
            except RBACError as exc:
                return {"status": "denied", "reason": str(exc)}
            if action == CALLBACK_ACTION_NEEDS_CLIENT:
                updated = self._mark_needs_client(
                    tenant_id=tenant_id,
                    site_id=_resolve_primary_site(binding.site_ids),
                    clarification=clarification,
                    actor_id=binding.hospo_user_id,
                )
                if chat_id:
                    self._telegram.send_message(
                        chat_id=chat_id,
                        text="Escalated to client admin for confirmation.",
                    )
                return {"status": "escalated", "clarification_id": updated.clarification_id}
            if action == CALLBACK_ACTION_CHOOSE and choice_id:
                if not _choice_in_evidence(clarification, choice_id):
                    return {"status": "denied", "reason": "invalid_choice"}
                resolved = self._resolve_with_decision(
                    clarification=clarification,
                    actor_id=binding.hospo_user_id,
                    choice_id=choice_id,
                    source="provider",
                )
                if chat_id:
                    self._telegram.send_message(
                        chat_id=chat_id,
                        text="Clarification resolved. Mapping decision recorded.",
                    )
                return {"status": "resolved", "clarification_id": resolved.clarification_id}
            return {"status": "ignored", "reason": "unsupported_action"}

        if scope == CALLBACK_SCOPE_CLIENT:
            try:
                assert_role_allowed("onboarding_clarification_client", user)
            except RBACError as exc:
                return {"status": "denied", "reason": str(exc)}
            if action == CALLBACK_ACTION_CHOOSE and choice_id:
                if not _choice_in_evidence(clarification, choice_id):
                    return {"status": "denied", "reason": "invalid_choice"}
                resolved = self._resolve_with_decision(
                    clarification=clarification,
                    actor_id=binding.hospo_user_id,
                    choice_id=choice_id,
                    source="client",
                )
                if chat_id:
                    self._telegram.send_message(
                        chat_id=chat_id,
                        text="Thanks! Your selection has been recorded.",
                    )
                return {"status": "resolved", "clarification_id": resolved.clarification_id}
            return {"status": "ignored", "reason": "unsupported_action"}

        return {"status": "ignored", "reason": "invalid_scope"}

    def _mark_needs_client(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        clarification: ClarificationRequest,
        actor_id: str,
    ) -> ClarificationRequest:
        resolved_now = datetime.now(timezone.utc)
        client_binding = self._send_client_prompt(
            tenant_id=tenant_id,
            site_id=site_id,
            clarification_id=clarification.clarification_id,
            cluster=_cluster_from_evidence(clarification.evidence),
            snapshot_id=clarification.evidence.get("xero_snapshot_id", "unknown"),
        )
        updated = replace(
            clarification,
            status=CLARIFICATION_STATUS_ESCALATED,
            asked_at=resolved_now,
            asked_to_user_id=client_binding.hospo_user_id if client_binding else None,
            resolution={
                "escalated_by": actor_id,
                "escalated_at": resolved_now.isoformat(),
            },
        )
        updated = self._clarifications.update(updated)
        self._log_audit(
            tenant_id=tenant_id,
            site_id=site_id,
            actor_id=actor_id,
            action="onboarding_clarification_escalated",
            status="success",
            message="Clarification escalated to client",
            payload={"clarification_id": clarification.clarification_id},
            created_at=resolved_now,
        )
        return updated

    def _resolve_with_decision(
        self,
        *,
        clarification: ClarificationRequest,
        actor_id: str,
        choice_id: str,
        source: str,
    ) -> ClarificationRequest:
        resolved_now = datetime.now(timezone.utc)
        entity_key = str(
            clarification.evidence.get("cluster_key") or clarification.clarification_id
        )
        decision = MappingDecision(
            tenant_id=clarification.tenant_id,
            decision_id=str(uuid4()),
            decision_type=DECISION_TYPE_XERO_CONTACT_DEDUPE,
            entity_key=entity_key,
            choice_id=choice_id,
            decided_by_user_id=actor_id,
            decided_at=resolved_now,
            metadata={
                "clarification_id": clarification.clarification_id,
                "source": source,
            },
        )
        recorded = self._mappings.record(decision)
        resolved = replace(
            clarification,
            status=CLARIFICATION_STATUS_RESOLVED,
            resolution={
                "decision_id": recorded.decision_id,
                "choice_id": choice_id,
                "decided_by": actor_id,
                "decided_at": resolved_now.isoformat(),
            },
        )
        resolved = self._clarifications.update(resolved)
        self._log_audit(
            tenant_id=clarification.tenant_id,
            site_id=None,
            actor_id=actor_id,
            action="onboarding_mapping_decision",
            status="success",
            message="Mapping decision recorded",
            payload={
                "decision_id": recorded.decision_id,
                "clarification_id": clarification.clarification_id,
                "choice_id": choice_id,
            },
            created_at=resolved_now,
        )
        self._emit_decision_event(recorded, resolved_now)
        return resolved

    def _send_provider_prompt(
        self,
        *,
        binding: Any,
        cluster: DuplicateCluster,
        clarification_id: str,
        snapshot_id: str,
    ) -> None:
        text = build_provider_message(cluster, snapshot_id)
        buttons = build_provider_buttons(cluster, clarification_id)
        self._telegram.send_message(
            chat_id=binding.telegram_user_id,
            text=text,
            reply_markup=buttons,
        )

    def _send_client_prompt(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        clarification_id: str,
        cluster: DuplicateCluster,
        snapshot_id: str,
    ) -> Any | None:
        client_binding = self._identity_store.find_first_by_role(
            tenant_id=tenant_id,
            role="client_admin",
            site_id=site_id,
        )
        if not client_binding:
            return
        text = build_client_message(cluster, snapshot_id)
        buttons = build_client_buttons(cluster, clarification_id)
        self._telegram.send_message(
            chat_id=client_binding.telegram_user_id,
            text=text,
            reply_markup=buttons,
        )
        return client_binding

    def _attach_explanations(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        clusters: Sequence[DuplicateCluster],
        now: datetime,
    ) -> list[DuplicateCluster]:
        if not self._llm_client:
            return list(clusters)
        enriched: list[DuplicateCluster] = []
        for cluster in clusters:
            if cluster.explanation:
                enriched.append(cluster)
                continue
            try:
                response = self._llm_client.generate(
                    _build_llm_prompt(cluster),
                    max_output_tokens=MAX_LLM_TOKENS,
                )
                self._log_llm_usage(
                    tenant_id=tenant_id,
                    site_id=site_id,
                    response=response,
                    now=now,
                )
                explanation = response.output_text.strip()
            except LlmClientError:
                explanation = None
            if explanation:
                enriched.append(replace(cluster, explanation=explanation))
            else:
                enriched.append(cluster)
        return enriched

    def _log_llm_usage(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        response: LlmResponse,
        now: datetime,
    ) -> None:
        usage = response.usage
        self._audit_log.log(
            AuditLogEntry(
                tenant_id=tenant_id,
                site_id=site_id,
                actor_id=None,
                action="onboarding_llm_usage",
                status="success",
                message=None,
                created_at=now,
                payload={
                    "model": response.model,
                    "prompt_tokens": usage.prompt_tokens,
                    "completion_tokens": usage.completion_tokens,
                    "total_tokens": usage.total_tokens,
                },
            )
        )

    def _emit_decision_event(self, decision: MappingDecision, now: datetime) -> None:
        if not self._event_store:
            return
        idempotency_key = build_mapping_idempotency_key(decision.tenant_id, decision.entity_key)
        event = EventLogEntry(
            event_id=str(uuid4()),
            event_type="onboarding.mapping.decision_recorded",
            occurred_at=now,
            received_at=now,
            tenant_id=decision.tenant_id,
            site_id=None,
            source_system="onboarding",
            source_record_id=decision.decision_id,
            correlation_id=None,
            idempotency_key=idempotency_key,
            payload=decision.as_dict(),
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
        created_at: datetime,
    ) -> None:
        entry = AuditLogEntry(
            tenant_id=tenant_id,
            site_id=site_id,
            actor_id=actor_id,
            action=action,
            status=status,
            message=message,
            created_at=created_at,
            payload=dict(payload),
        )
        self._audit_log.log(entry)


CallableConfigProvider = Callable[[str, str | None], Mapping[str, Any]]


def normalize_supplier_name(name: str | None) -> str:
    if not name:
        return ""
    cleaned = unicodedata.normalize("NFKD", name)
    cleaned = cleaned.encode("ascii", "ignore").decode("ascii")
    cleaned = cleaned.lower().replace("&", " and ")
    cleaned = re.sub(r"[^a-z0-9]+", " ", cleaned)
    return " ".join(cleaned.split())


def normalize_supplier_key(name: str | None) -> str:
    normalized = normalize_supplier_name(name)
    if not normalized:
        return ""
    tokens = [token for token in normalized.split() if token and token not in STOP_WORDS]
    if not tokens:
        return normalized
    return " ".join(tokens)


def extract_xero_contacts(records: Sequence[Mapping[str, Any]]) -> list[XeroContact]:
    contacts: list[XeroContact] = []
    for record_index, record in enumerate(records):
        items = _extract_contact_items(record)
        for item_index, item in enumerate(items):
            if not isinstance(item, Mapping):
                continue
            name = _extract_contact_name(item)
            if not name:
                continue
            contact_id = _extract_contact_id(item, record_index, item_index)
            normalized_name = normalize_supplier_name(name)
            core_key = normalize_supplier_key(name)
            contacts.append(
                XeroContact(
                    contact_id=contact_id,
                    name=str(name),
                    normalized_name=normalized_name,
                    core_key=core_key,
                    raw=item,
                )
            )
    return contacts


def build_duplicate_clusters(contacts: Sequence[XeroContact]) -> list[DuplicateCluster]:
    exact_groups: dict[str, list[XeroContact]] = {}
    core_groups: dict[str, list[XeroContact]] = {}
    for contact in contacts:
        if contact.normalized_name:
            exact_groups.setdefault(contact.normalized_name, []).append(contact)
        if contact.core_key:
            core_groups.setdefault(contact.core_key, []).append(contact)

    clusters: list[DuplicateCluster] = []
    for name_key, grouped in exact_groups.items():
        if len(grouped) < 2:
            continue
        clusters.append(_build_cluster(name_key, grouped, match_type="exact"))

    for core_key, grouped in core_groups.items():
        if len(grouped) < 2:
            continue
        normalized_names = {
            contact.normalized_name for contact in grouped if contact.normalized_name
        }
        if len(normalized_names) == 1:
            continue
        clusters.append(_build_cluster(core_key, grouped, match_type="near"))

    return sorted(clusters, key=lambda cluster: (cluster.match_type, cluster.normalized_name))


def build_clarification_id(tenant_id: str, snapshot_id: str, cluster: DuplicateCluster) -> str:
    base = f"{tenant_id}:{snapshot_id}:{cluster.cluster_id}"
    digest = hashlib.sha1(base.encode("utf-8")).hexdigest()[:12]
    return f"xero:{snapshot_id}:{digest}"


def build_mapping_idempotency_key(tenant_id: str, entity_key: str) -> str:
    return f"{tenant_id}:{entity_key}:WF-ONB-XERO-MAPPING"


def build_clarification_question(cluster: DuplicateCluster) -> str:
    names = ", ".join(candidate.name for candidate in cluster.candidates)
    return f"Possible duplicate Xero suppliers/contacts detected: {names}."


def build_provider_message(cluster: DuplicateCluster, snapshot_id: str) -> str:
    details = "\n".join(
        f"- {candidate.name} (id {candidate.contact_id})" for candidate in cluster.candidates
    )
    return (
        "Xero supplier/contact dedupe needed.\n"
        f"Snapshot: {snapshot_id}\n"
        f"Match: {cluster.match_type} ({cluster.normalized_name})\n"
        f"Candidates:\n{details}\n"
        "Choose the canonical contact or escalate to client admin."
    )


def build_client_message(cluster: DuplicateCluster, snapshot_id: str) -> str:
    details = "\n".join(
        f"- {candidate.name} (id {candidate.contact_id})" for candidate in cluster.candidates
    )
    return (
        "We found similar supplier/contact names in Xero.\n"
        f"Snapshot: {snapshot_id}\n"
        f"Candidates:\n{details}\n"
        "Please choose the correct supplier/contact."
    )


def build_provider_buttons(
    cluster: DuplicateCluster, clarification_id: str
) -> list[list[TelegramInlineButton]]:
    buttons = _build_choice_buttons(cluster, clarification_id, CALLBACK_SCOPE_PROVIDER)
    buttons.append(
        [
            TelegramInlineButton(
                text="Needs client input",
                callback_data=build_clarification_callback(
                    CALLBACK_SCOPE_PROVIDER,
                    clarification_id,
                    CALLBACK_ACTION_NEEDS_CLIENT,
                    None,
                ),
            )
        ]
    )
    return buttons


def build_client_buttons(
    cluster: DuplicateCluster, clarification_id: str
) -> list[list[TelegramInlineButton]]:
    return _build_choice_buttons(cluster, clarification_id, CALLBACK_SCOPE_CLIENT)


def build_clarification_callback(
    scope: str,
    clarification_id: str,
    action: str,
    choice_id: str | None,
) -> str:
    suffix = choice_id or ""
    return CALLBACK_DELIMITER.join([CALLBACK_PREFIX, scope, clarification_id, action, suffix])


def parse_clarification_callback(
    callback_data: str | None,
) -> tuple[str, str, str, str | None] | None:
    if not callback_data:
        return None
    parts = callback_data.split(CALLBACK_DELIMITER)
    if len(parts) < 4:
        return None
    prefix, scope, clarification_id, action = parts[:4]
    if prefix != CALLBACK_PREFIX:
        return None
    choice_id = parts[4] if len(parts) > 4 and parts[4] else None
    return scope, clarification_id, action, choice_id


def build_cluster_evidence(cluster: DuplicateCluster, snapshot_id: str) -> dict[str, Any]:
    return {
        "cluster_id": cluster.cluster_id,
        "cluster_key": cluster.normalized_name,
        "match_type": cluster.match_type,
        "xero_snapshot_id": snapshot_id,
        "candidates": [
            {
                "contact_id": candidate.contact_id,
                "name": candidate.name,
                "normalized_name": candidate.normalized_name,
            }
            for candidate in cluster.candidates
        ],
        "explanation": cluster.explanation,
    }


def _build_cluster(
    name_key: str, grouped: Sequence[XeroContact], match_type: str
) -> DuplicateCluster:
    cluster_id = hashlib.sha1(
        f"{match_type}:{name_key}:{_cluster_contacts_key(grouped)}".encode("utf-8")
    ).hexdigest()[:12]
    explanation = None
    return DuplicateCluster(
        cluster_id=cluster_id,
        match_type=match_type,
        normalized_name=name_key,
        candidates=tuple(grouped),
        explanation=explanation,
    )


def _cluster_contacts_key(grouped: Sequence[XeroContact]) -> str:
    ids = sorted(contact.contact_id for contact in grouped)
    return "|".join(ids)


def _extract_contact_items(record: Mapping[str, Any]) -> Iterable[Mapping[str, Any]]:
    for key in ("contacts", "Contacts", "suppliers", "Suppliers"):
        value = record.get(key)
        if isinstance(value, list):
            return value
    return [record]


def _extract_contact_name(record: Mapping[str, Any]) -> str | None:
    for key in ("Name", "name", "display_name", "DisplayName", "supplier_name", "SupplierName"):
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _extract_contact_id(record: Mapping[str, Any], record_index: int, item_index: int) -> str:
    for key in ("ContactID", "contact_id", "id", "supplier_id", "SupplierID"):
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if value is not None:
            return str(value)
    return f"contact:{record_index}:{item_index}"


def _build_choice_buttons(
    cluster: DuplicateCluster,
    clarification_id: str,
    scope: str,
) -> list[list[TelegramInlineButton]]:
    rows: list[list[TelegramInlineButton]] = []
    current: list[TelegramInlineButton] = []
    for candidate in cluster.candidates:
        button = TelegramInlineButton(
            text=f"Keep {candidate.name}",
            callback_data=build_clarification_callback(
                scope,
                clarification_id,
                CALLBACK_ACTION_CHOOSE,
                candidate.contact_id,
            ),
        )
        current.append(button)
        if len(current) == 2:
            rows.append(current)
            current = []
    if current:
        rows.append(current)
    return rows


def _build_llm_prompt(cluster: DuplicateCluster) -> str:
    names = ", ".join(candidate.name for candidate in cluster.candidates)
    return (
        "Explain in one sentence why these Xero contacts might be duplicates. "
        "Do not decide which to keep. "
        f"Candidates: {names}."
    )


def _safe_config(
    provider: CallableConfigProvider,
    tenant_id: str,
    site_id: str | None,
) -> Mapping[str, Any]:
    try:
        return provider(tenant_id, site_id or "")
    except TypeError:
        return provider(tenant_id, site_id)


def _coerce_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _coerce_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y"}
    if isinstance(value, int):
        return value != 0
    return default


def _resolve_primary_site(site_ids: Sequence[str]) -> str | None:
    if not site_ids:
        return None
    return site_ids[0]


def _cluster_from_evidence(evidence: Mapping[str, Any]) -> DuplicateCluster:
    candidates_payload = evidence.get("candidates", [])
    candidates: list[XeroContact] = []
    if isinstance(candidates_payload, list):
        for item in candidates_payload:
            if not isinstance(item, Mapping):
                continue
            contact_id = str(item.get("contact_id", ""))
            name = str(item.get("name", ""))
            normalized = str(item.get("normalized_name", ""))
            if not name:
                continue
            candidates.append(
                XeroContact(
                    contact_id=contact_id or name,
                    name=name,
                    normalized_name=normalized,
                    core_key=normalize_supplier_key(name),
                    raw=item,
                )
            )
    return DuplicateCluster(
        cluster_id=str(evidence.get("cluster_id", "unknown")),
        match_type=str(evidence.get("match_type", "unknown")),
        normalized_name=str(evidence.get("cluster_key", "unknown")),
        candidates=tuple(candidates),
        explanation=evidence.get("explanation"),
    )


def _choice_in_evidence(clarification: ClarificationRequest, choice_id: str) -> bool:
    candidates = clarification.evidence.get("candidates")
    if not isinstance(candidates, list):
        return False
    for candidate in candidates:
        if not isinstance(candidate, Mapping):
            continue
        if str(candidate.get("contact_id")) == choice_id:
            return True
    return False


__all__ = [
    "CLARIFICATION_STATUS_ESCALATED",
    "CLARIFICATION_STATUS_OPEN",
    "CLARIFICATION_STATUS_RESOLVED",
    "DECISION_TYPE_XERO_CONTACT_DEDUPE",
    "CALLBACK_PREFIX",
    "CALLBACK_SCOPE_PROVIDER",
    "CALLBACK_SCOPE_CLIENT",
    "CALLBACK_ACTION_NEEDS_CLIENT",
    "CALLBACK_ACTION_CHOOSE",
    "ClarificationRequest",
    "ClarificationStore",
    "DuplicateCluster",
    "InMemoryClarificationStore",
    "InMemoryMappingDecisionStore",
    "MappingDecision",
    "MappingDecisionStore",
    "MappingRunResult",
    "XeroContact",
    "XeroMappingService",
    "build_clarification_callback",
    "build_duplicate_clusters",
    "extract_xero_contacts",
    "normalize_supplier_key",
    "normalize_supplier_name",
    "parse_clarification_callback",
]
