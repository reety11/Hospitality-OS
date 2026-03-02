from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from ingest.pubs.licensing.csv_ingest import download_csv_rows, parse_csv_text

_FIXTURE_DIR = (
    Path(__file__).resolve().parent.parent
    / "src"
    / "ingest"
    / "pubs"
    / "licensing"
    / "fixtures"
)
_CAMDEN_FIXTURE_PATH = _FIXTURE_DIR / "camden_register_sample.csv"


@dataclass(frozen=True)
class _TransportCall:
    url: str
    timeout_s: float


class _FakeTransport:
    def __init__(self, *, response_text: str) -> None:
        self._response_text = response_text
        self.calls: list[_TransportCall] = []

    def __call__(self, *, url: str, timeout_s: float) -> str:
        self.calls.append(_TransportCall(url=url, timeout_s=timeout_s))
        return self._response_text


@pytest.mark.parametrize(
    ("fixture_name", "expected_column"),
    [
        ("camden_register_sample.csv", "Premises Name"),
        ("ealing_register_sample.csv", "premises"),
        ("southwark_register_sample.csv", "Premises"),
    ],
)
def test_parse_csv_text_returns_dict_rows(fixture_name: str, expected_column: str) -> None:
    rows = parse_csv_text((_FIXTURE_DIR / fixture_name).read_text(encoding="utf-8"))

    assert len(rows) == 2
    assert expected_column in rows[0]


def test_download_csv_rows_uses_injected_transport() -> None:
    transport = _FakeTransport(response_text=_CAMDEN_FIXTURE_PATH.read_text(encoding="utf-8"))

    rows = download_csv_rows(
        source_url="https://example.org/camden/premises_licences.csv",
        delimiter=",",
        timeout_s=8.0,
        transport=transport,
    )

    assert len(rows) == 2
    assert rows[0]["Premises Name"] == "The King's Arms"
    assert rows[1]["Licence Status"] == "Suspended"
    assert rows[1]["Licence Reference"] == ""
    assert transport.calls == [
        _TransportCall(
            url="https://example.org/camden/premises_licences.csv",
            timeout_s=8.0,
        )
    ]
