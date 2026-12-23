"""Every eval case file loads and refers only to things that exist."""

from evals.cases import FIXED_REPLY_NAMES, HIDDEN, TOOL_NAMES, load_cases, select_cases
from evals.shop import FAKE_BARBERS, FAKE_SERVICES

SERVICES = {name for name, _, _ in FAKE_SERVICES}
BARBERS = set(FAKE_BARBERS) | {"anyone"}
INTENTS = {
    "status",
    "wait_time",
    "book",
    "cancel",
    "my_booking",
    "talk_to_barber",
    "services",
    "out_of_scope",
}


def test_cases_load_and_cover_every_intent() -> None:
    cases = load_cases()
    assert len(cases) >= 30
    assert {c.id.split("-")[0] for c in cases} == {"SS", "WT", "BK", "CN", "MB", "TB", "SV", "OS"}
    assert {c.intent for c in cases} == INTENTS


def test_cases_refer_to_known_tools_replies_barbers_and_services() -> None:
    for case in load_cases():
        tools = set(case.must_not.tools)
        for turn in case.turns:
            tools |= set(turn.tools or []) | set(turn.allow) | set(turn.results)
            replies = ([turn.reply_fixed] if turn.reply_fixed else []) + turn.reply_not_fixed
            assert set(replies) <= FIXED_REPLY_NAMES, case.id
        assert tools <= TOOL_NAMES, case.id
        setup = case.setup
        assert set(setup.barber_status) <= BARBERS, case.id
        assert {x.barber for x in setup.leave} <= BARBERS, case.id
        for item in [*setup.bookings, *setup.walk_ins, *(case.final_bookings or [])]:
            assert item.barber in BARBERS, case.id
            assert item.service in SERVICES, case.id


def test_cases_use_only_fake_numbers() -> None:
    for case in load_cases():
        assert case.caller == HIDDEN or case.caller.startswith("+9100000000"), case.id
        for booking in case.setup.bookings:
            assert booking.caller.startswith("+9100000000"), case.id


def test_select_by_id_and_prefix() -> None:
    cases = load_cases()
    assert [c.id for c in select_cases(cases, "BK-1")] == ["BK-1"]
    assert {c.id for c in select_cases(cases, "MB,TB-1")} == {
        "MB-1",
        "MB-2",
        "MB-3",
        "MB-4",
        "TB-1",
    }
