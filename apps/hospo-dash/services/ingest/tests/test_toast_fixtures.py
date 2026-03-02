from __future__ import annotations

from datetime import date

from ingest.providers.toast import ToastFixtureConnector


def test_toast_fixture_parses_check() -> None:
    connector = ToastFixtureConnector()
    result = connector.fetch_sales(
        site_id="site_1",
        start_date=date(2026, 2, 8),
        end_date=date(2026, 2, 8),
        state=None,
    )

    assert len(result.records) >= 1
    record = result.records[0]
    assert record["check_id"]
    assert record["opened_at"]
    assert record["closed_at"]
    assert record["gross_sales"]
    assert record["net_sales"]
    assert record["tax"]
    assert record["tip"]
    assert record["service_charge"] is not None

    items = record["line_items"]
    assert isinstance(items, list)
    assert items
    assert items[0]["menu_item_name"]
    assert items[0]["qty"]
    assert items[0]["price"]

