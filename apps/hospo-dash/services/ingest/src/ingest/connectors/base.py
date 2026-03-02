from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date
from typing import Any


@dataclass(frozen=True)
class Watermark:
    """Date-based watermark for incremental sync.

    For now, connectors are expected to be able to fetch by (inclusive) date window.
    """

    value: date

    def to_json(self) -> dict[str, str]:
        return {"value": self.value.isoformat()}

    @staticmethod
    def from_json(data: dict[str, Any]) -> "Watermark":
        raw_value = data.get("value")
        if not isinstance(raw_value, str):
            raise ValueError("Watermark JSON must include string 'value'")
        return Watermark(value=date.fromisoformat(raw_value))


@dataclass(frozen=True)
class WatermarkState:
    """JSON-serializable connector state wrapper."""

    watermark: Watermark

    def to_json(self) -> dict[str, Any]:
        return {"watermark": self.watermark.to_json()}

    @staticmethod
    def from_json(data: dict[str, Any]) -> "WatermarkState":
        raw_wm = data.get("watermark")
        if not isinstance(raw_wm, dict):
            raise ValueError("WatermarkState JSON must include object 'watermark'")
        return WatermarkState(watermark=Watermark.from_json(raw_wm))


@dataclass(frozen=True)
class FetchResult:
    records: list[dict[str, Any]]
    state: WatermarkState

    def to_json(self) -> dict[str, Any]:
        return {"records": self.records, "state": self.state.to_json()}

    @staticmethod
    def from_json(data: dict[str, Any]) -> "FetchResult":
        raw_records = data.get("records")
        raw_state = data.get("state")
        if not isinstance(raw_records, list):
            raise ValueError("FetchResult JSON must include list 'records'")
        if not isinstance(raw_state, dict):
            raise ValueError("FetchResult JSON must include object 'state'")
        return FetchResult(records=raw_records, state=WatermarkState.from_json(raw_state))


class BaseConnector(ABC):
    provider: str

    @abstractmethod
    def fetch_sales(
        self, *, site_id: str, start_date: date, end_date: date, state: WatermarkState | None
    ) -> FetchResult:
        raise NotImplementedError

    @abstractmethod
    def fetch_reservations(
        self, *, site_id: str, start_date: date, end_date: date, state: WatermarkState | None
    ) -> FetchResult:
        raise NotImplementedError

    @abstractmethod
    def fetch_finance(
        self, *, site_id: str, start_date: date, end_date: date, state: WatermarkState | None
    ) -> FetchResult:
        raise NotImplementedError


def next_watermark_state(*, start_date: date, end_date: date) -> WatermarkState:
    """Return the next watermark after processing an inclusive date range."""

    if end_date < start_date:
        raise ValueError("end_date must be on/after start_date")
    return WatermarkState(watermark=Watermark(value=end_date))
