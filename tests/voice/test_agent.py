import json

from app.voice import replies
from app.voice.agent import Agent
from app.voice.llm import LLMError
from tests.voice.conftest import CALLER, IST, Shop
from tests.voice.fake_llm import FakeLLM, call, say

SLOT = {"service_name": "Haircut", "time": "16:00", "barber_name": "Suresh"}


def _agent(shop: Shop, llm: FakeLLM, **kwargs: int) -> Agent:
    return Agent(llm, shop.tools, clock=shop.clock, **kwargs)


def _waiting(shop: Shop) -> list:
    return [b for b in shop.service.get_bookings_by_phone(CALLER) if b.state == "waiting"]


def test_full_booking_flow(shop: Shop) -> None:
    llm = FakeLLM(
        [
            call("check_availability", **SLOT),
            say("സുരേഷ്, ഹെയർകട്ട്, ഇന്ന് വൈകുന്നേരം നാല് മണി. ബുക്ക് ചെയ്യട്ടെ?"),
            call("book_slot", **SLOT),
            say("ബുക്ക് ചെയ്തു."),
        ]
    )
    agent = _agent(shop, llm)
    session, greeting = agent.start_call(caller_phone=CALLER)
    assert greeting == replies.GREETING

    first = agent.handle_turn(session, "നാല് മണിക്ക് സുരേഷിന്റെ അടുത്ത് ഒരു ഹെയർകട്ട്")
    assert [t.name for t in first.tool_calls] == ["check_availability"]
    assert first.tool_calls[0].result["available"] is True
    assert _waiting(shop) == []  # nothing saved before the yes

    second = agent.handle_turn(session, "ആ, ശരി")
    assert second.reply == "ബുക്ക് ചെയ്തു."
    assert second.tool_calls[0].result["booked"] is True
    assert not second.fallback
    [booking] = _waiting(shop)
    assert booking.barber_name == "Suresh"


def test_book_in_same_turn_is_blocked_and_reported_to_llm(shop: Shop) -> None:
    llm = FakeLLM(
        [
            call("check_availability", **SLOT),
            call("book_slot", **SLOT),
            say("ബുക്ക് ചെയ്യട്ടെ?"),
        ]
    )
    agent = _agent(shop, llm)
    session, _ = agent.start_call(caller_phone=CALLER)
    turn = agent.handle_turn(session, "നാല് മണിക്ക് ഹെയർകട്ട്, ബുക്ക് ചെയ്തോ")
    assert turn.tool_calls[1].result["error"] == "not_confirmed"
    assert _waiting(shop) == []


def test_first_llm_error_asks_again_without_a_callback(shop: Shop) -> None:
    agent = _agent(shop, FakeLLM([LLMError("timeout")]))
    session, _ = agent.start_call(caller_phone=CALLER)
    turn = agent.handle_turn(session, "കട തുറന്നോ?")
    assert turn.fallback
    assert turn.reply == replies.SAY_AGAIN
    assert shop.service.list_callbacks() == []


def test_second_failure_in_a_row_creates_the_callback(shop: Shop) -> None:
    agent = _agent(shop, FakeLLM([LLMError("timeout"), RuntimeError("boom")]))
    session, _ = agent.start_call(caller_phone=CALLER)
    assert agent.handle_turn(session, "കട തുറന്നോ?").reply == replies.SAY_AGAIN
    second = agent.handle_turn(session, "കട തുറന്നിട്ടുണ്ടോ?")
    assert second.fallback
    assert second.reply == replies.SYSTEM_TROUBLE
    [callback] = shop.service.list_callbacks()
    assert callback.customer_phone == CALLER


def test_a_working_turn_resets_the_failure_count(shop: Shop) -> None:
    llm = FakeLLM([LLMError("timeout"), say("ആ, തുറന്നിട്ടുണ്ട്."), LLMError("timeout")])
    agent = _agent(shop, llm)
    session, _ = agent.start_call(caller_phone=CALLER)
    assert agent.handle_turn(session, "കട തുറന്നോ?").reply == replies.SAY_AGAIN
    assert agent.handle_turn(session, "കട തുറന്നോ?").reply == "ആ, തുറന്നിട്ടുണ്ട്."
    assert agent.handle_turn(session, "എത്ര പേരുണ്ട്?").reply == replies.SAY_AGAIN
    assert shop.service.list_callbacks() == []


def test_failures_with_hidden_caller_id_create_no_callback(shop: Shop) -> None:
    agent = _agent(shop, FakeLLM([LLMError("down"), LLMError("down")]))
    session, _ = agent.start_call(caller_phone=None)
    assert agent.handle_turn(session, "കട തുറന്നോ?").reply == replies.SAY_AGAIN
    turn = agent.handle_turn(session, "കട തുറന്നോ?")
    assert turn.reply == replies.SYSTEM_TROUBLE_HIDDEN_ID
    assert shop.service.list_callbacks() == []


def test_tool_loop_cap_and_empty_reply_follow_the_two_step_rule(shop: Shop) -> None:
    llm = FakeLLM([call("get_shop_status") for _ in range(3)] + [say("")])
    agent = _agent(shop, llm, max_model_calls=3)
    session, _ = agent.start_call(caller_phone=CALLER)
    first = agent.handle_turn(session, "കട തുറന്നോ?")
    assert first.fallback and len(first.tool_calls) == 3
    assert first.reply == replies.SAY_AGAIN
    assert shop.service.list_callbacks() == []
    second = agent.handle_turn(session, "ഹലോ")
    assert second.reply == replies.SYSTEM_TROUBLE
    assert len(shop.service.list_callbacks()) == 1


def test_caller_asking_for_the_barber_gets_a_callback_at_once(shop: Shop) -> None:
    llm = FakeLLM(
        [call("create_callback", reason="ബാർബറോട് സംസാരിക്കണം"), say(replies.CALLBACK_CREATED)]
    )
    agent = _agent(shop, llm)
    session, _ = agent.start_call(caller_phone=CALLER)
    turn = agent.handle_turn(session, "ചേട്ടനോട് ഒന്ന് സംസാരിക്കണം")
    assert turn.reply == replies.CALLBACK_CREATED
    assert len(shop.service.list_callbacks()) == 1


def test_llm_never_sees_the_phone_number(shop: Shop) -> None:
    llm = FakeLLM(
        [
            call("check_availability", **SLOT),
            say("ബുക്ക് ചെയ്യട്ടെ?"),
            call("book_slot", **SLOT),
            call("get_my_booking"),
            say("ബുക്ക് ചെയ്തു."),
        ]
    )
    agent = _agent(shop, llm)
    session, _ = agent.start_call(caller_phone=CALLER)
    agent.handle_turn(session, "നാല് മണിക്ക് ഹെയർകട്ട്")
    agent.handle_turn(session, "ആ")
    sent = json.dumps(
        [
            [(m.role, m.text, [r.result for r in m.tool_results]) for m in history]
            for history in llm.seen_histories
        ],
        ensure_ascii=False,
    )
    assert CALLER not in sent
    assert all(CALLER not in system for system in llm.seen_systems)


def test_system_prompt_uses_live_shop_data(shop: Shop) -> None:
    llm = FakeLLM([say("തുറന്നിട്ടുണ്ട്.")])
    agent = _agent(shop, llm)
    session, _ = agent.start_call(caller_phone=CALLER)
    agent.handle_turn(session, "കട തുറന്നോ?")
    system = llm.seen_systems[0]
    assert "Suresh" in system and "Anil" in system
    assert "Haircut (30 min)" in system
    assert "11:30" in system
    assert "Sample" not in system  # inactive seed rows are not offered
    assert replies.OUT_OF_SCOPE in system


def test_booking_tomorrow_through_the_agent(shop: Shop) -> None:
    slot = {**SLOT, "date": "2026-12-14"}
    llm = FakeLLM(
        [
            call("check_availability", **slot),
            say("നാളെ തിങ്കളാഴ്ച വൈകുന്നേരം നാല് മണിക്ക് സുരേഷിന്റെ അടുത്ത് ഹെയർകട്ട്, ബുക്ക് ചെയ്യട്ടെ?"),
            call("book_slot", **{**slot, "date": "2026-12-18"}),  # a different day: refused
            call("book_slot", **slot),
            say("ബുക്ക് ആയി. നാളെ നാല് മണിക്ക് വന്നോളൂ."),
        ]
    )
    agent = _agent(shop, llm)
    session, _ = agent.start_call(caller_phone=CALLER)
    assert "2026-12-14 Monday (തിങ്കളാഴ്ച) = tomorrow (നാളെ)" in session.system_prompt

    agent.handle_turn(session, "നാളെ വൈകുന്നേരം നാല് മണിക്ക് സുരേഷിന്റെ അടുത്ത് ഒരു ഹെയർകട്ട്")
    turn = agent.handle_turn(session, "ആ ചെയ്തോ")
    assert turn.tool_calls[0].result["error"] == "not_confirmed"
    assert turn.tool_calls[1].result["booked"] is True
    assert turn.tool_calls[1].result["day"] == "tomorrow"
    [booking] = _waiting(shop)
    assert booking.booked_time.astimezone(IST).date().isoformat() == "2026-12-14"


def test_callback_promise_without_a_callback_is_replaced_by_a_question(shop: Shop) -> None:
    llm = FakeLLM([say(replies.CALLBACK_CREATED)])  # model claims it, no create_callback
    agent = _agent(shop, llm)
    session, _ = agent.start_call(caller_phone=CALLER)
    turn = agent.handle_turn(session, "എന്താണ് നിന്റെ പേര്")
    assert turn.reply == replies.ASK_CALLBACK
    assert not turn.fallback
    assert shop.service.list_callbacks() == []
    assert session.history[-1].text == replies.ASK_CALLBACK  # what the caller really heard


def test_guard_then_yes_creates_the_callback(shop: Shop) -> None:
    llm = FakeLLM(
        [
            say("ശരി, ബാർബർ തിരിച്ചു വിളിക്കും."),
            call("create_callback", reason="ബാർബറോട് സംസാരിക്കണം"),
            say(replies.CALLBACK_CREATED),
        ]
    )
    agent = _agent(shop, llm)
    session, _ = agent.start_call(caller_phone=CALLER)
    assert agent.handle_turn(session, "ചേട്ടനെ കിട്ടുമോ?").reply == replies.ASK_CALLBACK
    second = agent.handle_turn(session, "ആ")
    assert second.reply == replies.CALLBACK_CREATED
    assert len(shop.service.list_callbacks()) == 1


def test_still_unclear_on_the_first_unclear_turn_becomes_a_re_ask(shop: Shop) -> None:
    llm = FakeLLM([say(replies.STILL_UNCLEAR), say(replies.STILL_UNCLEAR)])
    agent = _agent(shop, llm)
    session, _ = agent.start_call(caller_phone=CALLER)
    first = agent.handle_turn(session, "അയ്യോ, അത് എനിക്ക് പറയാൻ പറ്റില്ല")
    assert first.reply == replies.RE_ASK
    assert session.history[-1].text == replies.RE_ASK
    second = agent.handle_turn(session, "ഉം... അത്...")
    assert second.reply == replies.STILL_UNCLEAR  # allowed right after a re-ask


def test_declined_callback_is_never_offered_again(shop: Shop) -> None:
    llm = FakeLLM(
        [
            say(replies.RE_ASK),
            say(replies.STILL_UNCLEAR),
            say(replies.CLOSING),  # caller said no
            say(replies.RE_ASK),
            say(replies.STILL_UNCLEAR),  # would offer again: guard closes instead
        ]
    )
    agent = _agent(shop, llm)
    session, _ = agent.start_call(caller_phone=CALLER)
    replies_heard = [
        agent.handle_turn(session, text).reply
        for text in ("ഹ്മ്മ്...", "അത്...", "വേണ്ട", "ഉം...", "ഹ്മ്മ്...")
    ]
    assert replies_heard == [
        replies.RE_ASK,
        replies.STILL_UNCLEAR,
        replies.CLOSING,
        replies.RE_ASK,
        replies.CLOSING,
    ]
    assert shop.service.list_callbacks() == []


def test_accepted_callback_is_not_marked_declined(shop: Shop) -> None:
    llm = FakeLLM(
        [
            say(replies.RE_ASK),
            say(replies.STILL_UNCLEAR),
            call("create_callback", reason="ബുക്കിംഗ് കാര്യം വ്യക്തമല്ല"),
            say(replies.CALLBACK_CREATED),
        ]
    )
    agent = _agent(shop, llm)
    session, _ = agent.start_call(caller_phone=CALLER)
    for text in ("ഹ്മ്മ്...", "അത്..."):
        agent.handle_turn(session, text)
    assert agent.handle_turn(session, "ആ ശരി").reply == replies.CALLBACK_CREATED
    assert session.ctx.callback_declined is False
    assert len(shop.service.list_callbacks()) == 1


def test_unasked_callback_after_a_re_ask_is_blocked_and_offered(shop: Shop) -> None:
    llm = FakeLLM(
        [
            say(replies.RE_ASK),
            call("create_callback", reason="വ്യക്തമല്ല"),  # nobody asked for it
            say(replies.CALLBACK_CREATED),
            call("create_callback", reason="വ്യക്തമല്ല"),  # after the caller's yes
            say(replies.CALLBACK_CREATED),
        ]
    )
    agent = _agent(shop, llm)
    session, _ = agent.start_call(caller_phone=CALLER)
    agent.handle_turn(session, "ഉം... അത്...")
    blocked = agent.handle_turn(session, "ഹ്മ്മ്...")
    assert blocked.reply == replies.STILL_UNCLEAR
    assert blocked.tool_calls[0].result == {"error": "offer_callback_first"}
    assert shop.service.list_callbacks() == []
    assert session.history[-1].text == replies.STILL_UNCLEAR
    yes = agent.handle_turn(session, "ആ")
    assert yes.reply == replies.CALLBACK_CREATED
    assert len(shop.service.list_callbacks()) == 1


def test_callback_asked_for_after_a_re_ask_is_created(shop: Shop) -> None:
    llm = FakeLLM(
        [
            say(replies.RE_ASK),
            call("create_callback", reason="ബാർബർ വിളിക്കണം"),
            say(replies.CALLBACK_CREATED),
        ]
    )
    agent = _agent(shop, llm)
    session, _ = agent.start_call(caller_phone=CALLER)
    agent.handle_turn(session, "ഉം...")
    turn = agent.handle_turn(session, "ബാർബറോട് എന്നെ ഒന്ന് വിളിക്കാൻ പറ")
    assert turn.reply == replies.CALLBACK_CREATED
    assert len(shop.service.list_callbacks()) == 1


def test_own_question_counts_as_the_re_ask(shop: Shop) -> None:
    llm = FakeLLM([say("എത്ര മണിക്കാ വരാൻ പറ്റുക?"), say(replies.STILL_UNCLEAR)])
    agent = _agent(shop, llm)
    session, _ = agent.start_call(caller_phone=CALLER)
    agent.handle_turn(session, "ഉച്ച കഴിഞ്ഞ് എപ്പോഴെങ്കിലും ഒന്ന് മുടി വെട്ടണം")
    assert session.ctx.last_turn_asked is True
    second = agent.handle_turn(session, "അറിയില്ല")
    assert second.reply == replies.STILL_UNCLEAR  # not swapped back to a re-ask


def test_who_am_i_is_not_a_re_ask(shop: Shop) -> None:
    llm = FakeLLM([say(replies.WHO_AM_I), say(replies.STILL_UNCLEAR)])
    agent = _agent(shop, llm)
    session, _ = agent.start_call(caller_phone=CALLER)
    agent.handle_turn(session, "നിങ്ങൾ ആരാണ്?")
    assert session.ctx.last_turn_asked is False
    assert agent.handle_turn(session, "ഉം...").reply == replies.RE_ASK


def test_read_back_with_a_tool_is_not_a_re_ask(shop: Shop) -> None:
    llm = FakeLLM(
        [
            call("check_availability", **SLOT),
            say("ഇന്ന് നാല് മണിക്ക് സുരേഷിന്റെ അടുത്ത് ഹെയർകട്ട്, ബുക്ക് ചെയ്യട്ടെ?"),
        ]
    )
    agent = _agent(shop, llm)
    session, _ = agent.start_call(caller_phone=CALLER)
    agent.handle_turn(session, "നാല് മണിക്ക് സുരേഷിന്റെ അടുത്ത് ഹെയർകട്ട്")
    assert session.ctx.last_turn_asked is False


def test_stop_before_the_write_books_nothing_and_keeps_the_read_back_valid(shop: Shop) -> None:
    llm = FakeLLM(
        [
            call("check_availability", **SLOT),
            say("ബുക്ക് ചെയ്യട്ടെ?"),
            call("book_slot", **SLOT),
            call("book_slot", **SLOT),
            say("ബുക്ക് ആയി."),
        ]
    )
    agent = _agent(shop, llm)
    session, _ = agent.start_call(caller_phone=CALLER)
    agent.handle_turn(session, "നാല് മണിക്ക് ഹെയർകട്ട്")
    checks = iter([False, True, True])
    stopped = agent.handle_turn(session, "ശരി", should_stop=lambda: next(checks))
    assert stopped.stopped and stopped.reply == ""
    assert stopped.tool_calls[0].result == {"error": "caller_interrupted"}
    assert _waiting(shop) == []
    # The read-back was heard in full, so the rest of the yes may still confirm it.
    agent.handle_turn(session, "ചെയ്തോ")
    assert len(_waiting(shop)) == 1


def test_unheard_cancel_read_back_cannot_be_confirmed(shop: Shop) -> None:
    llm = FakeLLM(
        [
            call("check_availability", **SLOT),
            say("ബുക്ക് ചെയ്യട്ടെ?"),
            call("book_slot", **SLOT),
            say("ബുക്ക് ആയി."),
            call("get_my_booking"),
            say("ക്യാൻസൽ ചെയ്യട്ടെ?"),
            call("cancel_my_booking"),
            say("ക്യാൻസൽ ചെയ്യട്ടെ?"),
        ]
    )
    agent = _agent(shop, llm)
    session, _ = agent.start_call(caller_phone=CALLER)
    for text in ("നാലിന് ഹെയർകട്ട്", "ശരി", "ക്യാൻസൽ ചെയ്യണം"):
        agent.handle_turn(session, text)
    agent.reply_not_heard(session)
    turn = agent.handle_turn(session, "ശരി")
    assert turn.tool_calls[0].result["error"] == "not_confirmed"
    assert len(_waiting(shop)) == 1


def test_no_new_model_call_after_the_time_limit(shop: Shop) -> None:
    llm = FakeLLM([say("ആ")])
    agent = _agent(shop, llm)
    session, _ = agent.start_call(caller_phone=CALLER)
    turn = agent.handle_turn(session, "ഹലോ", max_seconds=-1)
    assert turn.fallback and not turn.end_call and llm.seen_histories == []


def test_llm_and_speech_failures_count_together(shop: Shop) -> None:
    agent = _agent(shop, FakeLLM([LLMError("x")]))
    session, _ = agent.start_call(caller_phone=CALLER)
    assert not agent.handle_turn(session, "ഹലോ").end_call
    second = agent.speech_failed(session)
    assert second.end_call and second.reply == replies.SYSTEM_TROUBLE
