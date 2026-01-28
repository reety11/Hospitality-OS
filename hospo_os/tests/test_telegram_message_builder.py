from __future__ import annotations

from pathlib import Path

from hospo_os.telegram.message_builder import TelegramMessageBuilder, escape_markdown


def test_escape_markdown_special_chars() -> None:
    raw = r"_*[]()~`>#+-=|{}.!\\"
    expected = r"\_\*\[\]\(\)\~\`\>\#\+\-\=\|\{\}\.\!\\\\"
    assert escape_markdown(raw) == expected


def test_prepare_truncates_with_view_more() -> None:
    fixture = Path(__file__).resolve().parent / "fixtures" / "telegram" / "oversized_message.txt"
    text = fixture.read_text()
    builder = TelegramMessageBuilder(
        max_len=500,
        view_more_url="https://hospo-os.local/dashboard",
    )
    prepared = builder.prepare(text)
    assert len(prepared) <= 500
    assert "View more:" in prepared
    assert "truncated" in prepared
