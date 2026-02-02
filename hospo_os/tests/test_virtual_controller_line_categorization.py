from __future__ import annotations

from hospo_os.virtual_controller.line_categorization import DeterministicLineCategorizer


def test_line_categorization_supplier_and_keyword_match() -> None:
    categorizer = DeterministicLineCategorizer()

    prediction = categorizer.predict_line(
        supplier_key="Britvic Ltd",
        line_description="Coca Cola Zero 24x330ml",
    )

    assert prediction.category_id == "beverage"
    assert prediction.confidence >= 0.8
    assert "category:beverage" in prediction.reason_codes
    assert any(code.startswith("supplier_keyword:") for code in prediction.reason_codes)
    assert any(code.startswith("line_keyword:") for code in prediction.reason_codes)


def test_line_categorization_strong_rent_keyword() -> None:
    categorizer = DeterministicLineCategorizer()

    prediction = categorizer.predict_line(
        supplier_key="Property Holdings",
        line_description="Rent January 2026",
    )

    assert prediction.category_id == "rent"
    assert prediction.confidence >= 0.85
    assert "line_keyword:rent" in prediction.reason_codes


def test_line_categorization_fallback_when_no_match() -> None:
    categorizer = DeterministicLineCategorizer()

    prediction = categorizer.predict_line(
        supplier_key="Unknown Supplier",
        line_description="Miscellaneous charge",
    )

    assert prediction.category_id == "other"
    assert prediction.confidence <= 0.4
    assert "no_rule_match" in prediction.reason_codes
