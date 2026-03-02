from __future__ import annotations

from datetime import date

import pytest

from ingest.connectors.base import (
    FetchResult,
    Watermark,
    WatermarkState,
    next_watermark_state,
)


def test_watermark_json_roundtrip() -> None:
    wm = Watermark(value=date(2026, 2, 9))
    assert Watermark.from_json(wm.to_json()) == wm


def test_watermark_state_json_roundtrip() -> None:
    state = WatermarkState(watermark=Watermark(value=date(2026, 1, 2)))
    assert WatermarkState.from_json(state.to_json()) == state


def test_fetch_result_json_roundtrip() -> None:
    result = FetchResult(
        records=[{"a": 1}],
        state=WatermarkState(watermark=Watermark(value=date(2026, 2, 1))),
    )
    assert FetchResult.from_json(result.to_json()) == result


def test_next_watermark_state_returns_end_date() -> None:
    state = next_watermark_state(start_date=date(2026, 2, 1), end_date=date(2026, 2, 9))
    assert state.watermark.value == date(2026, 2, 9)


def test_next_watermark_state_rejects_reversed_dates() -> None:
    with pytest.raises(ValueError, match="end_date must be on/after start_date"):
        next_watermark_state(start_date=date(2026, 2, 9), end_date=date(2026, 2, 1))

