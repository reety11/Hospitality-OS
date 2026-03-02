from __future__ import annotations

import pytest

from ingest.pubs.osm_signals import derive_osm_status_signal


@pytest.mark.parametrize(
    ("tags", "expected_status"),
    [
        ({"amenity": "pub", "name": "The King's Arms"}, "open"),
        ({"closed:amenity": "pub"}, "closed"),
        ({"was:amenity": "pub"}, "closed"),
        ({"amenity": "dead_pub"}, "closed"),
        ({"disused:amenity": "pub"}, "disused"),
        ({"shop": "bakery"}, "unknown"),
    ],
)
def test_derive_osm_status_signal_status(tags: dict[str, str], expected_status: str) -> None:
    status, _confidence = derive_osm_status_signal(tags)

    assert status == expected_status


def test_derive_osm_status_signal_gives_high_confidence_to_closed_or_disused() -> None:
    closed_status, closed_confidence = derive_osm_status_signal({"closed:amenity": "pub"})
    disused_status, disused_confidence = derive_osm_status_signal({"disused:amenity": "pub"})

    assert closed_status == "closed"
    assert disused_status == "disused"
    assert closed_confidence == pytest.approx(0.95)
    assert disused_confidence == pytest.approx(0.95)
