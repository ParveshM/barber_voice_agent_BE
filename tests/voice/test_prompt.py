import re
from datetime import UTC, datetime

from app.queue.schemas import BarberDTO, ServiceDTO, ShopSettingsDTO
from app.voice import replies
from app.voice.prompt import (
    _RULES,
    AVOIDED_WORDS,
    WORD_PAIRS,
    build_calendar,
    build_system_prompt,
)
from tests.voice.conftest import IST


def _settings(**overrides: object) -> ShopSettingsDTO:
    base: dict[str, object] = {
        "timezone": "Asia/Kolkata",
        "open_time": "09:00",
        "close_time": "21:00",
        "lunch_start": "13:00",
        "lunch_end": "14:00",
        "weekly_off_day": 1,  # Tuesday
        "late_grace_minutes": 15,
        "max_booking_days_ahead": 7,
        "updated_at": datetime(2026, 12, 13, tzinfo=UTC),
    }
    base.update(overrides)
    return ShopSettingsDTO(**base)  # type: ignore[arg-type]


NOW = datetime(2026, 12, 13, 11, 30, tzinfo=IST)  # Sunday


def _prompt(**overrides: object) -> str:
    return build_system_prompt(
        now_local=NOW,
        settings=_settings(**overrides),
        barbers=[BarberDTO(id=1, name="Suresh", status="open", active=True)],
        services=[
            ServiceDTO(id=1, name="Haircut", duration_minutes=30, price_inr=150, active=True)
        ],
    )


def test_calendar_lists_today_plus_max_days_with_malayalam_weekdays() -> None:
    lines = build_calendar(NOW, _settings()).splitlines()
    assert len(lines) == 8
    assert lines[0] == "- 2026-12-13 Sunday (ഞായറാഴ്ച) = today (ഇന്ന്)"
    assert lines[1] == "- 2026-12-14 Monday (തിങ്കളാഴ്ച) = tomorrow (നാളെ)"
    assert lines[2] == (
        "- 2026-12-15 Tuesday (ചൊവ്വാഴ്ച) = day after tomorrow (മറ്റന്നാൾ); shop closed (weekly off)"
    )
    assert lines[5] == "- 2026-12-18 Friday (വെള്ളിയാഴ്ച)"
    assert lines[-1].startswith("- 2026-12-20 Sunday")


def test_calendar_length_follows_the_setting() -> None:
    assert len(build_calendar(NOW, _settings(max_booking_days_ahead=2)).splitlines()) == 3
    prompt = _prompt(max_booking_days_ahead=2)
    assert "2026-12-16" not in prompt
    assert "അടുത്ത 2 ദിവസത്തിനുള്ളിൽ" in prompt
    assert replies.too_far_ahead(0) == "അയ്യോ, ഇന്നത്തേക്കേ ബുക്ക് ചെയ്യാൻ പറ്റൂ. ഇന്ന് മതിയോ?"


def test_prompt_has_tone_rules_word_list_and_no_anything_else() -> None:
    prompt = _prompt()
    assert "Never end a reply with" in prompt
    for spoken, bookish in WORD_PAIRS:
        assert f"say {spoken}, not {bookish}" in prompt
    assert "Today only" not in prompt
    assert "പതിനെട്ടാം തീയതി" in prompt  # day-of-month words map via the calendar


def test_fixed_replies_use_spoken_words_and_never_ask_anything_else() -> None:
    texts = [
        value for name, value in vars(replies).items() if name.isupper() and isinstance(value, str)
    ] + list(replies.fixed_replies(7).values())
    for text in texts:
        for word in AVOIDED_WORDS:
            assert word not in text, (word, text)
        assert "വേറെ എന്തെങ്കിലും" not in text
        assert "ക്യൂ" not in text  # say only what the caller needs
        assert not re.search(r"[A-Za-z]", text.replace("AI", "")), text


def test_only_the_still_unclear_reply_offers_a_callback() -> None:
    offering = [
        situation
        for situation, text in replies.fixed_replies(7).items()
        if "തിരിച്ചു വിളിക്കാൻ പറയട്ടെ" in text
    ]
    assert offering == ["Still unclear for the second turn in a row (offers a callback)"]
    prompt = _prompt()
    assert "Never offer a callback in any other situation." in prompt
    assert replies.SAY_AGAIN not in prompt  # pipeline-only replies stay out of the prompt
    assert replies.SYSTEM_TROUBLE not in prompt


def test_prompt_re_asks_first_and_answers_who_am_i() -> None:
    prompt = _prompt()
    assert "Only if the next turn is still not understood" in prompt
    assert replies.WHO_AM_I in prompt
    assert "Never say the barber will" in prompt
    for text in (replies.WHO_AM_I, replies.ASK_CALLBACK):
        assert "ക്യൂ" not in text
        assert not any(word in text for word in AVOIDED_WORDS)


def test_prompt_handles_small_talk_and_a_declined_callback() -> None:
    prompt = _prompt()
    assert "സുഖം തന്നെ. എന്താ വേണ്ടത്?" in prompt
    assert 'never "unclear"' in prompt
    assert "If the caller says no" in prompt


def test_prompt_escalates_after_own_question_and_keeps_named_barbers() -> None:
    prompt = " ".join(_prompt().split())
    assert "If you asked the caller a question" in prompt
    assert "never create_callback" in prompt
    assert "even if the name is not in the list" in prompt


def test_prompt_lets_the_agent_name_services_but_not_prices() -> None:
    assert "One exception: which services and barbers the shop has" in _RULES
    assert "without minutes or prices" in _RULES


def test_plus_in_a_service_name_is_spoken_as_together() -> None:
    assert replies.speakable("ഷേവ്, ഹെയർകട്ട് + ഷേവ് ഉണ്ട്.") == "ഷേവ്, ഹെയർകട്ടും ഷേവും ഒരുമിച്ച് ഉണ്ട്."
    assert "+" not in replies.speakable("കളർ + ഷേവ്")
    assert replies.speakable(replies.PRIVACY_NOTICE) == replies.PRIVACY_NOTICE
