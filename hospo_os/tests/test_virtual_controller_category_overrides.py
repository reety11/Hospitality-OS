from __future__ import annotations

from datetime import datetime, timezone

from hospo_os.storage import BigQueryAdapter, InMemoryBqClient
from hospo_os.virtual_controller.category_overrides import CategoryOverrideService
from hospo_os.virtual_controller.line_categorization import (
    OVERRIDE_PREDICTOR,
    CategoryOverrideStore,
    OverrideAwareLineCategorizer,
)


def test_category_override_learning_applies_to_future_lines() -> None:
    store = CategoryOverrideStore()
    learned = store.learn_override(
        tenant_id="tenant-1",
        supplier_key="Laundry Co",
        line_description="Linen rental charge",
        category_id="laundry",
    )

    assert "linen" in learned

    categorizer = OverrideAwareLineCategorizer(override_store=store)
    prediction = categorizer.predict_line(
        tenant_id="tenant-1",
        supplier_key="Laundry Co",
        line_description="Monthly linen rental Feb",
    )

    assert prediction.category_id == "laundry"
    assert prediction.predictor == OVERRIDE_PREDICTOR


def test_category_override_service_persists_override_and_audit() -> None:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    store = CategoryOverrideStore()
    service = CategoryOverrideService(bq=bq, override_store=store)

    result = service.apply_override(
        tenant_id="tenant_1",
        invoice_id="inv_123",
        line_id="line_456",
        category_id="utilities",
        actor_id="user_9",
        actor_roles=["Owner"],
        supplier_key="Energy Supplier",
        line_description="Electricity supply",
        override_reason="Utility contract",
        now=datetime(2026, 2, 1, tzinfo=timezone.utc),
    )

    sqls = [record.sql for record in bq_client.queries]
    assert any("category_overrides" in sql for sql in sqls)
    assert any("audit_log" in sql for sql in sqls)
    assert any("invoice_lines" in sql for sql in sqls)
    audit_record = next(record for record in bq_client.queries if "audit_log" in record.sql)
    audit_params = {param.name: param.value for param in audit_record.parameters}
    metadata = audit_params["metadata_json"]
    assert metadata.get("actor_role") == "Owner" or "Owner" in metadata.get("actor_roles", [])
    assert result.audit_id
    assert "electricity" in result.learned_keywords
