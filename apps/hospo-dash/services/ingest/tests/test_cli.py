from __future__ import annotations

import pytest

from ingest.cli import parse_args


def test_parse_args_happy_path() -> None:
    args = parse_args(
        [
            "run",
            "--provider",
            "toast",
            "--site-id",
            "site_123",
            "--start-date",
            "2026-01-01",
            "--end-date",
            "2026-01-02",
        ]
    )
    assert args.provider == "toast"
    assert args.site_id == "site_123"
    assert args.start_date.isoformat() == "2026-01-01"
    assert args.end_date.isoformat() == "2026-01-02"
    assert args.mode == "frequent"


def test_parse_args_supports_mode_flag() -> None:
    args = parse_args(
        [
            "run",
            "--provider",
            "toast",
            "--site-id",
            "site_123",
            "--start-date",
            "2026-01-01",
            "--end-date",
            "2026-01-02",
            "--mode",
            "nightly",
        ]
    )
    assert args.mode == "nightly"


def test_parse_args_rejects_bad_date() -> None:
    with pytest.raises(SystemExit):
        parse_args(
            [
                "run",
                "--provider",
                "toast",
                "--site-id",
                "site_123",
                "--start-date",
                "not-a-date",
                "--end-date",
                "2026-01-02",
            ]
        )


def test_parse_args_rejects_end_before_start() -> None:
    with pytest.raises(SystemExit):
        parse_args(
            [
                "run",
                "--provider",
                "toast",
                "--site-id",
                "site_123",
                "--start-date",
                "2026-01-02",
                "--end-date",
                "2026-01-01",
            ]
        )
