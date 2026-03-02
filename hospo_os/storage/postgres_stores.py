from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

from psycopg.types.json import Jsonb

from hospo_os.action_hub.alerts import Alert, AlertStore
from hospo_os.action_hub.candidates import Candidate, CandidateStore
from hospo_os.action_hub.messaging_bindings import ChatBinding, ChatBindingStore
from hospo_os.action_hub.source_messages import SourceMessage, SourceMessageStore
from hospo_os.action_hub.task_drafts import TaskDraft, TaskDraftStore
from hospo_os.action_hub.tasks import Task, TaskMeta, TaskMetaStore, TaskStore
from hospo_os.action_hub.telegram_confirmation import DraftEditSession, DraftEditSessionStore
from hospo_os.action_hub.telegram_tasks import (
    TaskUndoSession,
    TaskUndoSessionStore,
    TaskUpdateSession,
    TaskUpdateSessionStore,
)
from hospo_os.agent_runs import AgentRunEntry, AgentRunStore
from hospo_os.audit_log import AuditLogEntry, AuditLogStore
from hospo_os.auth.identity import (
    IdentityStore,
    InviteError,
    InviteToken,
    UnboundUserError,
    UserBinding,
)
from hospo_os.auth.rbac import normalize_role
from hospo_os.cadence_engine.booking_pace import BookingSnapshotRecord, BookingSnapshotStore
from hospo_os.cadence_engine.forecasting import (
    ForecastActual,
    ForecastActualsStore,
    ForecastApprovalSession,
    ForecastApprovalSessionStore,
    ForecastVersion,
    ForecastVersionStore,
)
from hospo_os.cadence_engine.metrics import CadenceMetricsRecord, CadenceMetricsStore
from hospo_os.cadence_engine.shift_report_flow import (
    SECTION_STATUS_CLAIMED,
    SECTION_STATUS_IN_PROGRESS,
    ShiftReportInstance,
    ShiftReportSection,
    ShiftReportSectionStore,
    ShiftReportSession,
    ShiftReportSessionStore,
    ShiftReportStore,
)
from hospo_os.cadence_engine.shift_report_prompter import (
    CadencePromptLogStore,
    CadencePromptRecord,
)
from hospo_os.cadence_engine.weekly_review_flow import (
    WeeklyReviewSession,
    WeeklyReviewSessionStore,
    WeeklyReviewVersion,
    WeeklyReviewVersionStore,
)
from hospo_os.event_log import EventLogEntry, EventLogStore
from hospo_os.idempotency.store import IdempotencyError, IdempotencyStore
from hospo_os.onboarding.backfill import (
    CANONICAL_TABLE_SPECS,
    BackfillWatermark,
    BackfillWatermarkStore,
    CanonicalStore,
)
from hospo_os.onboarding.connectors import ConnectorStatus, ConnectorStatusStore
from hospo_os.onboarding.state_machine import (
    ConfigDraft,
    ConfigPinStore,
    OnboardingConfigDraftStore,
    OnboardingGateRun,
    OnboardingGateRunStore,
    OnboardingRun,
    OnboardingRunStore,
    PinnedConfigVersion,
    SiteRecord,
    SiteStore,
    TenantRecord,
    TenantStore,
)
from hospo_os.onboarding.telegram_onboarding import GroupInviteStatus, GroupInviteStore
from hospo_os.onboarding.xero_mapping import (
    CLARIFICATION_STATUS_ESCALATED,
    CLARIFICATION_STATUS_OPEN,
    ClarificationRequest,
    ClarificationStore,
    MappingDecision,
    MappingDecisionStore,
)
from hospo_os.org_memory.chunking import OrgMemoryChunkRecord, OrgMemoryChunkStore
from hospo_os.org_memory.documents import OrgMemoryDocumentRecord, OrgMemoryDocumentStore
from hospo_os.org_memory.embeddings import OrgMemoryEmbeddingRecord, OrgMemoryEmbeddingStore
from hospo_os.org_memory.retrieval import OrgMemoryRetrievalLogEntry, OrgMemoryRetrievalLogStore
from hospo_os.storage.postgres import PostgresAppendStore, PostgresClient, PostgresJsonStore
from hospo_os.storage.serialization import dataclass_from_json


class PostgresChatBindingStore(ChatBindingStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="chat_bindings",
            record_type=ChatBinding,
            key_fields=("tenant_id", "provider", "chat_id"),
        )

    def bind(
        self,
        *,
        tenant_id: str,
        provider: str,
        chat_id: str,
        site_id: str,
        chat_purpose: str,
        created_by: str,
    ) -> ChatBinding:
        binding = ChatBinding(
            tenant_id=tenant_id,
            provider=provider,
            chat_id=chat_id,
            site_id=site_id,
            chat_purpose=chat_purpose,
            created_at=datetime.now(timezone.utc),
            created_by=created_by,
        )
        return self._store.upsert(binding)

    def lookup(self, tenant_id: str, provider: str, chat_id: str) -> ChatBinding | None:
        return self._store.get({"tenant_id": tenant_id, "provider": provider, "chat_id": chat_id})

    def list_all(self) -> list[ChatBinding]:
        return self._store.list_all()


class PostgresSourceMessageStore(SourceMessageStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="source_messages",
            record_type=SourceMessage,
            key_fields=("tenant_id", "provider", "provider_message_id"),
        )

    def record(self, message: SourceMessage) -> bool:
        _record, created = self._store.insert_if_absent(message)
        return created

    def list_all(self) -> list[SourceMessage]:
        return self._store.list_all()


class PostgresIdempotencyStore(IdempotencyStore):
    def __init__(self, client: PostgresClient) -> None:
        self._client = client
        self._table = "idempotency_keys"
        self._client.execute(
            f'CREATE TABLE IF NOT EXISTS "{self._table}" ('
            "key text PRIMARY KEY, "
            "created_at timestamptz NOT NULL DEFAULT now())"
        )

    def check_and_record(self, key: str) -> bool:
        sql = f'INSERT INTO "{self._table}" (key) VALUES (%s) ' "ON CONFLICT (key) DO NOTHING"
        with self._client.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (key,))
                created = cur.rowcount == 1
            conn.commit()
        return created

    def require_new(self, key: str) -> None:
        if not self.check_and_record(key):
            raise IdempotencyError(f"Duplicate idempotency key: {key}")


class PostgresAuditLogStore(AuditLogStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresAppendStore(client=client, table="audit_log")

    def log(self, entry: AuditLogEntry) -> None:
        self._store.append(tenant_id=entry.tenant_id, created_at=entry.created_at, data=entry)

    def list_all(self) -> list[AuditLogEntry]:
        return [dataclass_from_json(row["data"], AuditLogEntry) for row in self._store.list_all()]


class PostgresEventLogStore(EventLogStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresAppendStore(client=client, table="event_log")

    def record(self, entry: EventLogEntry) -> bool:
        self._store.append(tenant_id=entry.tenant_id, created_at=entry.received_at, data=entry)
        return True

    def log(self, entry: EventLogEntry) -> None:
        self._store.append(tenant_id=entry.tenant_id, created_at=entry.received_at, data=entry)

    def list_all(self) -> list[EventLogEntry]:
        return [dataclass_from_json(row["data"], EventLogEntry) for row in self._store.list_all()]


class PostgresAgentRunStore(AgentRunStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="agent_runs",
            record_type=AgentRunEntry,
            key_fields=("tenant_id", "run_id"),
        )

    def record(self, entry: AgentRunEntry) -> None:
        self._store.upsert(entry)

    def list_all(self) -> list[AgentRunEntry]:
        return self._store.list_all()


class PostgresTaskDraftStore(TaskDraftStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="task_drafts",
            record_type=TaskDraft,
            key_fields=("tenant_id", "draft_id"),
            column_fields=("source_type", "source_record_id"),
            index_groups=(("tenant_id", "source_type", "source_record_id"),),
        )

    def create(self, draft: TaskDraft) -> TaskDraft:
        return self._store.upsert(draft)

    def get(self, tenant_id: str, draft_id: str) -> TaskDraft | None:
        return self._store.get({"tenant_id": tenant_id, "draft_id": draft_id})

    def find_by_source(
        self, tenant_id: str, source_type: str, source_record_id: str
    ) -> TaskDraft | None:
        return self._store.find_one(
            {
                "tenant_id": tenant_id,
                "source_type": source_type,
                "source_record_id": source_record_id,
            }
        )

    def update(self, draft: TaskDraft) -> TaskDraft:
        return self._store.upsert(draft)

    def list_all(self) -> list[TaskDraft]:
        return self._store.list_all()


class PostgresCandidateStore(CandidateStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="candidates",
            record_type=Candidate,
            key_fields=("tenant_id", "candidate_id"),
            column_fields=("source_type", "source_record_id"),
            index_groups=(("tenant_id", "source_type", "source_record_id"),),
        )

    def create(self, candidate: Candidate) -> Candidate:
        return self._store.upsert(candidate)

    def get(self, tenant_id: str, candidate_id: str) -> Candidate | None:
        return self._store.get({"tenant_id": tenant_id, "candidate_id": candidate_id})

    def update(self, candidate: Candidate) -> Candidate:
        return self._store.upsert(candidate)

    def find_by_source(
        self,
        tenant_id: str,
        source_type: str,
        source_record_id: str,
    ) -> Candidate | None:
        return self._store.find_one(
            {
                "tenant_id": tenant_id,
                "source_type": source_type,
                "source_record_id": source_record_id,
            }
        )

    def list_all(self) -> list[Candidate]:
        return self._store.list_all()


class PostgresTaskStore(TaskStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="tasks",
            record_type=Task,
            key_fields=("tenant_id", "task_id"),
            column_fields=("source_draft_id",),
            index_groups=(("tenant_id", "source_draft_id"),),
        )

    def create(self, task: Task) -> Task:
        return self._store.upsert(task)

    def get(self, tenant_id: str, task_id: str) -> Task | None:
        return self._store.get({"tenant_id": tenant_id, "task_id": task_id})

    def update(self, task: Task) -> Task:
        return self._store.upsert(task)

    def find_by_draft(self, tenant_id: str, draft_id: str) -> Task | None:
        return self._store.find_one({"tenant_id": tenant_id, "source_draft_id": draft_id})

    def list_all(self) -> list[Task]:
        return self._store.list_all()


class PostgresTaskMetaStore(TaskMetaStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="task_meta",
            record_type=TaskMeta,
            key_fields=("tenant_id", "task_id"),
        )

    def upsert(self, meta: TaskMeta) -> TaskMeta:
        return self._store.upsert(meta)

    def get(self, tenant_id: str, task_id: str) -> TaskMeta | None:
        return self._store.get({"tenant_id": tenant_id, "task_id": task_id})

    def list_all(self) -> list[TaskMeta]:
        return self._store.list_all()


class PostgresAlertStore(AlertStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="alerts",
            record_type=Alert,
            key_fields=("tenant_id", "alert_id"),
        )

    def create(self, alert: Alert) -> Alert:
        return self._store.upsert(alert)

    def get(self, tenant_id: str, alert_id: str) -> Alert | None:
        return self._store.get({"tenant_id": tenant_id, "alert_id": alert_id})

    def update(self, alert: Alert) -> Alert:
        return self._store.upsert(alert)

    def list_all(self) -> list[Alert]:
        return self._store.list_all()


class PostgresDraftEditSessionStore(DraftEditSessionStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="draft_edit_sessions",
            record_type=DraftEditSession,
            key_fields=("tenant_id", "actor_id"),
        )

    def start(self, session: DraftEditSession) -> DraftEditSession:
        return self._store.upsert(session)

    def consume(self, tenant_id: str, actor_id: str) -> DraftEditSession | None:
        session = self._store.get({"tenant_id": tenant_id, "actor_id": actor_id})
        if session:
            self._store.delete({"tenant_id": tenant_id, "actor_id": actor_id})
        return session

    def peek(self, tenant_id: str, actor_id: str) -> DraftEditSession | None:
        return self._store.get({"tenant_id": tenant_id, "actor_id": actor_id})


class PostgresTaskUpdateSessionStore(TaskUpdateSessionStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="task_update_sessions",
            record_type=TaskUpdateSession,
            key_fields=("tenant_id", "actor_id"),
        )

    def start(self, session: TaskUpdateSession) -> TaskUpdateSession:
        return self._store.upsert(session)

    def consume(self, tenant_id: str, actor_id: str) -> TaskUpdateSession | None:
        session = self._store.get({"tenant_id": tenant_id, "actor_id": actor_id})
        if session:
            self._store.delete({"tenant_id": tenant_id, "actor_id": actor_id})
        return session

    def peek(self, tenant_id: str, actor_id: str) -> TaskUpdateSession | None:
        return self._store.get({"tenant_id": tenant_id, "actor_id": actor_id})


class PostgresTaskUndoSessionStore(TaskUndoSessionStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="task_undo_sessions",
            record_type=TaskUndoSession,
            key_fields=("tenant_id", "actor_id", "task_id"),
        )

    def start(self, session: TaskUndoSession) -> TaskUndoSession:
        return self._store.upsert(session)

    def consume(self, tenant_id: str, actor_id: str, task_id: str) -> TaskUndoSession | None:
        session = self._store.get(
            {"tenant_id": tenant_id, "actor_id": actor_id, "task_id": task_id}
        )
        if session:
            self._store.delete({"tenant_id": tenant_id, "actor_id": actor_id, "task_id": task_id})
        return session

    def peek(self, tenant_id: str, actor_id: str, task_id: str) -> TaskUndoSession | None:
        return self._store.get({"tenant_id": tenant_id, "actor_id": actor_id, "task_id": task_id})


class PostgresIdentityStore(IdentityStore):
    def __init__(self, client: PostgresClient) -> None:
        self._client = client
        self._invite_store = PostgresJsonStore(
            client=client,
            table="identity_invites",
            record_type=InviteToken,
            key_fields=("token",),
            column_fields=("tenant_id", "claimed_by"),
            index_groups=(("tenant_id",),),
        )
        self._binding_store = PostgresJsonStore(
            client=client,
            table="identity_bindings",
            record_type=UserBinding,
            key_fields=("tenant_id", "telegram_user_id"),
        )

    def issue_invite(
        self,
        token: str,
        tenant_id: str,
        roles: Any,
        site_ids: Any,
        created_by: str,
        *,
        hospo_user_id: str | None = None,
        created_at: datetime | None = None,
        expires_at: datetime | None = None,
        ttl_minutes: int | None = None,
        single_use: bool = True,
    ) -> InviteToken:
        existing = self._invite_store.get({"token": token})
        issued_at = created_at or datetime.now(timezone.utc)
        resolved_expires = expires_at
        if resolved_expires is None and ttl_minutes is not None:
            resolved_expires = issued_at + timedelta(minutes=ttl_minutes)
        if existing:
            expected_roles = tuple(roles)
            expected_sites = tuple(site_ids)
            if existing.tenant_id != tenant_id:
                raise InviteError("Invite token already exists")
            if existing.roles != expected_roles or existing.site_ids != expected_sites:
                raise InviteError("Invite token already exists")
            if existing.created_by != created_by or existing.single_use != single_use:
                raise InviteError("Invite token already exists")
            if hospo_user_id is not None and existing.hospo_user_id != hospo_user_id:
                raise InviteError("Invite token already exists")
            if created_at is not None and existing.created_at != created_at:
                raise InviteError("Invite token already exists")
            if expires_at is not None and existing.expires_at != expires_at:
                raise InviteError("Invite token already exists")
            if ttl_minutes is not None:
                expected_created_at = created_at or existing.created_at
                expected_expires = expected_created_at + timedelta(minutes=ttl_minutes)
                if existing.expires_at != expected_expires:
                    raise InviteError("Invite token already exists")
            return existing
        invite = InviteToken(
            token=token,
            tenant_id=tenant_id,
            roles=tuple(roles),
            site_ids=tuple(site_ids),
            created_by=created_by,
            created_at=issued_at,
            expires_at=resolved_expires,
            single_use=single_use,
            hospo_user_id=hospo_user_id,
        )
        self._invite_store.upsert(invite)
        return invite

    def revoke_invite(
        self,
        token: str,
        *,
        revoked_by_user_id: str | None = None,
        revoked_at: datetime | None = None,
    ) -> InviteToken:
        invite = self._invite_store.get({"token": token})
        if not invite:
            raise InviteError("Invite token not found")
        if invite.revoked:
            return invite
        resolved_revoked_at = revoked_at or datetime.now(timezone.utc)
        updated = replace(
            invite,
            revoked=True,
            revoked_at=resolved_revoked_at,
            revoked_by_user_id=revoked_by_user_id,
        )
        self._invite_store.upsert(updated)
        return updated

    def get_invite(self, token: str) -> InviteToken | None:
        return self._invite_store.get({"token": token})

    def lookup_binding(self, tenant_id: str, telegram_user_id: str) -> UserBinding | None:
        return self._binding_store.get(
            {"tenant_id": tenant_id, "telegram_user_id": telegram_user_id}
        )

    def claim_invite(
        self,
        token: str,
        telegram_user_id: str,
        hospo_user_id: str | None = None,
        *,
        now: datetime | None = None,
        ttl_minutes: int | None = None,
    ) -> UserBinding:
        with self._client.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    'SELECT data FROM "identity_invites" WHERE token = %s FOR UPDATE',
                    (token,),
                )
                row = cur.fetchone()
                if not row:
                    raise InviteError("Invite token not found")
                invite = dataclass_from_json(row[0], InviteToken)
            resolved_now = now or datetime.now(timezone.utc)
            resolved_expires = invite.expires_at
            if resolved_expires is None and ttl_minutes is not None:
                resolved_expires = invite.created_at + timedelta(minutes=ttl_minutes)
            if resolved_expires and resolved_now >= resolved_expires:
                raise InviteError("Invite token expired")
            if invite.revoked:
                raise InviteError("Invite token revoked")
            if invite.claimed_by:
                if invite.claimed_by == telegram_user_id:
                    existing = self._binding_store.get(
                        {"tenant_id": invite.tenant_id, "telegram_user_id": telegram_user_id}
                    )
                    if existing:
                        return existing
                elif invite.single_use:
                    raise InviteError("Invite token already claimed")
            updated = replace(invite, claimed_by=telegram_user_id, claimed_at=resolved_now)
            self._invite_store.upsert_with_connection(conn, updated)
            resolved_hospo_user_id = (
                hospo_user_id or invite.hospo_user_id or f"{invite.tenant_id}:{telegram_user_id}"
            )
            binding = UserBinding(
                tenant_id=invite.tenant_id,
                telegram_user_id=telegram_user_id,
                hospo_user_id=resolved_hospo_user_id,
                roles=invite.roles,
                site_ids=invite.site_ids,
                active=True,
            )
            self._binding_store.upsert_with_connection(conn, binding)
            return binding

    def deactivate_user(self, tenant_id: str, telegram_user_id: str) -> UserBinding:
        binding = self._binding_store.get(
            {"tenant_id": tenant_id, "telegram_user_id": telegram_user_id}
        )
        if not binding:
            raise UnboundUserError("User not bound")
        updated = UserBinding(
            tenant_id=binding.tenant_id,
            telegram_user_id=binding.telegram_user_id,
            hospo_user_id=binding.hospo_user_id,
            roles=binding.roles,
            site_ids=binding.site_ids,
            active=False,
        )
        self._binding_store.upsert(updated)
        return updated

    def require_binding(self, tenant_id: str, telegram_user_id: str) -> UserBinding:
        binding = self.lookup_binding(tenant_id, telegram_user_id)
        if not binding or not binding.active:
            raise UnboundUserError("User is not onboarded")
        return binding

    def find_first_by_role(
        self,
        *,
        tenant_id: str,
        role: str,
        site_id: str | None = None,
    ) -> UserBinding | None:
        normalized = normalize_role(role)
        for binding in self._binding_store.list_all():
            if binding.tenant_id != tenant_id or not binding.active:
                continue
            if site_id and binding.site_ids and site_id not in binding.site_ids:
                continue
            role_set = {normalize_role(role) for role in binding.roles}
            if normalized in role_set:
                return binding
        return None

    def find_all_by_role(
        self,
        *,
        tenant_id: str,
        role: str,
        site_id: str | None = None,
    ) -> list[UserBinding]:
        normalized = normalize_role(role)
        matches: list[UserBinding] = []
        for binding in self._binding_store.list_all():
            if binding.tenant_id != tenant_id or not binding.active:
                continue
            if site_id and binding.site_ids and site_id not in binding.site_ids:
                continue
            role_set = {normalize_role(role) for role in binding.roles}
            if normalized in role_set:
                matches.append(binding)
        return matches


class PostgresGroupInviteStore(GroupInviteStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="group_invites",
            record_type=GroupInviteStatus,
            key_fields=("tenant_id", "site_id", "telegram_user_id", "group_type"),
            column_fields=("telegram_user_id",),
            index_groups=(("tenant_id", "telegram_user_id"),),
        )

    def record(self, invite: GroupInviteStatus) -> GroupInviteStatus:
        existing = self._store.get(
            {
                "tenant_id": invite.tenant_id,
                "site_id": invite.site_id,
                "telegram_user_id": invite.telegram_user_id,
                "group_type": invite.group_type,
            }
        )
        if existing:
            return existing
        return self._store.upsert(invite)

    def confirm(
        self,
        *,
        tenant_id: str,
        site_id: str,
        telegram_user_id: str,
        group_type: str,
        confirmed_at: datetime,
    ) -> GroupInviteStatus | None:
        invite = self._store.get(
            {
                "tenant_id": tenant_id,
                "site_id": site_id,
                "telegram_user_id": telegram_user_id,
                "group_type": group_type,
            }
        )
        if not invite:
            return None
        if invite.confirmed_at:
            return invite
        updated = replace(invite, confirmed_at=confirmed_at)
        return self._store.upsert(updated)

    def list_for_user(self, tenant_id: str, telegram_user_id: str) -> list[GroupInviteStatus]:
        return self._store.list_by({"tenant_id": tenant_id, "telegram_user_id": telegram_user_id})


class PostgresClarificationStore(ClarificationStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="clarifications",
            record_type=ClarificationRequest,
            key_fields=("tenant_id", "clarification_id"),
            column_fields=("status",),
            index_groups=(("tenant_id", "status"),),
        )

    def record(self, request: ClarificationRequest) -> tuple[ClarificationRequest, bool]:
        return self._store.insert_if_absent(request)

    def get(self, tenant_id: str, clarification_id: str) -> ClarificationRequest | None:
        return self._store.get({"tenant_id": tenant_id, "clarification_id": clarification_id})

    def update(self, request: ClarificationRequest) -> ClarificationRequest:
        return self._store.upsert(request)

    def list_open(self, tenant_id: str) -> list[ClarificationRequest]:
        open_states = {CLARIFICATION_STATUS_OPEN, CLARIFICATION_STATUS_ESCALATED}
        records = self._store.list_by({"tenant_id": tenant_id})
        return [record for record in records if record.status in open_states]

    def list_all(self) -> list[ClarificationRequest]:
        return self._store.list_all()


class PostgresMappingDecisionStore(MappingDecisionStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="mapping_decisions",
            record_type=MappingDecision,
            key_fields=("decision_id",),
            column_fields=("tenant_id", "decision_type", "entity_key", "superseded_at"),
            index_groups=(("tenant_id", "decision_type", "entity_key"),),
        )

    def record(self, decision: MappingDecision) -> MappingDecision:
        key = (decision.tenant_id, decision.decision_type, decision.entity_key)
        existing = self.get_active(*key)
        if existing:
            if (
                existing.choice_id == decision.choice_id
                and existing.decided_by_user_id == decision.decided_by_user_id
                and existing.superseded_at is None
            ):
                return existing
            superseded = replace(existing, superseded_at=decision.decided_at)
            self._store.upsert(superseded)
            decision = replace(decision, supersedes_decision_id=existing.decision_id)
        return self._store.upsert(decision)

    def get_active(
        self, tenant_id: str, decision_type: str, entity_key: str
    ) -> MappingDecision | None:
        decisions = self._store.list_by(
            {"tenant_id": tenant_id, "decision_type": decision_type, "entity_key": entity_key}
        )
        active = [decision for decision in decisions if decision.superseded_at is None]
        if not active:
            return None
        active.sort(key=lambda entry: entry.decided_at, reverse=True)
        return active[0]

    def list_all(self) -> list[MappingDecision]:
        return self._store.list_all()


class PostgresConnectorStatusStore(ConnectorStatusStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="connector_status",
            record_type=ConnectorStatus,
            key_fields=("tenant_id", "connector_name", "external_account_id"),
            column_fields=("tenant_id",),
            index_groups=(("tenant_id",),),
        )

    def upsert(self, status: ConnectorStatus) -> ConnectorStatus:
        existing = self._store.get(
            {
                "tenant_id": status.tenant_id,
                "connector_name": status.connector_name,
                "external_account_id": status.external_account_id,
            }
        )
        resolved = status
        if existing and status.last_success_at is None:
            resolved = replace(status, last_success_at=existing.last_success_at)
        if existing and status.metadata is None and existing.metadata is not None:
            resolved = replace(resolved, metadata=existing.metadata)
        if existing and status.metadata is not None and existing.metadata is not None:
            merged = {**existing.metadata, **status.metadata}
            resolved = replace(resolved, metadata=merged)
        return self._store.upsert(resolved)

    def get(
        self, *, tenant_id: str, connector_name: str, external_account_id: str
    ) -> ConnectorStatus | None:
        return self._store.get(
            {
                "tenant_id": tenant_id,
                "connector_name": connector_name,
                "external_account_id": external_account_id,
            }
        )

    def list_all(self) -> list[ConnectorStatus]:
        return self._store.list_all()

    def list_for_tenant(self, tenant_id: str) -> list[ConnectorStatus]:
        return self._store.list_by({"tenant_id": tenant_id})


class PostgresOnboardingRunStore(OnboardingRunStore):
    def __init__(self, client: PostgresClient) -> None:
        self._client = client
        self._store = PostgresJsonStore(
            client=client,
            table="onboarding_runs",
            record_type=OnboardingRun,
            key_fields=("tenant_id", "onboarding_run_id"),
        )
        self._idempotency_table = "onboarding_run_idempotency"
        self._client.execute(
            f'CREATE TABLE IF NOT EXISTS "{self._idempotency_table}" ('
            "tenant_id text NOT NULL, "
            "idempotency_key text NOT NULL, "
            "onboarding_run_id text NOT NULL, "
            "PRIMARY KEY (tenant_id, idempotency_key))"
        )

    def create(self, run: OnboardingRun, idempotency_key: str | None) -> None:
        self._store.upsert(run)
        if idempotency_key:
            sql = (
                f'INSERT INTO "{self._idempotency_table}" '
                "(tenant_id, idempotency_key, onboarding_run_id) VALUES (%s, %s, %s) "
                "ON CONFLICT (tenant_id, idempotency_key) DO UPDATE "
                "SET onboarding_run_id = EXCLUDED.onboarding_run_id"
            )
            self._client.execute(sql, (run.tenant_id, idempotency_key, run.onboarding_run_id))

    def update(self, run: OnboardingRun) -> None:
        self._store.upsert(run)

    def get(self, tenant_id: str, onboarding_run_id: str) -> OnboardingRun | None:
        return self._store.get({"tenant_id": tenant_id, "onboarding_run_id": onboarding_run_id})

    def find_by_idempotency_key(self, tenant_id: str, idempotency_key: str) -> OnboardingRun | None:
        sql = (
            f'SELECT onboarding_run_id FROM "{self._idempotency_table}" '
            "WHERE tenant_id = %s AND idempotency_key = %s"
        )
        row = self._client.fetch_one(sql, (tenant_id, idempotency_key))
        if not row:
            return None
        return self.get(tenant_id, row["onboarding_run_id"])

    def list_all(self) -> list[OnboardingRun]:
        return self._store.list_all()


class PostgresOnboardingGateRunStore(OnboardingGateRunStore):
    def __init__(self, client: PostgresClient) -> None:
        self._client = client
        self._store = PostgresJsonStore(
            client=client,
            table="onboarding_gate_runs",
            record_type=OnboardingGateRun,
            key_fields=("tenant_id", "gate_run_id"),
        )
        self._idempotency_table = "onboarding_gate_idempotency"
        self._client.execute(
            f'CREATE TABLE IF NOT EXISTS "{self._idempotency_table}" ('
            "tenant_id text NOT NULL, "
            "idempotency_key text NOT NULL, "
            "gate_run_id text NOT NULL, "
            "PRIMARY KEY (tenant_id, idempotency_key))"
        )

    def create(self, gate_run: OnboardingGateRun, idempotency_key: str | None) -> None:
        self._store.upsert(gate_run)
        if idempotency_key:
            sql = (
                f'INSERT INTO "{self._idempotency_table}" '
                "(tenant_id, idempotency_key, gate_run_id) VALUES (%s, %s, %s) "
                "ON CONFLICT (tenant_id, idempotency_key) DO UPDATE "
                "SET gate_run_id = EXCLUDED.gate_run_id"
            )
            self._client.execute(sql, (gate_run.tenant_id, idempotency_key, gate_run.gate_run_id))

    def get(self, tenant_id: str, gate_run_id: str) -> OnboardingGateRun | None:
        return self._store.get({"tenant_id": tenant_id, "gate_run_id": gate_run_id})

    def find_by_idempotency_key(
        self, tenant_id: str, idempotency_key: str
    ) -> OnboardingGateRun | None:
        sql = (
            f'SELECT gate_run_id FROM "{self._idempotency_table}" '
            "WHERE tenant_id = %s AND idempotency_key = %s"
        )
        row = self._client.fetch_one(sql, (tenant_id, idempotency_key))
        if not row:
            return None
        return self.get(tenant_id, row["gate_run_id"])

    def list_for_tenant(self, tenant_id: str) -> list[OnboardingGateRun]:
        return self._store.list_by({"tenant_id": tenant_id})


class PostgresTenantStore(TenantStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="tenants",
            record_type=TenantRecord,
            key_fields=("tenant_id",),
        )

    def create(self, tenant: TenantRecord) -> None:
        self._store.upsert(tenant)

    def get(self, tenant_id: str) -> TenantRecord | None:
        return self._store.get({"tenant_id": tenant_id})

    def update(self, tenant: TenantRecord) -> None:
        self._store.upsert(tenant)

    def list_all(self) -> list[TenantRecord]:
        return self._store.list_all()


class PostgresSiteStore(SiteStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="sites",
            record_type=SiteRecord,
            key_fields=("tenant_id", "site_id"),
            column_fields=("tenant_id",),
            index_groups=(("tenant_id",),),
        )

    def create(self, site: SiteRecord) -> None:
        self._store.upsert(site)

    def get(self, tenant_id: str, site_id: str) -> SiteRecord | None:
        return self._store.get({"tenant_id": tenant_id, "site_id": site_id})

    def update(self, site: SiteRecord) -> None:
        self._store.upsert(site)

    def list_for_tenant(self, tenant_id: str) -> list[SiteRecord]:
        return self._store.list_by({"tenant_id": tenant_id})


class PostgresOnboardingConfigDraftStore(OnboardingConfigDraftStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="onboarding_config_drafts",
            record_type=ConfigDraft,
            key_fields=("tenant_id", "site_scope"),
            column_fields=("site_id", "site_scope"),
            index_groups=(("tenant_id", "site_id"),),
        )

    def upsert(self, draft: ConfigDraft) -> None:
        scope = draft.site_id or "__tenant__"
        self._store.upsert(
            draft,
            column_overrides={"site_scope": scope, "site_id": draft.site_id},
        )

    def get_tenant(self, tenant_id: str) -> ConfigDraft | None:
        return self._store.get({"tenant_id": tenant_id, "site_scope": "__tenant__"})

    def get_site(self, tenant_id: str, site_id: str) -> ConfigDraft | None:
        return self._store.get({"tenant_id": tenant_id, "site_scope": site_id})


class PostgresConfigPinStore(ConfigPinStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="config_pins",
            record_type=PinnedConfigVersion,
            key_fields=("tenant_id", "version_id"),
            column_fields=("tenant_id",),
            index_groups=(("tenant_id",),),
        )

    def pin(self, version: PinnedConfigVersion) -> None:
        self._store.upsert(version)

    def list_for_tenant(self, tenant_id: str) -> list[PinnedConfigVersion]:
        return self._store.list_by({"tenant_id": tenant_id})


class PostgresCanonicalStore(CanonicalStore):
    def __init__(self, client: PostgresClient) -> None:
        self._client = client
        self._table = "canonical_records"
        self._client.execute(
            f'CREATE TABLE IF NOT EXISTS "{self._table}" ('
            "table_name text NOT NULL, "
            "record_key text NOT NULL, "
            "data jsonb NOT NULL, "
            "PRIMARY KEY (table_name, record_key))"
        )

    def merge(self, table_name: str, records: list[Mapping[str, Any]]) -> int:
        spec = CANONICAL_TABLE_SPECS.get(table_name)
        if spec is None:
            raise ValueError(f"Unknown canonical table '{table_name}'")
        sql = (
            f'INSERT INTO "{self._table}" (table_name, record_key, data) '
            "VALUES (%s, %s, %s) "
            "ON CONFLICT (table_name, record_key) DO UPDATE SET data = EXCLUDED.data"
        )
        with self._client.connection() as conn:
            with conn.cursor() as cur:
                for record in records:
                    record_key = "|".join(str(record.get(field, "")) for field in spec.primary_key)
                    cur.execute(sql, (table_name, record_key, Jsonb(record)))
            conn.commit()
        return len(records)

    def list_records(self, table_name: str) -> list[Mapping[str, Any]]:
        sql = f'SELECT data FROM "{self._table}" WHERE table_name = %s'
        rows = self._client.fetch_all(sql, (table_name,))
        return [row["data"] for row in rows]


class PostgresBackfillWatermarkStore(BackfillWatermarkStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="backfill_watermarks",
            record_type=BackfillWatermark,
            key_fields=("tenant_id", "site_scope", "connector_name", "window_start", "window_end"),
            column_fields=("site_id", "site_scope"),
        )

    def upsert(self, watermark: BackfillWatermark) -> None:
        scope = watermark.site_id or "__tenant__"
        self._store.upsert(
            watermark, column_overrides={"site_scope": scope, "site_id": watermark.site_id}
        )

    def get(
        self, *, tenant_id: str, site_id: str | None, connector_name: str, window: Any
    ) -> BackfillWatermark | None:
        scope = site_id or "__tenant__"
        return self._store.get(
            {
                "tenant_id": tenant_id,
                "site_scope": scope,
                "connector_name": connector_name,
                "window_start": window.start_date,
                "window_end": window.end_date,
            }
        )


class PostgresOrgMemoryChunkStore(OrgMemoryChunkStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="org_memory_chunks",
            record_type=OrgMemoryChunkRecord,
            key_fields=("tenant_id", "chunk_id"),
            column_fields=("doc_id", "doc_version"),
            index_groups=(("tenant_id", "doc_id", "doc_version"),),
        )

    def add(self, record: OrgMemoryChunkRecord) -> OrgMemoryChunkRecord:
        return self._store.upsert(record)

    def get(self, tenant_id: str, chunk_id: str) -> OrgMemoryChunkRecord | None:
        return self._store.get({"tenant_id": tenant_id, "chunk_id": chunk_id})

    def list_all(self) -> list[OrgMemoryChunkRecord]:
        return self._store.list_all()

    def list_for_doc(
        self, tenant_id: str, doc_id: str, doc_version: int
    ) -> list[OrgMemoryChunkRecord]:
        return self._store.list_by(
            {"tenant_id": tenant_id, "doc_id": doc_id, "doc_version": doc_version}
        )


class PostgresOrgMemoryEmbeddingStore(OrgMemoryEmbeddingStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="org_memory_embeddings",
            record_type=OrgMemoryEmbeddingRecord,
            key_fields=("tenant_id", "chunk_id", "embedding_model"),
            column_fields=("doc_id", "doc_version", "embedding_model"),
            index_groups=(("tenant_id", "doc_id", "doc_version", "embedding_model"),),
        )

    def add(self, record: OrgMemoryEmbeddingRecord) -> OrgMemoryEmbeddingRecord:
        return self._store.upsert(record)

    def has_embedding(self, tenant_id: str, chunk_id: str, model: str) -> bool:
        return (
            self._store.get(
                {"tenant_id": tenant_id, "chunk_id": chunk_id, "embedding_model": model}
            )
            is not None
        )

    def list_by_tenant(
        self, tenant_id: str, model: str | None = None
    ) -> list[OrgMemoryEmbeddingRecord]:
        if model:
            return self._store.list_by({"tenant_id": tenant_id, "embedding_model": model})
        return self._store.list_by({"tenant_id": tenant_id})

    def list_for_doc(
        self, tenant_id: str, doc_id: str, doc_version: int, model: str
    ) -> list[OrgMemoryEmbeddingRecord]:
        return self._store.list_by(
            {
                "tenant_id": tenant_id,
                "doc_id": doc_id,
                "doc_version": doc_version,
                "embedding_model": model,
            }
        )


class PostgresOrgMemoryRetrievalLogStore(OrgMemoryRetrievalLogStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresAppendStore(client=client, table="org_memory_retrieval_log")

    def record(self, entry: OrgMemoryRetrievalLogEntry) -> None:
        self._store.append(tenant_id=entry.tenant_id, created_at=entry.created_at, data=entry)

    def list_all(self) -> list[OrgMemoryRetrievalLogEntry]:
        return [
            dataclass_from_json(row["data"], OrgMemoryRetrievalLogEntry)
            for row in self._store.list_all()
        ]


class PostgresOrgMemoryDocumentStore(OrgMemoryDocumentStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="org_memory_docs",
            record_type=OrgMemoryDocumentRecord,
            key_fields=("tenant_id", "doc_id", "version"),
            column_fields=("doc_id", "sha256", "deleted_at"),
            index_groups=(("tenant_id", "doc_id"), ("tenant_id", "sha256")),
        )

    def add(self, record: OrgMemoryDocumentRecord) -> OrgMemoryDocumentRecord:
        existing = self._store.get(
            {"tenant_id": record.tenant_id, "doc_id": record.doc_id, "version": record.version}
        )
        if existing:
            raise ValueError("Document version already exists")
        return self._store.upsert(record)

    def update(self, record: OrgMemoryDocumentRecord) -> OrgMemoryDocumentRecord:
        existing = self._store.get(
            {"tenant_id": record.tenant_id, "doc_id": record.doc_id, "version": record.version}
        )
        if not existing:
            raise KeyError("Document version does not exist")
        return self._store.upsert(record)

    def list_for_tenant(self, tenant_id: str) -> list[OrgMemoryDocumentRecord]:
        return self._store.list_by({"tenant_id": tenant_id})

    def list_versions(self, tenant_id: str, doc_id: str) -> list[OrgMemoryDocumentRecord]:
        return self._store.list_by({"tenant_id": tenant_id, "doc_id": doc_id})

    def find_active_by_sha256(self, tenant_id: str, sha256: str) -> OrgMemoryDocumentRecord | None:
        candidates = self._store.list_by({"tenant_id": tenant_id, "sha256": sha256})
        for record in candidates:
            if record.deleted_at is None:
                return record
        return None


class PostgresForecastActualsStore(ForecastActualsStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="forecast_actuals",
            record_type=ForecastActual,
            key_fields=("tenant_id", "site_id", "service_date", "service_name"),
            column_fields=("tenant_id", "site_id"),
            index_groups=(("tenant_id", "site_id"),),
        )

    def upsert(self, actual: ForecastActual) -> ForecastActual:
        return self._store.upsert(actual)

    def list_for_site(self, tenant_id: str, site_id: str) -> list[ForecastActual]:
        return self._store.list_by({"tenant_id": tenant_id, "site_id": site_id})


class PostgresForecastVersionStore(ForecastVersionStore):
    def __init__(self, client: PostgresClient) -> None:
        self._client = client
        self._store = PostgresJsonStore(
            client=client,
            table="forecast_versions",
            record_type=ForecastVersion,
            key_fields=("tenant_id", "forecast_version_id"),
        )
        self._idempotency_table = "forecast_version_idempotency"
        self._client.execute(
            f'CREATE TABLE IF NOT EXISTS "{self._idempotency_table}" ('
            "tenant_id text NOT NULL, "
            "idempotency_key text NOT NULL, "
            "forecast_version_id text NOT NULL, "
            "PRIMARY KEY (tenant_id, idempotency_key))"
        )

    def create(self, version: ForecastVersion, idempotency_key: str | None) -> ForecastVersion:
        self._store.upsert(version)
        if idempotency_key:
            sql = (
                f'INSERT INTO "{self._idempotency_table}" '
                "(tenant_id, idempotency_key, forecast_version_id) VALUES (%s, %s, %s) "
                "ON CONFLICT (tenant_id, idempotency_key) DO UPDATE "
                "SET forecast_version_id = EXCLUDED.forecast_version_id"
            )
            self._client.execute(
                sql, (version.tenant_id, idempotency_key, version.forecast_version_id)
            )
        return version

    def get(self, tenant_id: str, forecast_version_id: str) -> ForecastVersion | None:
        return self._store.get({"tenant_id": tenant_id, "forecast_version_id": forecast_version_id})

    def update(self, version: ForecastVersion) -> ForecastVersion:
        return self._store.upsert(version)

    def list_all(self) -> list[ForecastVersion]:
        return self._store.list_all()

    def find_by_idempotency_key(
        self, tenant_id: str, idempotency_key: str
    ) -> ForecastVersion | None:
        sql = (
            f'SELECT forecast_version_id FROM "{self._idempotency_table}" '
            "WHERE tenant_id = %s AND idempotency_key = %s"
        )
        row = self._client.fetch_one(sql, (tenant_id, idempotency_key))
        if not row:
            return None
        return self.get(tenant_id, row["forecast_version_id"])


class PostgresForecastApprovalSessionStore(ForecastApprovalSessionStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="forecast_approval_sessions",
            record_type=ForecastApprovalSession,
            key_fields=("tenant_id", "actor_id"),
        )

    def start(self, session: ForecastApprovalSession) -> ForecastApprovalSession:
        return self._store.upsert(session)

    def peek(self, tenant_id: str, actor_id: str) -> ForecastApprovalSession | None:
        return self._store.get({"tenant_id": tenant_id, "actor_id": actor_id})

    def consume(self, tenant_id: str, actor_id: str) -> ForecastApprovalSession | None:
        session = self._store.get({"tenant_id": tenant_id, "actor_id": actor_id})
        if session:
            self._store.delete({"tenant_id": tenant_id, "actor_id": actor_id})
        return session


class PostgresBookingSnapshotStore(BookingSnapshotStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="booking_snapshots",
            record_type=BookingSnapshotRecord,
            key_fields=("tenant_id", "site_id", "snapshot_date", "service_date", "service_name"),
            column_fields=("tenant_id", "site_id"),
            index_groups=(("tenant_id", "site_id"),),
        )

    def upsert(self, record: BookingSnapshotRecord) -> BookingSnapshotRecord:
        return self._store.upsert(record)

    def list_all(self) -> list[BookingSnapshotRecord]:
        return self._store.list_all()

    def list_for_site(self, tenant_id: str, site_id: str) -> list[BookingSnapshotRecord]:
        return self._store.list_by({"tenant_id": tenant_id, "site_id": site_id})


class PostgresShiftReportStore(ShiftReportStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="shift_reports",
            record_type=ShiftReportInstance,
            key_fields=("tenant_id", "shift_report_id"),
        )

    def create(self, report: ShiftReportInstance) -> ShiftReportInstance:
        existing = self._store.get(
            {"tenant_id": report.tenant_id, "shift_report_id": report.shift_report_id}
        )
        if existing:
            return existing
        return self._store.upsert(report)

    def get(self, tenant_id: str, shift_report_id: str) -> ShiftReportInstance | None:
        return self._store.get({"tenant_id": tenant_id, "shift_report_id": shift_report_id})

    def update(self, report: ShiftReportInstance) -> ShiftReportInstance:
        return self._store.upsert(report)

    def list_all(self) -> list[ShiftReportInstance]:
        return self._store.list_all()


class PostgresShiftReportSectionStore(ShiftReportSectionStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="shift_report_sections",
            record_type=ShiftReportSection,
            key_fields=("tenant_id", "shift_report_id", "section_id"),
            column_fields=("tenant_id", "shift_report_id", "claimed_by_user_id", "status"),
            index_groups=(
                ("tenant_id", "shift_report_id"),
                ("tenant_id", "claimed_by_user_id"),
            ),
        )

    def create(self, section: ShiftReportSection) -> ShiftReportSection:
        existing = self._store.get(
            {
                "tenant_id": section.tenant_id,
                "shift_report_id": section.shift_report_id,
                "section_id": section.section_id,
            }
        )
        if existing:
            return existing
        return self._store.upsert(section)

    def get(
        self,
        tenant_id: str,
        shift_report_id: str,
        section_id: str,
    ) -> ShiftReportSection | None:
        return self._store.get(
            {
                "tenant_id": tenant_id,
                "shift_report_id": shift_report_id,
                "section_id": section_id,
            }
        )

    def update(self, section: ShiftReportSection) -> ShiftReportSection:
        return self._store.upsert(section)

    def list_all(self) -> list[ShiftReportSection]:
        return self._store.list_all()

    def list_by_shift_report(
        self,
        tenant_id: str,
        shift_report_id: str,
    ) -> list[ShiftReportSection]:
        return self._store.list_by({"tenant_id": tenant_id, "shift_report_id": shift_report_id})

    def find_active_by_user(self, tenant_id: str, user_id: str) -> ShiftReportSection | None:
        candidates = self._store.list_by({"tenant_id": tenant_id, "claimed_by_user_id": user_id})
        filtered = [
            section
            for section in candidates
            if section.status in {SECTION_STATUS_CLAIMED, SECTION_STATUS_IN_PROGRESS}
        ]
        if not filtered:
            return None
        filtered.sort(
            key=lambda section: (
                section.started_at
                or section.claimed_at
                or datetime.min.replace(tzinfo=timezone.utc)
            ),
            reverse=True,
        )
        return filtered[0]


class PostgresShiftReportSessionStore(ShiftReportSessionStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="shift_report_sessions",
            record_type=ShiftReportSession,
            key_fields=("tenant_id", "actor_id"),
        )

    def start(self, session: ShiftReportSession) -> ShiftReportSession:
        return self._store.upsert(session)

    def peek(self, tenant_id: str, actor_id: str) -> ShiftReportSession | None:
        return self._store.get({"tenant_id": tenant_id, "actor_id": actor_id})

    def consume(self, tenant_id: str, actor_id: str) -> ShiftReportSession | None:
        session = self._store.get({"tenant_id": tenant_id, "actor_id": actor_id})
        if session:
            self._store.delete({"tenant_id": tenant_id, "actor_id": actor_id})
        return session


class PostgresWeeklyReviewVersionStore(WeeklyReviewVersionStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="weekly_review_versions",
            record_type=WeeklyReviewVersion,
            key_fields=("tenant_id", "weekly_review_version_id"),
        )

    def create(self, version: WeeklyReviewVersion) -> WeeklyReviewVersion:
        existing = self._store.get(
            {
                "tenant_id": version.tenant_id,
                "weekly_review_version_id": version.weekly_review_version_id,
            }
        )
        if existing:
            return existing
        return self._store.upsert(version)

    def get(self, tenant_id: str, weekly_review_version_id: str) -> WeeklyReviewVersion | None:
        return self._store.get(
            {"tenant_id": tenant_id, "weekly_review_version_id": weekly_review_version_id}
        )

    def list_all(self) -> list[WeeklyReviewVersion]:
        return self._store.list_all()


class PostgresWeeklyReviewSessionStore(WeeklyReviewSessionStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="weekly_review_sessions",
            record_type=WeeklyReviewSession,
            key_fields=("tenant_id", "actor_id"),
        )

    def start(self, session: WeeklyReviewSession) -> WeeklyReviewSession:
        return self._store.upsert(session)

    def peek(self, tenant_id: str, actor_id: str) -> WeeklyReviewSession | None:
        return self._store.get({"tenant_id": tenant_id, "actor_id": actor_id})

    def update(self, session: WeeklyReviewSession) -> WeeklyReviewSession:
        return self._store.upsert(session)

    def consume(self, tenant_id: str, actor_id: str) -> WeeklyReviewSession | None:
        session = self._store.get({"tenant_id": tenant_id, "actor_id": actor_id})
        if session:
            self._store.delete({"tenant_id": tenant_id, "actor_id": actor_id})
        return session


class PostgresCadencePromptLogStore(CadencePromptLogStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="cadence_prompt_log",
            record_type=CadencePromptRecord,
            key_fields=("tenant_id", "prompt_id"),
            column_fields=("tenant_id", "prompt_type", "related_record_id"),
            index_groups=(("tenant_id", "prompt_type", "related_record_id"),),
        )

    def create(self, record: CadencePromptRecord) -> CadencePromptRecord:
        return self._store.upsert(record)

    def update(self, record: CadencePromptRecord) -> CadencePromptRecord:
        return self._store.upsert(record)

    def list_all(self) -> list[CadencePromptRecord]:
        return self._store.list_all()

    def find_by_related_record(
        self,
        tenant_id: str,
        related_record_id: str,
        prompt_type: str,
    ) -> CadencePromptRecord | None:
        return self._store.find_one(
            {
                "tenant_id": tenant_id,
                "prompt_type": prompt_type,
                "related_record_id": related_record_id,
            }
        )


class PostgresCadenceMetricsStore(CadenceMetricsStore):
    def __init__(self, client: PostgresClient) -> None:
        self._store = PostgresJsonStore(
            client=client,
            table="cadence_metrics",
            record_type=CadenceMetricsRecord,
            key_fields=("tenant_id", "site_id", "week_start_date"),
        )

    def upsert(self, record: CadenceMetricsRecord) -> CadenceMetricsRecord:
        return self._store.upsert(record)

    def list_all(self) -> list[CadenceMetricsRecord]:
        return self._store.list_all()
