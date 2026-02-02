from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any, Mapping, Sequence
from uuid import uuid4

from hospo_os.storage import BigQueryAdapter
from hospo_os.virtual_controller.bq import VIRTUAL_CONTROLLER_TABLES


def deterministic_audit_id(tenant_id: str, object_id: str, action_type: str) -> str:
    seed = f"{tenant_id}|{object_id}|{action_type}"
    return f"audit_{hashlib.sha256(seed.encode('utf-8')).hexdigest()}"


def write_audit_log_entry(
    *,
    bq: BigQueryAdapter,
    tenant_id: str,
    occurred_at: datetime,
    action_type: str,
    object_type: str,
    object_id: str,
    status: str,
    actor_user_id: str | None = None,
    actor_roles: Sequence[str] | None = None,
    metadata: Mapping[str, Any] | None = None,
    evidence_refs: Sequence[Mapping[str, Any]] | None = None,
    audit_id: str | None = None,
    dataset: str | None = None,
) -> str:
    resolved_audit_id = audit_id or f"audit_{uuid4().hex}"
    metadata_payload = dict(metadata or {})
    roles = _coerce_roles(actor_roles)
    if roles:
        metadata_payload.setdefault("actor_roles", roles)
        if len(roles) == 1:
            metadata_payload.setdefault("actor_role", roles[0])

    row = {
        "tenant_id": tenant_id,
        "audit_id": resolved_audit_id,
        "occurred_at": occurred_at,
        "actor_user_id": actor_user_id,
        "action_type": action_type,
        "object_type": object_type,
        "object_id": object_id,
        "evidence_refs": list(evidence_refs or []),
        "metadata_json": metadata_payload,
        "status": status,
    }
    target_dataset = dataset or bq.dataset_for_tenant(tenant_id)
    table = VIRTUAL_CONTROLLER_TABLES["audit_log"]
    bq.upsert(table, target_dataset, row)
    return resolved_audit_id


def _coerce_roles(actor_roles: Sequence[str] | None) -> list[str] | None:
    if not actor_roles:
        return None
    cleaned = [str(role).strip() for role in actor_roles if str(role).strip()]
    if not cleaned:
        return None
    seen: set[str] = set()
    ordered: list[str] = []
    for role in cleaned:
        if role in seen:
            continue
        seen.add(role)
        ordered.append(role)
    return ordered


__all__ = ["deterministic_audit_id", "write_audit_log_entry"]
