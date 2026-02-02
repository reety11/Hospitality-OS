from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Type

import pytest
from jsonschema import Draft202012Validator
from pydantic import BaseModel

from hospo_os.config.loader import resolve_schema
from hospo_os.virtual_controller.schemas import (
    Alert,
    EventEnvelope,
    EvidenceBundle,
    GRNDiscrepancy,
    InvoiceHeader,
    InvoiceLine,
    SiteConfig,
    StatementInvoiceRef,
    Task,
    TenantConfig,
    VatConfig,
    VatPeriod,
    VatSnapshot,
)

SCHEMA_DIR = Path(__file__).resolve().parents[2] / "docs" / "schemas"
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "virtual_controller"


@dataclass(frozen=True)
class SchemaCase:
    name: str
    model: Type[BaseModel]
    fixture_file: str
    schema_file: str


SCHEMA_CASES = (
    SchemaCase(
        name="event_envelope",
        model=EventEnvelope,
        fixture_file="event_envelope.json",
        schema_file="event_envelope.schema.json",
    ),
    SchemaCase(
        name="evidence_bundle",
        model=EvidenceBundle,
        fixture_file="evidence_bundle.json",
        schema_file="evidence_bundle.schema.json",
    ),
    SchemaCase(
        name="task",
        model=Task,
        fixture_file="task.json",
        schema_file="task.schema.json",
    ),
    SchemaCase(
        name="alert",
        model=Alert,
        fixture_file="alert.json",
        schema_file="alert.schema.json",
    ),
    SchemaCase(
        name="invoice_header",
        model=InvoiceHeader,
        fixture_file="invoice_header.json",
        schema_file="invoice_header.schema.json",
    ),
    SchemaCase(
        name="invoice_line",
        model=InvoiceLine,
        fixture_file="invoice_line.json",
        schema_file="invoice_line.schema.json",
    ),
    SchemaCase(
        name="statement_invoice_ref",
        model=StatementInvoiceRef,
        fixture_file="statement_invoice_ref.json",
        schema_file="statement_invoice_ref.schema.json",
    ),
    SchemaCase(
        name="grn_discrepancy",
        model=GRNDiscrepancy,
        fixture_file="grn_discrepancy.json",
        schema_file="grn_discrepancy.schema.json",
    ),
    SchemaCase(
        name="vat_period",
        model=VatPeriod,
        fixture_file="vat_period.json",
        schema_file="vat_period.schema.json",
    ),
    SchemaCase(
        name="vat_snapshot",
        model=VatSnapshot,
        fixture_file="vat_snapshot.json",
        schema_file="vat_snapshot.schema.json",
    ),
    SchemaCase(
        name="tenant_config",
        model=TenantConfig,
        fixture_file="tenant_config.json",
        schema_file="tenant_config.schema.json",
    ),
    SchemaCase(
        name="site_config",
        model=SiteConfig,
        fixture_file="site_config.json",
        schema_file="site_config.schema.json",
    ),
)


@pytest.mark.parametrize("case", SCHEMA_CASES, ids=lambda case: case.name)
def test_schema_round_trip(case: SchemaCase) -> None:
    raw = json.loads((FIXTURES_DIR / case.fixture_file).read_text(encoding="utf-8"))

    model = case.model.model_validate(raw)
    dumped = model.model_dump(mode="json", exclude_none=True)

    assert dumped == raw

    schema_path = SCHEMA_DIR / case.schema_file
    schema = resolve_schema(json.loads(schema_path.read_text(encoding="utf-8")), schema_path.parent)
    Draft202012Validator(schema).validate(dumped)


def test_vat_config_advisory_only_when_scheme_unknown() -> None:
    config = VatConfig(scheme=None, reminder_offsets_days=[21, 7, 2])
    assert config.advisory_only is True
