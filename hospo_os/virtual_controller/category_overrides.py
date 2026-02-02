from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Sequence

from hospo_os.storage import BigQueryAdapter, InMemoryBqClient
from hospo_os.virtual_controller.audit_log import write_audit_log_entry
from hospo_os.virtual_controller.bq import VIRTUAL_CONTROLLER_TABLES
from hospo_os.virtual_controller.line_categorization import (
    DEFAULT_OVERRIDE_STORE,
    CategoryOverrideStore,
)


class CategoryOverrideError(ValueError):
    pass


@dataclass(frozen=True)
class CategoryOverrideResult:
    tenant_id: str
    invoice_id: str
    line_id: str
    category_id: str
    override_reason: str | None
    overridden_at: datetime
    audit_id: str
    learned_keywords: tuple[str, ...]
    line_update_attempted: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "tenant_id": self.tenant_id,
            "invoice_id": self.invoice_id,
            "line_id": self.line_id,
            "category_id": self.category_id,
            "override_reason": self.override_reason,
            "overridden_at": self.overridden_at.isoformat(),
            "audit_id": self.audit_id,
            "learned_keywords": list(self.learned_keywords),
            "line_update_attempted": self.line_update_attempted,
        }


class CategoryOverrideService:
    def __init__(
        self,
        *,
        bq: BigQueryAdapter,
        override_store: CategoryOverrideStore | None = None,
    ) -> None:
        self._bq = bq
        self._override_store = override_store or DEFAULT_OVERRIDE_STORE

    def apply_override(
        self,
        *,
        tenant_id: str,
        invoice_id: str,
        line_id: str,
        category_id: str,
        actor_id: str,
        actor_roles: Sequence[str] | None = None,
        supplier_key: str | None,
        line_description: str | None,
        override_reason: str | None = None,
        now: datetime | None = None,
    ) -> CategoryOverrideResult:
        cleaned_tenant = tenant_id.strip()
        if not cleaned_tenant:
            raise CategoryOverrideError("Missing tenant_id")
        cleaned_invoice = invoice_id.strip()
        if not cleaned_invoice:
            raise CategoryOverrideError("Missing invoice_id")
        cleaned_line = line_id.strip()
        if not cleaned_line:
            raise CategoryOverrideError("Missing line_id")
        cleaned_category = category_id.strip()
        if not cleaned_category:
            raise CategoryOverrideError("Missing category_id")
        cleaned_actor = actor_id.strip()
        if not cleaned_actor:
            raise CategoryOverrideError("Missing actor_id")

        timestamp = now or datetime.now(timezone.utc)
        dataset = self._bq.dataset_for_tenant(cleaned_tenant)
        self._write_override(
            dataset=dataset,
            tenant_id=cleaned_tenant,
            invoice_id=cleaned_invoice,
            line_id=cleaned_line,
            category_id=cleaned_category,
            actor_id=cleaned_actor,
            override_reason=override_reason,
            overridden_at=timestamp,
        )
        learned_keywords = self._override_store.learn_override(
            tenant_id=cleaned_tenant,
            supplier_key=supplier_key,
            line_description=line_description,
            category_id=cleaned_category,
        )
        line_update_attempted = self._update_invoice_line_category(
            dataset=dataset,
            tenant_id=cleaned_tenant,
            invoice_id=cleaned_invoice,
            line_id=cleaned_line,
            category_id=cleaned_category,
        )
        audit_id = self._write_audit_log(
            dataset=dataset,
            tenant_id=cleaned_tenant,
            actor_id=cleaned_actor,
            actor_roles=actor_roles,
            invoice_id=cleaned_invoice,
            line_id=cleaned_line,
            category_id=cleaned_category,
            override_reason=override_reason,
            learned_keywords=learned_keywords,
            occurred_at=timestamp,
        )
        return CategoryOverrideResult(
            tenant_id=cleaned_tenant,
            invoice_id=cleaned_invoice,
            line_id=cleaned_line,
            category_id=cleaned_category,
            override_reason=override_reason,
            overridden_at=timestamp,
            audit_id=audit_id,
            learned_keywords=learned_keywords,
            line_update_attempted=line_update_attempted,
        )

    def _write_override(
        self,
        *,
        dataset: str,
        tenant_id: str,
        invoice_id: str,
        line_id: str,
        category_id: str,
        actor_id: str,
        override_reason: str | None,
        overridden_at: datetime,
    ) -> None:
        table = VIRTUAL_CONTROLLER_TABLES["category_overrides"]
        row = {
            "tenant_id": tenant_id,
            "invoice_id": invoice_id,
            "line_id": line_id,
            "category_id": category_id,
            "overridden_by_user_id": actor_id,
            "overridden_at": overridden_at,
            "override_reason": override_reason,
        }
        self._bq.upsert(table, dataset, row)

    def _update_invoice_line_category(
        self,
        *,
        dataset: str,
        tenant_id: str,
        invoice_id: str,
        line_id: str,
        category_id: str,
    ) -> bool:
        table = VIRTUAL_CONTROLLER_TABLES["invoice_lines"]
        sql = (
            f"UPDATE {self._bq.qualified_table(dataset, table.name)}\n"
            "SET category_id = @category_id,\n"
            "  category_confidence = @category_confidence\n"
            "WHERE tenant_id = @tenant_id\n"
            "  AND invoice_id = @invoice_id\n"
            "  AND line_id = @line_id"
        )
        self._bq.query(
            sql,
            {
                "category_id": category_id,
                "category_confidence": 1.0,
                "tenant_id": tenant_id,
                "invoice_id": invoice_id,
                "line_id": line_id,
            },
        )
        return True

    def _write_audit_log(
        self,
        *,
        dataset: str,
        tenant_id: str,
        actor_id: str,
        actor_roles: Sequence[str] | None,
        invoice_id: str,
        line_id: str,
        category_id: str,
        override_reason: str | None,
        learned_keywords: tuple[str, ...],
        occurred_at: datetime,
    ) -> str:
        metadata = {
            "invoice_id": invoice_id,
            "line_id": line_id,
            "category_id": category_id,
            "override_reason": override_reason,
            "learned_keywords": list(learned_keywords),
        }
        evidence_refs = [{"type": "invoice_line", "invoice_id": invoice_id, "line_id": line_id}]
        return write_audit_log_entry(
            bq=self._bq,
            dataset=dataset,
            tenant_id=tenant_id,
            actor_user_id=actor_id,
            actor_roles=actor_roles,
            action_type="category_override",
            object_type="invoice_line",
            object_id=f"{invoice_id}:{line_id}",
            occurred_at=occurred_at,
            status="success",
            evidence_refs=evidence_refs,
            metadata=metadata,
        )


def build_default_category_override_service() -> CategoryOverrideService:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    return CategoryOverrideService(bq=bq, override_store=DEFAULT_OVERRIDE_STORE)


__all__ = [
    "CategoryOverrideError",
    "CategoryOverrideResult",
    "CategoryOverrideService",
    "build_default_category_override_service",
]
