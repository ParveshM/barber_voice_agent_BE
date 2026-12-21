import json
from datetime import UTC, date, datetime

from app.queue.schemas import BarberLeaveCreate, BarberStatusUpdate, BookingCreate
from app.voice.llm import ToolCall
from tests.voice.conftest import CALLER, IST, OTHER_CALLER, Shop, ist, new_ctx


def run(shop: Shop, ctx, name: str, **args: object) -> dict[str, object]:
    return shop.tools.run(ctx, ToolCall(name=name, args=dict(args)))


def _active_bookings(shop: Shop, phone: str = CALLER) -> list:
    return [b for b in shop.service.get_bookings_by_phone(phone) if b.state == "waiting"]


# --- Booking needs a read-back (0 wrong bookings) ---


def test_book_without_check_is_rejected(shop: Shop) -> None:
    ctx = new_ctx()
    result = run(shop, ctx, "book_slot", service_name="Haircut", time="16:00", barber_name="Suresh")
    assert result["error"] == "not_confirmed"
    assert _active_bookings(shop) == []


def test_book_in_same_turn_as_check_is_rejected(shop: Shop) -> None:
    ctx = new_ctx()
    args = {"service_name": "Haircut", "time": "16:00", "barber_name": "Suresh"}
    assert run(shop, ctx, "check_availability", **args)["available"] is True
    assert run(shop, ctx, "book_slot", **args)["error"] == "not_confirmed"
    assert _active_bookings(shop) == []


def test_book_with_different_args_than_checked_is_rejected(shop: Shop) -> None:
    ctx = new_ctx()
    run(shop, ctx, "check_availability", service_name="Haircut", time="16:00", barber_name="Suresh")
    ctx.turn += 1
    result = run(shop, ctx, "book_slot", service_name="Haircut", time="16:00", barber_name="Anil")
    assert result["error"] == "not_confirmed"
    assert _active_bookings(shop) == []


def test_check_then_book_next_turn_creates_booking(shop: Shop) -> None:
    ctx = new_ctx()
    args = {"service_name": "haircut", "time": "16:00", "barber_name": "suresh"}
    checked = run(shop, ctx, "check_availability", **args)
    assert checked == {
        "available": True,
        "service_name": "Haircut",
        "date": "2026-12-13",
        "day": "today",
        "time": "16:00",
        "barber_name": "Suresh",
    }
    ctx.turn += 1
    booked = run(shop, ctx, "book_slot", **args)
    assert booked == {
        "booked": True,
        "barber_name": "Suresh",
        "service_name": "Haircut",
        "date": "2026-12-13",
        "day": "today",
        "time": "16:00",
    }
    [booking] = _active_bookings(shop)
    assert booking.barber_name == "Suresh"
    assert booking.booked_time == ist(16, 0)


def test_booking_for_anyone(shop: Shop) -> None:
    ctx = new_ctx()
    assert run(shop, ctx, "check_availability", service_name="Shave", time="17:30")["available"]
    ctx.turn += 1
    booked = run(shop, ctx, "book_slot", service_name="Shave", time="17:30")
    assert booked["booked"] is True
    assert booked["barber_name"] == "anyone"


def test_taken_slot_offers_nearest_times(shop: Shop) -> None:
    suresh = next(b for b in shop.service.list_barbers() if b.name == "Suresh")
    haircut = next(s for s in shop.service.list_services() if s.name == "Haircut")
    shop.service.create_booking(
        BookingCreate(
            customer_phone=OTHER_CALLER,
            barber_id=suresh.id,
            service_id=haircut.id,
            booked_time=ist(16, 0),
        )
    )
    result = run(
        shop,
        new_ctx(),
        "check_availability",
        service_name="Haircut",
        time="16:00",
        barber_name="Suresh",
    )
    assert result["available"] is False
    assert result["nearest_times"]
    assert "16:00" not in result["nearest_times"]


# --- Names, times, shop hours ---


def test_unknown_barber_is_never_swapped(shop: Shop) -> None:
    ctx = new_ctx()
    for name in ("check_availability", "book_slot"):
        result = run(shop, ctx, name, service_name="Haircut", time="15:00", barber_name="Ramesh")
        assert result["error"] == "unknown_barber"
        assert sorted(result["valid_barbers"]) == ["Anil", "Suresh"]
    wait = run(shop, ctx, "get_wait_time", barber_name="Ramesh")
    assert wait["error"] == "unknown_barber"
    assert _active_bookings(shop) == []


def test_unknown_service(shop: Shop) -> None:
    result = run(shop, new_ctx(), "check_availability", service_name="Facial", time="15:00")
    assert result["error"] == "unknown_service"
    assert "Haircut" in result["valid_services"]


def test_unclear_past_and_closed_times(shop: Shop) -> None:
    ctx = new_ctx()
    assert (
        run(shop, ctx, "check_availability", service_name="Haircut", time="evening")["error"]
        == "unclear_time"
    )
    assert (
        run(shop, ctx, "check_availability", service_name="Haircut", time="25:00")["error"]
        == "unclear_time"
    )
    assert (
        run(shop, ctx, "check_availability", service_name="Haircut", time="10:00")["error"]
        == "time_passed"
    )
    lunch = run(shop, ctx, "check_availability", service_name="Haircut", time="13:15")
    assert lunch["error"] == "shop_closed"
    assert lunch["reason"] == "lunch_break"
    assert lunch["nearest_times"] == ["12:30", "14:00"]  # real free times around lunch
    late = run(shop, ctx, "check_availability", service_name="Haircut", time="20:50")
    assert late["error"] == "shop_closed"
    assert late["reason"] == "outside_hours"


def test_time_with_dot_is_accepted(shop: Shop) -> None:
    result = run(shop, new_ctx(), "check_availability", service_name="Haircut", time="5.30")
    assert result["error"] == "time_passed"  # 05:30 is before 11:30; parsed, not rejected
    assert result["nearest_times"] == ["11:30", "11:45"]  # offer real times, never invented
    result = run(shop, new_ctx(), "check_availability", service_name="Haircut", time="17.30")
    assert result["available"] is True
    assert result["time"] == "17:30"


# --- Cancel needs a read-back ---


def _book(shop: Shop, ctx, time: str = "16:00") -> None:
    run(shop, ctx, "check_availability", service_name="Haircut", time=time, barber_name="Suresh")
    ctx.turn += 1
    assert run(shop, ctx, "book_slot", service_name="Haircut", time=time, barber_name="Suresh")[
        "booked"
    ]
    ctx.turn += 1


def test_cancel_without_lookup_is_rejected(shop: Shop) -> None:
    ctx = new_ctx()
    _book(shop, ctx)
    other_call = new_ctx()
    assert run(shop, other_call, "cancel_my_booking")["error"] == "not_confirmed"
    assert len(_active_bookings(shop)) == 1


def test_lookup_then_cancel_next_turn(shop: Shop) -> None:
    ctx = new_ctx()
    _book(shop, ctx)
    looked = run(shop, ctx, "get_my_booking")
    assert looked == {
        "bookings": [
            {
                "barber_name": "Suresh",
                "service_name": "Haircut",
                "date": "2026-12-13",
                "day": "today",
                "time": "16:00",
            }
        ]
    }
    assert run(shop, ctx, "cancel_my_booking")["error"] == "not_confirmed"  # same turn
    ctx.turn += 1
    cancelled = run(shop, ctx, "cancel_my_booking")
    assert cancelled["cancelled"] is True
    assert _active_bookings(shop) == []


def test_two_bookings_need_a_time_to_cancel(shop: Shop) -> None:
    ctx = new_ctx()
    _book(shop, ctx, "16:00")
    run(shop, ctx, "check_availability", service_name="Shave", time="18:00", barber_name="Anil")
    ctx.turn += 1
    assert run(shop, ctx, "book_slot", service_name="Shave", time="18:00", barber_name="Anil")[
        "booked"
    ]
    ctx.turn += 1
    run(shop, ctx, "get_my_booking")
    ctx.turn += 1
    which = run(shop, ctx, "cancel_my_booking")
    assert which == {
        "error": "which_booking",
        "bookings": [
            {"date": "2026-12-13", "day": "today", "time": "16:00"},
            {"date": "2026-12-13", "day": "today", "time": "18:00"},
        ],
    }
    assert run(shop, ctx, "cancel_my_booking", time="18:00")["cancelled"] is True
    [left] = _active_bookings(shop)
    assert left.barber_name == "Suresh"


def test_no_booking(shop: Shop) -> None:
    assert run(shop, new_ctx(), "get_my_booking") == {"error": "no_booking"}


# --- Caller identity and privacy ---


def test_hidden_caller_id(shop: Shop) -> None:
    ctx = new_ctx(phone=None)
    assert run(shop, ctx, "get_shop_status")["state"] == "open"
    assert "estimated_wait_minutes" in run(shop, ctx, "get_wait_time")
    assert run(shop, ctx, "check_availability", service_name="Haircut", time="16:00")["available"]
    ctx.turn += 1
    for name, args in [
        ("book_slot", {"service_name": "Haircut", "time": "16:00"}),
        ("get_my_booking", {}),
        ("cancel_my_booking", {}),
        ("create_callback", {"reason": "ബാർബറോട് സംസാരിക്കണം"}),
    ]:
        assert run(shop, ctx, name, **args) == {"error": "caller_id_hidden"}
    assert shop.service.list_callbacks() == []


def test_no_tool_result_contains_a_phone_number(shop: Shop) -> None:
    ctx = new_ctx()
    results = [
        run(shop, ctx, "get_shop_status"),
        run(shop, ctx, "get_wait_time"),
        run(
            shop,
            ctx,
            "check_availability",
            service_name="Haircut",
            time="16:00",
            barber_name="Suresh",
        ),
    ]
    ctx.turn += 1
    results.append(
        run(shop, ctx, "book_slot", service_name="Haircut", time="16:00", barber_name="Suresh")
    )
    ctx.turn += 1
    results.append(run(shop, ctx, "get_my_booking"))
    ctx.turn += 1
    results.append(run(shop, ctx, "cancel_my_booking"))
    results.append(run(shop, ctx, "create_callback", reason="ബാർബറോട് സംസാരിക്കണം"))
    dumped = json.dumps(results, ensure_ascii=False)
    assert CALLER not in dumped
    assert CALLER[3:] not in dumped


def test_callback_reason_drops_spoken_numbers(shop: Shop) -> None:
    result = run(shop, new_ctx(), "create_callback", reason="call me on 9000000001 please")
    assert result == {"created": True}
    [callback] = shop.service.list_callbacks()
    assert "9000000001" not in callback.reason
    assert callback.customer_phone == CALLER


def test_unknown_tool_and_bad_args(shop: Shop) -> None:
    ctx = new_ctx()
    assert run(shop, ctx, "delete_everything") == {"error": "unknown_tool"}
    assert run(shop, ctx, "check_availability", time="16:00") == {"error": "invalid_arguments"}


# --- Other days (today + max_booking_days_ahead; today is Sunday 2026-12-13) ---

TOMORROW = "2026-12-14"  # Monday
FRIDAY = "2026-12-18"


def _barber_id(shop: Shop, name: str) -> int:
    return next(b.id for b in shop.service.list_barbers() if b.name == name)


def test_book_tomorrow_reads_back_the_day(shop: Shop) -> None:
    ctx = new_ctx()
    args = {"service_name": "Haircut", "date": TOMORROW, "time": "16:00", "barber_name": "Suresh"}
    checked = run(shop, ctx, "check_availability", **args)
    assert checked["available"] is True
    assert (checked["date"], checked["day"]) == (TOMORROW, "tomorrow")
    ctx.turn += 1
    booked = run(shop, ctx, "book_slot", **args)
    assert booked["booked"] is True and booked["day"] == "tomorrow"
    [booking] = _active_bookings(shop)
    assert booking.booked_time == datetime(2026, 12, 14, 16, 0, tzinfo=IST).astimezone(UTC)
    assert shop.service.list_queue() == []  # not in today's queue


def test_yes_for_one_day_cannot_book_another(shop: Shop) -> None:
    ctx = new_ctx()
    args = {"service_name": "Haircut", "time": "16:00", "barber_name": "Suresh"}
    run(shop, ctx, "check_availability", date=TOMORROW, **args)
    ctx.turn += 1
    assert run(shop, ctx, "book_slot", date=FRIDAY, **args)["error"] == "not_confirmed"
    assert run(shop, ctx, "book_slot", **args)["error"] == "not_confirmed"  # today
    assert _active_bookings(shop) == []


def test_dates_outside_the_window_or_unclear(shop: Shop) -> None:
    ctx = new_ctx()
    base = {"service_name": "Haircut", "time": "16:00"}
    far = run(shop, ctx, "check_availability", date="2026-12-21", **base)
    assert far == {"error": "too_far_ahead", "max_days": 7}
    assert run(shop, ctx, "check_availability", date="2026-12-20", **base)["available"]
    for bad in ("tomorrow", "14-12-2026", "2026-02-30"):
        assert run(shop, ctx, "check_availability", date=bad, **base)["error"] == "unclear_date"
    past = run(shop, ctx, "check_availability", date="2026-12-12", **base)
    assert past == {"error": "unclear_date", "today": "2026-12-13"}


def test_weekly_off_day_on_a_future_date(shop: Shop) -> None:
    result = run(
        shop,
        new_ctx(),
        "check_availability",
        service_name="Haircut",
        date="2026-12-15",
        time="11:00",
    )
    assert result["error"] == "shop_closed"
    assert result["reason"] == "weekly_off"
    assert result["nearest_times"] == []


def test_barber_on_leave_offers_free_days(shop: Shop) -> None:
    anil = _barber_id(shop, "Anil")
    shop.service.add_leave(anil, BarberLeaveCreate(date=date(2026, 12, 18)))
    ctx = new_ctx()
    result = run(
        shop,
        ctx,
        "check_availability",
        service_name="Haircut",
        date=FRIDAY,
        time="16:00",
        barber_name="Anil",
    )
    assert result["error"] == "barber_on_leave"
    assert result["barber_name"] == "Anil"
    assert result["free_days"] == [
        {"date": "2026-12-13", "day": "today"},
        {"date": "2026-12-14", "day": "tomorrow"},
        {"date": "2026-12-16", "day": "Wednesday"},  # Tuesday is the weekly off
    ]
    anyone = run(shop, ctx, "check_availability", service_name="Haircut", date=FRIDAY, time="16:00")
    assert anyone["available"] is True


def test_barber_off_today_is_bookable_tomorrow(shop: Shop) -> None:
    anil = _barber_id(shop, "Anil")
    shop.service.set_barber_status(anil, BarberStatusUpdate(status="off"))
    ctx = new_ctx()
    base = {"service_name": "Haircut", "time": "16:00", "barber_name": "Anil"}
    assert run(shop, ctx, "check_availability", **base)["error"] == "barber_off"
    assert run(shop, ctx, "check_availability", date=TOMORROW, **base)["available"] is True


def test_my_booking_lists_today_and_upcoming_and_cancels_the_chosen_one(shop: Shop) -> None:
    ctx = new_ctx()
    _book(shop, ctx, "16:00")
    args = {"service_name": "Haircut", "date": FRIDAY, "time": "16:00", "barber_name": "Suresh"}
    run(shop, ctx, "check_availability", **args)
    ctx.turn += 1
    assert run(shop, ctx, "book_slot", **args)["booked"]
    ctx.turn += 1

    looked = run(shop, ctx, "get_my_booking")
    assert [(b["day"], b["time"]) for b in looked["bookings"]] == [
        ("today", "16:00"),
        ("Friday", "16:00"),
    ]
    ctx.turn += 1
    assert run(shop, ctx, "cancel_my_booking", time="16:00")["error"] == "which_booking"
    cancelled = run(shop, ctx, "cancel_my_booking", date=FRIDAY, time="16:00")
    assert cancelled["cancelled"] is True and cancelled["date"] == FRIDAY
    [left] = _active_bookings(shop)
    assert left.booked_time == ist(16, 0)
