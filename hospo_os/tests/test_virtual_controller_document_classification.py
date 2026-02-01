from __future__ import annotations

import json
from pathlib import Path

from hospo_os.virtual_controller.document_classification import (
    DOCUMENT_TYPE_INVOICE,
    DOCUMENT_TYPE_STATEMENT,
    DocumentTypeClassifier,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "virtual_controller"


def _load_fixture(name: str) -> dict:
    return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8"))


def test_document_classification_invoice_fixture() -> None:
    classifier = DocumentTypeClassifier()
    payload = _load_fixture("document_invoice.json")

    result = classifier.classify(file_name=payload.get("file_name"), text=payload.get("text"))

    assert result.document_type == DOCUMENT_TYPE_INVOICE
    assert result.confidence >= 0.5


def test_document_classification_statement_fixture() -> None:
    classifier = DocumentTypeClassifier()
    payload = _load_fixture("document_statement.json")

    result = classifier.classify(file_name=payload.get("file_name"), text=payload.get("text"))

    assert result.document_type == DOCUMENT_TYPE_STATEMENT
    assert result.confidence >= 0.5
