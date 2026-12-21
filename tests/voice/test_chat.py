from datetime import datetime

from app.voice.agent import AgentTurn, ToolCallRecord
from app.voice.chat import transcript_header, transcript_turn


def test_header_masks_the_caller_number() -> None:
    header = transcript_header(
        "abc123", "+910000000001", "എന്താണ് വേണ്ടത്?", datetime(2026, 12, 21, 10, 5)
    )
    assert "+910000000001" not in header
    assert "0001" in header  # last 4 digits only
    assert "2026-12-21 10:05" in header
    assert "**AI:** എന്താണ് വേണ്ടത്?" in header


def test_header_for_hidden_caller() -> None:
    assert "Caller ID: hidden" in transcript_header("abc", None, "x", datetime(2026, 12, 21))


def test_turn_keeps_malayalam_and_shows_tools_and_time() -> None:
    turn = AgentTurn(
        reply="തുറന്നിട്ടുണ്ട്.",
        tool_calls=[ToolCallRecord("get_shop_status", {}, {"state": "open"}, 12.0)],
        llm_latency_ms=[900.0, 800.0],
    )
    text = transcript_turn("കട തുറന്നോ?", turn)
    assert "**You:** കട തുറന്നോ?" in text
    assert '`get_shop_status` `{}` → `{"state": "open"}` (12 ms)' in text
    assert "llm 900, 800 ms, total 1712 ms" in text
    assert "**AI:** തുറന്നിട്ടുണ്ട്." in text
    assert "FALLBACK" not in text


def test_turn_marks_fallback() -> None:
    turn = AgentTurn(reply="x", tool_calls=[], llm_latency_ms=[], fallback=True)
    assert "**FALLBACK**" in transcript_turn("y", turn)
