from __future__ import annotations

import pytest

from ingest.pubs.normalize import (
    haversine_meters,
    normalize_address_lines,
    normalize_name,
    normalize_postcode,
    normalize_whitespace,
)


@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [
        (" SW1A  1AA ", "SW1A 1AA"),
        ("sw1a1aa", "SW1A 1AA"),
        ("sw1a-1aa", "SW1A 1AA"),
        ("W1A0AX", "W1A 0AX"),
        ("gir 0aa", "GIR 0AA"),
    ],
)
def test_normalize_postcode_uk_shapes(raw_value: str, expected: str) -> None:
    assert normalize_postcode(raw_value) == expected


def test_normalize_postcode_fallback_for_non_postcode_text() -> None:
    assert normalize_postcode(" around king's cross ") == "AROUND KING'S CROSS"


def test_normalize_whitespace_collapses_runs() -> None:
    assert normalize_whitespace("  10\nDowning\t Street  ") == "10 Downing Street"


def test_normalize_address_lines_handles_london_edge_cases() -> None:
    assert normalize_address_lines(
        [
            "  10, Downing St. ",
            "",
            None,
            " St. James's ",
            " london ",
            "sw1a1aa",
        ],
    ) == (
        "10 DOWNING ST",
        "ST JAMESS",
        "LONDON",
        "SW1A 1AA",
    )


def test_normalize_name_strips_punctuation_and_expands_ampersand() -> None:
    assert normalize_name(" The King's Arms & Co., Ltd. ") == "THE KINGS ARMS AND CO LTD"


def test_haversine_meters_zero_when_points_match() -> None:
    assert haversine_meters(51.5074, -0.1278, 51.5074, -0.1278) == pytest.approx(0.0)


def test_haversine_meters_reasonable_london_distance() -> None:
    # Big Ben -> Buckingham Palace (roughly 1.2 km)
    distance = haversine_meters(51.5007, -0.1246, 51.5014, -0.1419)
    assert distance == pytest.approx(1_196.0, rel=0.03)
