from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Sequence
from uuid import uuid4

from hospo_os.audit_log import AuditLogEntry, AuditLogStore, InMemoryAuditLogStore
from hospo_os.event_log import EventLogEntry, EventLogStore, InMemoryEventLogStore
from hospo_os.onboarding.config import get_effective_onboarding_config, load_tenant_site_config


class ActivationBlockedError(RuntimeError):
    """Raised when activation preconditions (gate/approval) are not satisfied."""


RUN_STATUS_IN_PROGRESS = "in_progress"
RUN_STATUS_COMPLETED = "completed"
RUN_STATUS_FAILED = "failed"

STEP_STATUS_PENDING = "pending"
STEP_STATUS_IN_PROGRESS = "in_progress"
STEP_STATUS_COMPLETED = "completed"
STEP_STATUS_FAILED = "failed"

DEFAULT_STEP_NAMES: tuple[str, ...] = (
    "create_tenant",
    "create_site",
    "update_config_draft",
    "run_gate",
    "activate",
)


def build_onboarding_run_idempotency_key(tenant_id: str, onboarding_run_id: str) -> str:
    return f"{tenant_id}:{onboarding_run_id}"


def build_gate_run_idempotency_key(tenant_id: str, gate_run_id: str) -> str:
    return f"{tenant_id}:{gate_run_id}"


def build_connector_auth_idempotency_key(
    tenant_id: str, connector_name: str, external_account_id: str
) -> str:
    return f"{tenant_id}:{connector_name}:{external_account_id}"


def build_group_binding_idempotency_key(tenant_id: str, site_id: str, group_type: str) -> str:
    return f"{tenant_id}:{site_id}:{group_type}"


@dataclass(frozen=True)
class OnboardingStep:
    name: str
    status: str
    updated_at: datetime
    message: str | None = None
    payload: Mapping[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "updated_at": self.updated_at.isoformat(),
            "message": self.message,
            "payload": dict(self.payload) if self.payload else {},
        }


@dataclass(frozen=True)
class OnboardingRun:
    tenant_id: str
    onboarding_run_id: str
    status: str
    started_at: datetime
    updated_at: datetime
    created_by_user_id: str | None
    steps: Mapping[str, OnboardingStep]
    artifacts: Mapping[str, Any]
    completed_at: datetime | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "onboarding_run_id": self.onboarding_run_id,
            "status": self.status,
            "started_at": self.started_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "created_by_user_id": self.created_by_user_id,
            "steps": {name: step.as_dict() for name, step in self.steps.items()},
            "artifacts": dict(self.artifacts),
        }


@dataclass(frozen=True)
class OnboardingRunResult:
    run: OnboardingRun
    created: bool

    def as_dict(self) -> dict[str, Any]:
        return {"created": self.created, "run": self.run.as_dict()}


@dataclass(frozen=True)
class OnboardingGateRun:
    tenant_id: str
    gate_run_id: str
    onboarding_run_id: str | None
    started_at: datetime
    completed_at: datetime | None
    status: str
    report: Mapping[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "gate_run_id": self.gate_run_id,
            "onboarding_run_id": self.onboarding_run_id,
            "started_at": self.started_at.isoformat(),
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "status": self.status,
            "report": dict(self.report),
        }


@dataclass(frozen=True)
class OnboardingGateRunResult:
    gate_run: OnboardingGateRun
    created: bool

    def as_dict(self) -> dict[str, Any]:
        return {"created": self.created, "gate_run": self.gate_run.as_dict()}


@dataclass(frozen=True)
class TenantRecord:
    tenant_id: str
    status: str
    created_at: datetime
    updated_at: datetime
    display_name: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "status": self.status,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "display_name": self.display_name,
        }


@dataclass(frozen=True)
class SiteRecord:
    tenant_id: str
    site_id: str
    status: str
    created_at: datetime
    updated_at: datetime
    display_name: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "site_id": self.site_id,
            "status": self.status,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "display_name": self.display_name,
        }


@dataclass(frozen=True)
class ConfigDraft:
    tenant_id: str
    site_id: str | None
    config: Mapping[str, Any]
    schema_ref: str | None
    updated_at: datetime

    def as_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "site_id": self.site_id,
            "config": dict(self.config),
            "schema_ref": self.schema_ref,
            "updated_at": self.updated_at.isoformat(),
        }


@dataclass(frozen=True)
class ConfigDraftResult:
    draft: ConfigDraft

    def as_dict(self) -> dict[str, Any]:
        return {"draft": self.draft.as_dict()}


@dataclass(frozen=True)
class PinnedConfigVersion:
    tenant_id: str
    site_id: str | None
    config_type: str
    version_id: str
    config_version: str | None
    schema_ref: str | None
    config: Mapping[str, Any]
    pinned_at: datetime

    def as_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "site_id": self.site_id,
            "config_type": self.config_type,
            "version_id": self.version_id,
            "config_version": self.config_version,
            "schema_ref": self.schema_ref,
            "config": dict(self.config),
            "pinned_at": self.pinned_at.isoformat(),
        }


@dataclass(frozen=True)
class TenantResult:
    tenant: TenantRecord
    created: bool

    def as_dict(self) -> dict[str, Any]:
        return {"created": self.created, "tenant": self.tenant.as_dict()}


@dataclass(frozen=True)
class SiteResult:
    site: SiteRecord
    created: bool

    def as_dict(self) -> dict[str, Any]:
        return {"created": self.created, "site": self.site.as_dict()}


@dataclass(frozen=True)
class ActivationResult:
    tenant: TenantRecord
    sites: Sequence[SiteRecord]
    activated: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "activated": self.activated,
            "tenant": self.tenant.as_dict(),
            "sites": [site.as_dict() for site in self.sites],
        }


class OnboardingRunStore:
    def create(self, run: OnboardingRun, idempotency_key: str | None) -> None:
        raise NotImplementedError

    def update(self, run: OnboardingRun) -> None:
        raise NotImplementedError

    def get(self, tenant_id: str, onboarding_run_id: str) -> OnboardingRun | None:
        raise NotImplementedError

    def find_by_idempotency_key(self, tenant_id: str, idempotency_key: str) -> OnboardingRun | None:
        raise NotImplementedError

    def list_all(self) -> list[OnboardingRun]:
        raise NotImplementedError


class InMemoryOnboardingRunStore(OnboardingRunStore):
    def __init__(self) -> None:
        self._runs: dict[tuple[str, str], OnboardingRun] = {}
        self._idempotency: dict[tuple[str, str], str] = {}

    def create(self, run: OnboardingRun, idempotency_key: str | None) -> None:
        self._runs[(run.tenant_id, run.onboarding_run_id)] = run
        if idempotency_key:
            self._idempotency[(run.tenant_id, idempotency_key)] = run.onboarding_run_id

    def update(self, run: OnboardingRun) -> None:
        self._runs[(run.tenant_id, run.onboarding_run_id)] = run

    def get(self, tenant_id: str, onboarding_run_id: str) -> OnboardingRun | None:
        return self._runs.get((tenant_id, onboarding_run_id))

    def find_by_idempotency_key(self, tenant_id: str, idempotency_key: str) -> OnboardingRun | None:
        run_id = self._idempotency.get((tenant_id, idempotency_key))
        if not run_id:
            return None
        return self._runs.get((tenant_id, run_id))

    def list_all(self) -> list[OnboardingRun]:
        return list(self._runs.values())


class OnboardingGateRunStore:
    def create(self, gate_run: OnboardingGateRun, idempotency_key: str | None) -> None:
        raise NotImplementedError

    def get(self, tenant_id: str, gate_run_id: str) -> OnboardingGateRun | None:
        raise NotImplementedError

    def find_by_idempotency_key(
        self, tenant_id: str, idempotency_key: str
    ) -> OnboardingGateRun | None:
        raise NotImplementedError

    def list_for_tenant(self, tenant_id: str) -> list[OnboardingGateRun]:
        raise NotImplementedError


class InMemoryOnboardingGateRunStore(OnboardingGateRunStore):
    def __init__(self) -> None:
        self._gate_runs: dict[tuple[str, str], OnboardingGateRun] = {}
        self._idempotency: dict[tuple[str, str], str] = {}

    def create(self, gate_run: OnboardingGateRun, idempotency_key: str | None) -> None:
        self._gate_runs[(gate_run.tenant_id, gate_run.gate_run_id)] = gate_run
        if idempotency_key:
            self._idempotency[(gate_run.tenant_id, idempotency_key)] = gate_run.gate_run_id

    def get(self, tenant_id: str, gate_run_id: str) -> OnboardingGateRun | None:
        return self._gate_runs.get((tenant_id, gate_run_id))

    def find_by_idempotency_key(
        self, tenant_id: str, idempotency_key: str
    ) -> OnboardingGateRun | None:
        gate_id = self._idempotency.get((tenant_id, idempotency_key))
        if not gate_id:
            return None
        return self._gate_runs.get((tenant_id, gate_id))

    def list_for_tenant(self, tenant_id: str) -> list[OnboardingGateRun]:
        return [gate for (tid, _), gate in self._gate_runs.items() if tid == tenant_id]


class TenantStore:
    def create(self, tenant: TenantRecord) -> None:
        raise NotImplementedError

    def get(self, tenant_id: str) -> TenantRecord | None:
        raise NotImplementedError

    def update(self, tenant: TenantRecord) -> None:
        raise NotImplementedError

    def list_all(self) -> list[TenantRecord]:
        raise NotImplementedError


class InMemoryTenantStore(TenantStore):
    def __init__(self) -> None:
        self._tenants: dict[str, TenantRecord] = {}

    def create(self, tenant: TenantRecord) -> None:
        self._tenants[tenant.tenant_id] = tenant

    def get(self, tenant_id: str) -> TenantRecord | None:
        return self._tenants.get(tenant_id)

    def update(self, tenant: TenantRecord) -> None:
        self._tenants[tenant.tenant_id] = tenant

    def list_all(self) -> list[TenantRecord]:
        return list(self._tenants.values())


class SiteStore:
    def create(self, site: SiteRecord) -> None:
        raise NotImplementedError

    def get(self, tenant_id: str, site_id: str) -> SiteRecord | None:
        raise NotImplementedError

    def update(self, site: SiteRecord) -> None:
        raise NotImplementedError

    def list_for_tenant(self, tenant_id: str) -> list[SiteRecord]:
        raise NotImplementedError


class InMemorySiteStore(SiteStore):
    def __init__(self) -> None:
        self._sites: dict[tuple[str, str], SiteRecord] = {}

    def create(self, site: SiteRecord) -> None:
        self._sites[(site.tenant_id, site.site_id)] = site

    def get(self, tenant_id: str, site_id: str) -> SiteRecord | None:
        return self._sites.get((tenant_id, site_id))

    def update(self, site: SiteRecord) -> None:
        self._sites[(site.tenant_id, site.site_id)] = site

    def list_for_tenant(self, tenant_id: str) -> list[SiteRecord]:
        return [site for (tid, _), site in self._sites.items() if tid == tenant_id]


class OnboardingConfigDraftStore:
    def upsert(self, draft: ConfigDraft) -> None:
        raise NotImplementedError

    def get_tenant(self, tenant_id: str) -> ConfigDraft | None:
        raise NotImplementedError

    def get_site(self, tenant_id: str, site_id: str) -> ConfigDraft | None:
        raise NotImplementedError


class InMemoryOnboardingConfigDraftStore(OnboardingConfigDraftStore):
    def __init__(self) -> None:
        self._tenant_drafts: dict[str, ConfigDraft] = {}
        self._site_drafts: dict[tuple[str, str], ConfigDraft] = {}

    def upsert(self, draft: ConfigDraft) -> None:
        if draft.site_id is None:
            self._tenant_drafts[draft.tenant_id] = draft
        else:
            self._site_drafts[(draft.tenant_id, draft.site_id)] = draft

    def get_tenant(self, tenant_id: str) -> ConfigDraft | None:
        return self._tenant_drafts.get(tenant_id)

    def get_site(self, tenant_id: str, site_id: str) -> ConfigDraft | None:
        return self._site_drafts.get((tenant_id, site_id))


class ConfigPinStore:
    def pin(self, version: PinnedConfigVersion) -> None:
        raise NotImplementedError

    def list_for_tenant(self, tenant_id: str) -> list[PinnedConfigVersion]:
        raise NotImplementedError


class InMemoryConfigPinStore(ConfigPinStore):
    def __init__(self) -> None:
        self._pins: list[PinnedConfigVersion] = []

    def pin(self, version: PinnedConfigVersion) -> None:
        self._pins.append(version)

    def list_for_tenant(self, tenant_id: str) -> list[PinnedConfigVersion]:
        return [pin for pin in self._pins if pin.tenant_id == tenant_id]


class OnboardingService:
    def __init__(
        self,
        *,
        run_store: OnboardingRunStore,
        gate_store: OnboardingGateRunStore,
        tenant_store: TenantStore,
        site_store: SiteStore,
        config_store: OnboardingConfigDraftStore,
        config_pin_store: ConfigPinStore | None = None,
        audit_log: AuditLogStore,
        event_store: EventLogStore | None = None,
        gate_runner: Any | None = None,
        onboarding_config_provider: Callable[[str, str], Mapping[str, Any]] | None = None,
        config_loader: Callable[[str, str], Any] | None = None,
    ) -> None:
        self._run_store = run_store
        self._gate_store = gate_store
        self._tenant_store = tenant_store
        self._site_store = site_store
        self._config_store = config_store
        self._config_pin_store = config_pin_store or InMemoryConfigPinStore()
        self._audit_log = audit_log
        self._event_store = event_store
        self._gate_runner = gate_runner
        self._onboarding_config_provider = (
            onboarding_config_provider or get_effective_onboarding_config
        )
        self._config_loader = config_loader or load_tenant_site_config

    def create_run(
        self,
        *,
        tenant_id: str,
        created_by_user_id: str | None,
        onboarding_run_id: str | None = None,
        step_names: Sequence[str] | None = None,
        idempotency_key: str | None = None,
        now: datetime | None = None,
    ) -> OnboardingRunResult:
        resolved_now = now or datetime.now(timezone.utc)
        run_id = onboarding_run_id or str(uuid4())
        idempotency_key = idempotency_key or build_onboarding_run_idempotency_key(tenant_id, run_id)
        existing = self._run_store.find_by_idempotency_key(tenant_id, idempotency_key)
        if existing:
            return OnboardingRunResult(run=existing, created=False)
        if onboarding_run_id:
            existing_by_id = self._run_store.get(tenant_id, onboarding_run_id)
            if existing_by_id:
                return OnboardingRunResult(run=existing_by_id, created=False)
        steps = {
            name: OnboardingStep(
                name=name,
                status=STEP_STATUS_PENDING,
                updated_at=resolved_now,
            )
            for name in (step_names or DEFAULT_STEP_NAMES)
        }
        run = OnboardingRun(
            tenant_id=tenant_id,
            onboarding_run_id=run_id,
            status=RUN_STATUS_IN_PROGRESS,
            started_at=resolved_now,
            updated_at=resolved_now,
            completed_at=None,
            created_by_user_id=created_by_user_id,
            steps=steps,
            artifacts={},
        )
        self._run_store.create(run, idempotency_key)
        self._log_audit(
            tenant_id=tenant_id,
            site_id=None,
            actor_id=created_by_user_id,
            action="onboarding_run_created",
            status="success",
            message=None,
            payload={"onboarding_run_id": run_id, "idempotency_key": idempotency_key},
            created_at=resolved_now,
        )
        return OnboardingRunResult(run=run, created=True)

    def update_step_status(
        self,
        *,
        tenant_id: str,
        onboarding_run_id: str,
        step_name: str,
        status: str,
        actor_id: str | None,
        message: str | None = None,
        payload: Mapping[str, Any] | None = None,
        now: datetime | None = None,
    ) -> OnboardingRun:
        resolved_now = now or datetime.now(timezone.utc)
        run = self._require_run(tenant_id, onboarding_run_id)
        updated_step = OnboardingStep(
            name=step_name,
            status=status,
            updated_at=resolved_now,
            message=message,
            payload=payload or {},
        )
        updated_steps = dict(run.steps)
        updated_steps[step_name] = updated_step
        updated_run = replace(
            run,
            steps=updated_steps,
            updated_at=resolved_now,
            status=RUN_STATUS_FAILED if status == STEP_STATUS_FAILED else run.status,
        )
        self._run_store.update(updated_run)
        self._log_audit(
            tenant_id=tenant_id,
            site_id=None,
            actor_id=actor_id,
            action="onboarding_step_updated",
            status="success",
            message=message,
            payload={
                "onboarding_run_id": onboarding_run_id,
                "step_name": step_name,
                "status": status,
            },
            created_at=resolved_now,
        )
        return updated_run

    def attach_artifact(
        self,
        *,
        tenant_id: str,
        onboarding_run_id: str,
        artifact_type: str,
        artifact: Mapping[str, Any],
        actor_id: str | None,
        now: datetime | None = None,
    ) -> OnboardingRun:
        resolved_now = now or datetime.now(timezone.utc)
        run = self._require_run(tenant_id, onboarding_run_id)
        updated_artifacts = dict(run.artifacts)
        updated_artifacts[artifact_type] = dict(artifact)
        updated_run = replace(run, artifacts=updated_artifacts, updated_at=resolved_now)
        self._run_store.update(updated_run)
        self._log_audit(
            tenant_id=tenant_id,
            site_id=None,
            actor_id=actor_id,
            action="onboarding_artifact_attached",
            status="success",
            message=None,
            payload={
                "onboarding_run_id": onboarding_run_id,
                "artifact_type": artifact_type,
            },
            created_at=resolved_now,
        )
        return updated_run

    def mark_completed(
        self,
        *,
        tenant_id: str,
        onboarding_run_id: str,
        actor_id: str | None,
        now: datetime | None = None,
    ) -> OnboardingRun:
        resolved_now = now or datetime.now(timezone.utc)
        run = self._require_run(tenant_id, onboarding_run_id)
        updated_run = replace(
            run,
            status=RUN_STATUS_COMPLETED,
            completed_at=resolved_now,
            updated_at=resolved_now,
        )
        self._run_store.update(updated_run)
        self._log_audit(
            tenant_id=tenant_id,
            site_id=None,
            actor_id=actor_id,
            action="onboarding_run_completed",
            status="success",
            message=None,
            payload={"onboarding_run_id": onboarding_run_id},
            created_at=resolved_now,
        )
        return updated_run

    def create_tenant(
        self,
        *,
        tenant_id: str,
        display_name: str | None,
        actor_id: str | None,
        onboarding_run_id: str | None = None,
        now: datetime | None = None,
    ) -> TenantResult:
        resolved_now = now or datetime.now(timezone.utc)
        if onboarding_run_id:
            self._require_run(tenant_id, onboarding_run_id)
        existing = self._tenant_store.get(tenant_id)
        if existing:
            return TenantResult(tenant=existing, created=False)
        tenant = TenantRecord(
            tenant_id=tenant_id,
            status="draft",
            created_at=resolved_now,
            updated_at=resolved_now,
            display_name=display_name,
        )
        self._tenant_store.create(tenant)
        self._log_audit(
            tenant_id=tenant_id,
            site_id=None,
            actor_id=actor_id,
            action="onboarding_tenant_created",
            status="success",
            message=None,
            payload={"tenant_id": tenant_id},
            created_at=resolved_now,
        )
        if onboarding_run_id:
            self.update_step_status(
                tenant_id=tenant_id,
                onboarding_run_id=onboarding_run_id,
                step_name="create_tenant",
                status=STEP_STATUS_COMPLETED,
                actor_id=actor_id,
                now=resolved_now,
            )
        return TenantResult(tenant=tenant, created=True)

    def create_site(
        self,
        *,
        tenant_id: str,
        site_id: str,
        display_name: str | None,
        actor_id: str | None,
        onboarding_run_id: str | None = None,
        now: datetime | None = None,
    ) -> SiteResult:
        resolved_now = now or datetime.now(timezone.utc)
        if onboarding_run_id:
            self._require_run(tenant_id, onboarding_run_id)
        existing = self._site_store.get(tenant_id, site_id)
        if existing:
            return SiteResult(site=existing, created=False)
        site = SiteRecord(
            tenant_id=tenant_id,
            site_id=site_id,
            status="draft",
            created_at=resolved_now,
            updated_at=resolved_now,
            display_name=display_name,
        )
        self._site_store.create(site)
        self._log_audit(
            tenant_id=tenant_id,
            site_id=site_id,
            actor_id=actor_id,
            action="onboarding_site_created",
            status="success",
            message=None,
            payload={"tenant_id": tenant_id, "site_id": site_id},
            created_at=resolved_now,
        )
        if onboarding_run_id:
            self.update_step_status(
                tenant_id=tenant_id,
                onboarding_run_id=onboarding_run_id,
                step_name="create_site",
                status=STEP_STATUS_COMPLETED,
                actor_id=actor_id,
                now=resolved_now,
            )
        return SiteResult(site=site, created=True)

    def update_config_draft(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        config: Mapping[str, Any],
        schema_ref: str | None,
        actor_id: str | None,
        onboarding_run_id: str | None = None,
        now: datetime | None = None,
    ) -> ConfigDraftResult:
        resolved_now = now or datetime.now(timezone.utc)
        if onboarding_run_id:
            self._require_run(tenant_id, onboarding_run_id)
        draft = ConfigDraft(
            tenant_id=tenant_id,
            site_id=site_id,
            config=dict(config),
            schema_ref=schema_ref,
            updated_at=resolved_now,
        )
        self._config_store.upsert(draft)
        self._log_audit(
            tenant_id=tenant_id,
            site_id=site_id,
            actor_id=actor_id,
            action="onboarding_config_draft_updated",
            status="success",
            message=None,
            payload={
                "tenant_id": tenant_id,
                "site_id": site_id,
                "schema_ref": schema_ref,
            },
            created_at=resolved_now,
        )
        if onboarding_run_id:
            self.update_step_status(
                tenant_id=tenant_id,
                onboarding_run_id=onboarding_run_id,
                step_name="update_config_draft",
                status=STEP_STATUS_COMPLETED,
                actor_id=actor_id,
                now=resolved_now,
            )
        return ConfigDraftResult(draft=draft)

    def get_gate_run(self, *, tenant_id: str, gate_run_id: str) -> OnboardingGateRun | None:
        return self._gate_store.get(tenant_id, gate_run_id)

    def list_tenants(self) -> list[TenantRecord]:
        return self._tenant_store.list_all()

    def list_sites(self, tenant_id: str) -> list[SiteRecord]:
        return self._site_store.list_for_tenant(tenant_id)

    def list_gate_runs(self, tenant_id: str) -> list[OnboardingGateRun]:
        return self._gate_store.list_for_tenant(tenant_id)

    def run_cleanroom_gate(
        self,
        *,
        tenant_id: str,
        site_id: str,
        onboarding_run_id: str | None,
        gate_run_id: str | None,
        actor_id: str | None,
        idempotency_key: str | None = None,
        now: datetime | None = None,
    ) -> OnboardingGateRunResult:
        if not self._gate_runner:
            raise ValueError("Cleanroom gate runner unavailable")
        resolved_now = now or datetime.now(timezone.utc)
        if idempotency_key:
            existing = self._gate_store.find_by_idempotency_key(tenant_id, idempotency_key)
            if existing:
                return OnboardingGateRunResult(gate_run=existing, created=False)
        if gate_run_id:
            existing_by_id = self._gate_store.get(tenant_id, gate_run_id)
            if existing_by_id:
                return OnboardingGateRunResult(gate_run=existing_by_id, created=False)
        resolved_gate_id = gate_run_id or str(uuid4())
        outcome = self._gate_runner.run(
            tenant_id=tenant_id,
            site_id=site_id,
            gate_run_id=resolved_gate_id,
            now=resolved_now,
        )
        status = outcome.status if isinstance(outcome.status, str) else "failed"
        return self.run_gate(
            tenant_id=tenant_id,
            onboarding_run_id=onboarding_run_id,
            gate_run_id=resolved_gate_id,
            status=status,
            report=outcome.report,
            actor_id=actor_id,
            idempotency_key=idempotency_key,
            now=resolved_now,
        )

    def run_gate(
        self,
        *,
        tenant_id: str,
        onboarding_run_id: str | None,
        gate_run_id: str | None,
        status: str,
        report: Mapping[str, Any] | None,
        actor_id: str | None,
        idempotency_key: str | None = None,
        now: datetime | None = None,
    ) -> OnboardingGateRunResult:
        resolved_now = now or datetime.now(timezone.utc)
        if onboarding_run_id:
            self._require_run(tenant_id, onboarding_run_id)
        resolved_gate_id = gate_run_id or str(uuid4())
        idempotency_key = idempotency_key or build_gate_run_idempotency_key(
            tenant_id, resolved_gate_id
        )
        existing = self._gate_store.find_by_idempotency_key(tenant_id, idempotency_key)
        if existing:
            return OnboardingGateRunResult(gate_run=existing, created=False)
        gate_run = OnboardingGateRun(
            tenant_id=tenant_id,
            gate_run_id=resolved_gate_id,
            onboarding_run_id=onboarding_run_id,
            started_at=resolved_now,
            completed_at=resolved_now,
            status=status,
            report=report or {},
        )
        self._gate_store.create(gate_run, idempotency_key)
        self._log_audit(
            tenant_id=tenant_id,
            site_id=None,
            actor_id=actor_id,
            action="onboarding_gate_run_created",
            status="success",
            message=None,
            payload={
                "gate_run_id": resolved_gate_id,
                "onboarding_run_id": onboarding_run_id,
                "status": status,
                "idempotency_key": idempotency_key,
            },
            created_at=resolved_now,
        )
        if onboarding_run_id:
            self.attach_artifact(
                tenant_id=tenant_id,
                onboarding_run_id=onboarding_run_id,
                artifact_type="gate_report",
                artifact=report or {},
                actor_id=actor_id,
                now=resolved_now,
            )
            self.update_step_status(
                tenant_id=tenant_id,
                onboarding_run_id=onboarding_run_id,
                step_name="run_gate",
                status=STEP_STATUS_COMPLETED,
                actor_id=actor_id,
                now=resolved_now,
            )
        self._emit_gate_event(gate_run, resolved_now)
        return OnboardingGateRunResult(gate_run=gate_run, created=True)

    def activate(
        self,
        *,
        tenant_id: str,
        actor_id: str | None,
        onboarding_run_id: str | None = None,
        site_ids: Sequence[str] | None = None,
        now: datetime | None = None,
    ) -> ActivationResult:
        resolved_now = now or datetime.now(timezone.utc)
        if onboarding_run_id:
            self._require_run(tenant_id, onboarding_run_id)
        tenant = self._tenant_store.get(tenant_id)
        if not tenant:
            raise ValueError("Tenant not found")
        sites = self._site_store.list_for_tenant(tenant_id)
        if site_ids is not None:
            sites = [site for site in sites if site.site_id in site_ids]
        pending_tenant_activation = tenant.status != "live"
        sites_to_activate = [site for site in sites if site.status != "live"]
        needs_activation = pending_tenant_activation or bool(sites_to_activate)

        if needs_activation and self._requires_passing_gate(tenant_id, sites):
            latest_gate = self._latest_gate_run(tenant_id)
            if not latest_gate:
                raise ActivationBlockedError("Activation requires a passing gate run")
            if latest_gate.status.lower() != "passed":
                raise ActivationBlockedError("Latest gate run did not pass")

        updated_tenant = tenant
        activated = False
        if pending_tenant_activation:
            updated_tenant = replace(tenant, status="live", updated_at=resolved_now)
            self._tenant_store.update(updated_tenant)
            activated = True

        updated_sites: list[SiteRecord] = []
        for site in sites:
            if site.status == "live":
                updated_sites.append(site)
                continue
            updated_site = replace(site, status="live", updated_at=resolved_now)
            self._site_store.update(updated_site)
            updated_sites.append(updated_site)
            activated = True

        if activated:
            if pending_tenant_activation:
                self._pin_tenant_config(tenant_id, sites, actor_id, resolved_now)
            for site in sites_to_activate:
                self._pin_site_config(tenant_id, site.site_id, actor_id, resolved_now)
            self._log_audit(
                tenant_id=tenant_id,
                site_id=None,
                actor_id=actor_id,
                action="onboarding_activated",
                status="success",
                message=None,
                payload={
                    "tenant_id": tenant_id,
                    "site_ids": [site.site_id for site in updated_sites],
                },
                created_at=resolved_now,
            )
            if pending_tenant_activation:
                self._emit_activation_event(
                    tenant_id=tenant_id,
                    onboarding_run_id=onboarding_run_id,
                    sites=updated_sites,
                    now=resolved_now,
                )

        if onboarding_run_id:
            self.update_step_status(
                tenant_id=tenant_id,
                onboarding_run_id=onboarding_run_id,
                step_name="activate",
                status=STEP_STATUS_COMPLETED,
                actor_id=actor_id,
                now=resolved_now,
            )
            self.mark_completed(
                tenant_id=tenant_id,
                onboarding_run_id=onboarding_run_id,
                actor_id=actor_id,
                now=resolved_now,
            )
        return ActivationResult(
            tenant=updated_tenant,
            sites=tuple(updated_sites),
            activated=activated,
        )

    def _require_run(self, tenant_id: str, onboarding_run_id: str) -> OnboardingRun:
        run = self._run_store.get(tenant_id, onboarding_run_id)
        if not run:
            raise ValueError("Onboarding run not found")
        return run

    def _latest_gate_run(self, tenant_id: str) -> OnboardingGateRun | None:
        gate_runs = self._gate_store.list_for_tenant(tenant_id)
        if not gate_runs:
            return None

        def _sort_key(run: OnboardingGateRun) -> datetime:
            return run.completed_at or run.started_at

        return max(gate_runs, key=_sort_key)

    def _requires_passing_gate(self, tenant_id: str, sites: Sequence[SiteRecord]) -> bool:
        config = self._resolve_onboarding_config(tenant_id, sites)
        if not isinstance(config, Mapping):
            return True
        gate_settings = config.get("cleanroom_gate")
        if not isinstance(gate_settings, Mapping):
            return True
        enabled = bool(gate_settings.get("enabled", True))
        require_gate = bool(gate_settings.get("require_passing_gate_for_activation", True))
        return enabled and require_gate

    def _resolve_onboarding_config(
        self, tenant_id: str, sites: Sequence[SiteRecord]
    ) -> Mapping[str, Any]:
        tenant_draft = self._config_store.get_tenant(tenant_id)
        if tenant_draft and isinstance(tenant_draft.config, Mapping):
            config = tenant_draft.config
            if "cleanroom_gate" in config:
                return config
            agents = config.get("agents")
            if isinstance(agents, Mapping):
                onboarding = agents.get("onboarding")
                if isinstance(onboarding, Mapping):
                    return onboarding
        site_id = sites[0].site_id if sites else None
        if site_id is None:
            return {}
        return self._onboarding_config_provider(tenant_id, site_id)

    def _resolve_config_snapshot(
        self, tenant_id: str, site_id: str
    ) -> tuple[Mapping[str, Any], str | None, Mapping[str, Any], str | None]:
        tenant_draft = self._config_store.get_tenant(tenant_id)
        site_draft = self._config_store.get_site(tenant_id, site_id)
        tenant_config: Mapping[str, Any] | None = None
        tenant_schema_ref: str | None = None
        site_config: Mapping[str, Any] | None = None
        site_schema_ref: str | None = None

        if tenant_draft and isinstance(tenant_draft.config, Mapping):
            tenant_config = tenant_draft.config
            tenant_schema_ref = tenant_draft.schema_ref
        if site_draft and isinstance(site_draft.config, Mapping):
            site_config = site_draft.config
            site_schema_ref = site_draft.schema_ref

        if tenant_config is None or site_config is None:
            loaded = self._config_loader(tenant_id, site_id)
            if tenant_config is None:
                tenant_config = loaded.tenant
            if site_config is None:
                site_config = loaded.site

        return tenant_config, tenant_schema_ref, site_config, site_schema_ref

    def _pin_tenant_config(
        self,
        tenant_id: str,
        sites: Sequence[SiteRecord],
        actor_id: str | None,
        now: datetime,
    ) -> None:
        if not sites:
            return
        tenant_config, tenant_schema_ref, _, _ = self._resolve_config_snapshot(
            tenant_id, sites[0].site_id
        )
        version_id = str(uuid4())
        config_version = (
            tenant_config.get("config_version") if isinstance(tenant_config, Mapping) else None
        )
        pinned = PinnedConfigVersion(
            tenant_id=tenant_id,
            site_id=None,
            config_type="tenant",
            version_id=version_id,
            config_version=config_version,
            schema_ref=tenant_schema_ref,
            config=tenant_config,
            pinned_at=now,
        )
        self._config_pin_store.pin(pinned)
        self._log_audit(
            tenant_id=tenant_id,
            site_id=None,
            actor_id=actor_id,
            action="onboarding_config_pinned",
            status="success",
            message=None,
            payload={
                "config_type": "tenant",
                "version_id": version_id,
                "config_version": config_version,
            },
            created_at=now,
        )

    def _pin_site_config(
        self,
        tenant_id: str,
        site_id: str,
        actor_id: str | None,
        now: datetime,
    ) -> None:
        _, _, site_config, site_schema_ref = self._resolve_config_snapshot(tenant_id, site_id)
        version_id = str(uuid4())
        config_version = (
            site_config.get("config_version") if isinstance(site_config, Mapping) else None
        )
        pinned = PinnedConfigVersion(
            tenant_id=tenant_id,
            site_id=site_id,
            config_type="site",
            version_id=version_id,
            config_version=config_version,
            schema_ref=site_schema_ref,
            config=site_config,
            pinned_at=now,
        )
        self._config_pin_store.pin(pinned)
        self._log_audit(
            tenant_id=tenant_id,
            site_id=site_id,
            actor_id=actor_id,
            action="onboarding_config_pinned",
            status="success",
            message=None,
            payload={
                "config_type": "site",
                "site_id": site_id,
                "version_id": version_id,
                "config_version": config_version,
            },
            created_at=now,
        )

    def _emit_activation_event(
        self,
        *,
        tenant_id: str,
        onboarding_run_id: str | None,
        sites: Sequence[SiteRecord],
        now: datetime,
    ) -> None:
        if not self._event_store:
            return
        event = EventLogEntry(
            event_id=str(uuid4()),
            event_type="onboarding.completed",
            occurred_at=now,
            received_at=now,
            tenant_id=tenant_id,
            site_id=None,
            source_system="onboarding",
            source_record_id=onboarding_run_id,
            correlation_id=onboarding_run_id,
            idempotency_key=f"{tenant_id}:WF-ONB-ACTIVATE",
            payload={
                "tenant_id": tenant_id,
                "site_ids": [site.site_id for site in sites],
                "onboarding_run_id": onboarding_run_id,
            },
        )
        self._event_store.record(event)

    def _emit_gate_event(self, gate_run: OnboardingGateRun, now: datetime) -> None:
        if not self._event_store:
            return
        status_value = gate_run.status.lower()
        event_type = (
            "onboarding.gate.passed" if status_value == "passed" else "onboarding.gate.failed"
        )
        event = EventLogEntry(
            event_id=str(uuid4()),
            event_type=event_type,
            occurred_at=now,
            received_at=now,
            tenant_id=gate_run.tenant_id,
            site_id=None,
            source_system="onboarding",
            source_record_id=gate_run.gate_run_id,
            correlation_id=gate_run.gate_run_id,
            idempotency_key=f"{gate_run.tenant_id}:{gate_run.gate_run_id}",
            payload={
                "gate_run_id": gate_run.gate_run_id,
                "onboarding_run_id": gate_run.onboarding_run_id,
                "status": gate_run.status,
                "report": gate_run.report,
            },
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


def build_default_onboarding_service(
    *,
    event_store: EventLogStore | None = None,
    gate_runner: Any | None = None,
) -> OnboardingService:
    return OnboardingService(
        run_store=InMemoryOnboardingRunStore(),
        gate_store=InMemoryOnboardingGateRunStore(),
        tenant_store=InMemoryTenantStore(),
        site_store=InMemorySiteStore(),
        config_store=InMemoryOnboardingConfigDraftStore(),
        config_pin_store=InMemoryConfigPinStore(),
        audit_log=InMemoryAuditLogStore(),
        event_store=event_store or InMemoryEventLogStore(),
        gate_runner=gate_runner,
    )
