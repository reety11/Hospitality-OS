from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from ingest.raw_writer import (
    RawExtractWriter,
    raw_extract_object_name,
    resolve_raw_write_target,
)


def test_raw_extract_object_name_format() -> None:
    ts = datetime(2026, 2, 9, 12, 34, 56, tzinfo=timezone.utc)
    name = raw_extract_object_name(
        provider="toast",
        site_id="site_123",
        business_date=date(2026, 2, 9),
        timestamp=ts,
    )
    assert (
        name
        == "raw/toast/site_123/2026-02-09/20260209T123456Z.json"
    )


def test_raw_extract_object_name_requires_tzaware() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        raw_extract_object_name(
            provider="toast",
            site_id="site_123",
            business_date=date(2026, 2, 9),
            timestamp=datetime(2026, 2, 9, 12, 0, 0),
        )


def test_resolve_raw_write_target_gcs() -> None:
    ts = datetime(2026, 2, 9, 12, 34, 56, tzinfo=timezone.utc)
    target = resolve_raw_write_target(
        raw_bucket="my-bucket",
        provider="toast",
        site_id="site_123",
        business_date=date(2026, 2, 9),
        timestamp=ts,
    )
    assert target.gcs_uri == "gs://my-bucket/raw/toast/site_123/2026-02-09/20260209T123456Z.json"
    assert target.local_path is None


def test_resolve_raw_write_target_local() -> None:
    ts = datetime(2026, 2, 9, 12, 34, 56, tzinfo=timezone.utc)
    target = resolve_raw_write_target(
        raw_bucket=None,
        provider="toast",
        site_id="site_123",
        business_date=date(2026, 2, 9),
        timestamp=ts,
        base_dir=Path("/tmp/data"),
    )
    assert target.gcs_uri is None
    assert target.local_path == Path(
        "/tmp/data/raw/toast/site_123/2026-02-09/20260209T123456Z.json"
    )


def test_writer_local_writes_file(tmp_path: Path) -> None:
    ts = datetime(2026, 2, 9, 12, 34, 56, tzinfo=timezone.utc)
    writer = RawExtractWriter(raw_bucket=None, base_dir=tmp_path)
    target = writer.write_json(
        provider="toast",
        site_id="site_123",
        business_date=date(2026, 2, 9),
        payload={"hello": "world"},
        timestamp=ts,
    )
    assert target.local_path == tmp_path / "raw/toast/site_123/2026-02-09/20260209T123456Z.json"
    assert target.local_path.read_text("utf-8").strip() == '{"hello":"world"}'

