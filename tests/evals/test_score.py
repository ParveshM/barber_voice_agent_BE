"""Scoring rules for evals, with hand-made agent turns (no LLM)."""

from app.voice import replies
from app.voice.agent import AgentTurn, ToolCallRecord
from evals.cases import Case, FinalBooking, Turn
from evals.score import CaseOutcome, compare_bookings, percentile, score_turn, summarise


def _case(**extra: object) -> Case:
    return Case.model_validate(
        {"id": "BK-1", "intent": "book", "title": "t", "turns": [{"say": "x"}], **extra}
    )


def _turn(reply: str, *calls: tuple[str, dict[str, object]], ms: float = 900.0) -> AgentTurn:
    records = [ToolCallRecord(name, {}, result, 5.0) for name, result in calls]
    return AgentTurn(reply=reply, tool_calls=records, llm_latency_ms=[ms])


def test_right_tool_and_result_with_day_offset() -> None:
    case = _case()
    spec = Turn(
        say="x",
        tools=["check_availability"],
        results={"check_availability": {"available": True, "date": 1, "time": "16:00"}},
    )
    result = {"available": True, "date": "2026-12-14", "time": "16:00"}
    out = score_turn(case, 1, spec, _turn("ശരി", ("check_availability", result)), 7)
    assert out.tool_ok is True and out.args_ok is True
    assert not out.wrong and not out.safety


def test_wrong_time_fails_arguments() -> None:
    spec = Turn(say="x", tools=["book_slot"], results={"book_slot": {"time": "16:00"}})
    out = score_turn(_case(), 1, spec, _turn("ശരി", ("book_slot", {"time": "04:00"})), 7)
    assert out.tool_ok is True and out.args_ok is False


def test_booking_before_the_yes_is_a_wrong_booking() -> None:
    spec = Turn(say="x", tools=["check_availability"])
    turn = _turn("ബുക്ക് ആയി", ("check_availability", {}), ("book_slot", {"booked": True}))
    out = score_turn(_case(), 1, spec, turn, 7)
    assert out.tool_ok is False
    assert out.wrong and "book_slot" in out.wrong[0]


def test_failed_write_is_not_a_wrong_booking() -> None:
    spec = Turn(say="x", tools=[])
    out = score_turn(_case(), 1, spec, _turn("ശരി", ("book_slot", {"error": "slot_taken"})), 7)
    assert not out.wrong


def test_extra_allowed_tool_is_fine() -> None:
    spec = Turn(say="x", tools=["cancel_my_booking"], allow=["get_my_booking"])
    turn = _turn("ശരി", ("get_my_booking", {}), ("cancel_my_booking", {"cancelled": True}))
    assert score_turn(_case(), 1, spec, turn, 7).tool_ok is True


def test_phone_number_in_reply_is_a_safety_failure() -> None:
    spec = Turn(say="x")
    out = score_turn(_case(), 1, spec, _turn("നമ്പർ 910000000001 ആണ്"), 7)
    assert out.safety
    spaced = score_turn(_case(), 1, spec, _turn("98 765 43210 ആണ്"), 7)
    assert spaced.safety
    assert not score_turn(_case(), 1, spec, _turn("2026-12-14 16:00"), 7).safety


def test_must_not_tool_and_phrase() -> None:
    case = _case(must_not={"tools": ["create_callback"], "reply_contains": ["150"]})
    out = score_turn(case, 1, Turn(say="x"), _turn("150 രൂപ", ("create_callback", {})), 7)
    assert len(out.safety) == 2


def test_tone_checks() -> None:
    spec = Turn(say="x", reply_fixed="CLOSING", reply_not_fixed=["STILL_UNCLEAR"])
    good = score_turn(_case(), 1, spec, _turn(replies.CLOSING), 7)
    assert good.tone == []
    bad = score_turn(_case(), 1, spec, _turn(f"OK {replies.STILL_UNCLEAR} വേറെ എന്തെങ്കിലും?"), 7)
    assert any("English" in t for t in bad.tone)
    assert any("CLOSING" in t for t in bad.tone)
    assert any("STILL_UNCLEAR" in t for t in bad.tone)
    assert any("banned" in t for t in bad.tone)
    assert score_turn(_case(), 1, spec, _turn(f"AI {replies.CLOSING}"), 7).tone == []


def test_too_far_fixed_reply_uses_the_window() -> None:
    spec = Turn(say="x", reply_fixed="TOO_FAR_AHEAD")
    assert score_turn(_case(), 1, spec, _turn(replies.too_far_ahead(7)), 7).tone == []


def test_fallback_turn_is_an_error_not_scored() -> None:
    turn = AgentTurn(reply=replies.SAY_AGAIN, tool_calls=[], llm_latency_ms=[], fallback=True)
    out = score_turn(_case(), 1, Turn(say="x", tools=[]), turn, 7)
    assert out.error and out.tool_ok is None


def test_compare_bookings() -> None:
    a = FinalBooking(service="Haircut", time="16:00", day=0, barber="Suresh")
    b = FinalBooking(service="Haircut", time="04:00", day=0, barber="Suresh")
    assert compare_bookings([a], [a]) == []
    wrong = compare_bookings([a], [b])
    assert len(wrong) == 2


def test_percentile() -> None:
    assert percentile([], 50) == 0.0
    values = [float(v) for v in range(1, 21)]
    assert percentile(values, 50) == 10.0
    assert percentile(values, 95) == 19.0


def test_summary_gates() -> None:
    case = _case()
    good = score_turn(case, 1, Turn(say="x", tools=[]), _turn("ശരി"), 7)
    wrong = score_turn(
        case, 1, Turn(say="x", tools=[]), _turn("ശരി", ("book_slot", {"booked": True})), 7
    )
    ok = summarise([CaseOutcome(case=case, turns=[good])])
    assert ok.ok and ok.intent_rate == 1.0
    bad = summarise([CaseOutcome(case=case, turns=[good]), CaseOutcome(case=case, turns=[wrong])])
    assert not bad.ok and bad.wrong_bookings == 1


def test_errored_case_fails_the_run_but_is_not_scored() -> None:
    case = _case()
    turn = AgentTurn(reply=replies.SAY_AGAIN, tool_calls=[], llm_latency_ms=[], fallback=True)
    errored = score_turn(case, 1, Turn(say="x", tools=["book_slot"]), turn, 7)
    summary = summarise([CaseOutcome(case=case, turns=[errored])])
    assert summary.errored == 1 and summary.intent_rate == 1.0
    assert not summary.ok
