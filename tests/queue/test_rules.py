from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.queue.errors import (
    NotTodayError,
    ShopClosedError,
    TooFarAheadError,
    ValidationError,
)
from app.queue.rules import (
    barbers_available_on,
    check_slot_available,
    estimate_wait_times,
    evaluate_shop_status,
    find_expired_no_show_ids,
    find_free_slots,
    pick_next_entry_for_barber,
    validate_booking_window,
)
from app.queue.schemas import BarberDTO, QueueEntryDTO, ShopSettingsDTO

IST = ZoneInfo("Asia/Kolkata")


def _settings(**overrides: object) -> ShopSettingsDTO:
    base: dict[str, object] = {
        "timezone": "Asia/Kolkata",
        "open_time": "09:00",
        "close_time": "21:00",
        "lunch_start": "13:00",
        "lunch_end": "14:00",
        "weekly_off_day": 1,  # Tuesday
        "late_grace_minutes": 15,
        "updated_at": datetime(2026, 12, 13, 0, 0, tzinfo=UTC),
    }
    base.update(overrides)
    return ShopSettingsDTO(**base)  # type: ignore[arg-type]


def _ist_utc(year: int, month: int, day: int, hour: int, minute: int) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=IST).astimezone(UTC)


def _entry(
    entry_id: int,
    *,
    barber_id: int | None = 1,
    entry_type: str = "booked",
    booked_time: datetime | None = None,
    duration_minutes: int = 30,
    state: str = "waiting",
    created_at: datetime | None = None,
    started_at: datetime | None = None,
) -> QueueEntryDTO:
    return QueueEntryDTO(
        id=entry_id,
        customer_id=1,
        customer_phone="+910000000001",
        customer_name="Caller One",
        barber_id=barber_id,
        barber_name=f"Barber {barber_id}" if barber_id else None,
        service_id=1,
        service_name="Sample Haircut",
        type=entry_type,  # type: ignore[arg-type]
        booked_time=booked_time,
        duration_minutes=duration_minutes,
        price_inr=150,
        state=state,  # type: ignore[arg-type]
        created_at=created_at or _ist_utc(2026, 12, 13, 9, 0),
        started_at=started_at,
        finished_at=None,
    )


def test_evaluate_shop_status_states() -> None:
    settings = _settings()
    barbers = [
        BarberDTO(id=1, name="B1", status="open", active=True),
        BarberDTO(id=2, name="B2", status="break", active=True),
    ]

    # Sunday 2026-12-13 08:30 IST -> closed before opening
    before_open = evaluate_shop_status(settings, barbers, 0, _ist_utc(2026, 12, 13, 8, 30))
    assert before_open.is_open is False
    assert before_open.state == "closed"
    assert before_open.next_open_at == _ist_utc(2026, 12, 13, 9, 0)

    # Sunday 10:00 IST -> open
    during_open = evaluate_shop_status(settings, barbers, 2, _ist_utc(2026, 12, 13, 10, 0))
    assert during_open.is_open is True
    assert during_open.state == "open"
    assert during_open.open_barbers == 1
    assert during_open.total_waiting == 2
    assert during_open.next_open_at is None

    # Sunday 13:15 IST -> lunch break
    lunch = evaluate_shop_status(settings, barbers, 1, _ist_utc(2026, 12, 13, 13, 15))
    assert lunch.is_open is False
    assert lunch.state == "lunch_break"
    assert lunch.next_open_at == _ist_utc(2026, 12, 13, 14, 0)

    # Monday 21:30 IST -> closed after hours, skips Tuesday weekly_off_day -> opens Wednesday
    after_close = evaluate_shop_status(settings, barbers, 0, _ist_utc(2026, 12, 14, 21, 30))
    assert after_close.is_open is False
    assert after_close.state == "closed"
    assert after_close.next_open_at == _ist_utc(2026, 12, 16, 9, 0)

    # Tuesday 11:00 IST -> weekly_off
    weekly_off = evaluate_shop_status(settings, barbers, 0, _ist_utc(2026, 12, 15, 11, 0))
    assert weekly_off.is_open is False
    assert weekly_off.state == "weekly_off"
    assert weekly_off.next_open_at == _ist_utc(2026, 12, 16, 9, 0)


def test_find_expired_no_show_ids_respects_grace_period() -> None:
    booked_1000 = _ist_utc(2026, 12, 13, 10, 0)
    entries = [
        _entry(1, entry_type="booked", booked_time=booked_1000, state="waiting"),
        _entry(2, entry_type="walk_in", booked_time=None, state="waiting"),
        _entry(
            3,
            barber_id=2,
            entry_type="booked",
            booked_time=booked_1000,
            state="in_progress",
            started_at=booked_1000,
        ),
    ]

    # Exactly at cutoff (10:15): still valid
    assert find_expired_no_show_ids(entries, 15, _ist_utc(2026, 12, 13, 10, 15)) == []
    # 1 second past cutoff: expired
    assert find_expired_no_show_ids(
        entries, 15, _ist_utc(2026, 12, 13, 10, 15) + timedelta(seconds=1)
    ) == [1]

    # When barber 1 is busy in_progress, do NOT mark their waiting booking as no_show
    busy_entries = [
        _entry(1, barber_id=1, entry_type="booked", booked_time=booked_1000, state="waiting"),
        _entry(
            2,
            barber_id=1,
            entry_type="walk_in",
            state="in_progress",
            started_at=_ist_utc(2026, 12, 13, 9, 55),
        ),
    ]
    assert find_expired_no_show_ids(busy_entries, 15, _ist_utc(2026, 12, 13, 10, 20)) == []


def test_validate_booking_window_enforces_date_range_hours_and_lunch() -> None:
    settings = _settings()  # max_booking_days_ahead defaults to 7
    now = _ist_utc(2026, 12, 13, 10, 0)  # Sunday

    validate_booking_window(settings, _ist_utc(2026, 12, 13, 11, 0), 30, now)
    validate_booking_window(settings, _ist_utc(2026, 12, 14, 10, 0), 30, now)  # tomorrow
    validate_booking_window(settings, _ist_utc(2026, 12, 16, 9, 0), 30, now)  # 3 days ahead
    validate_booking_window(settings, _ist_utc(2026, 12, 20, 18, 0), 30, now)  # today + 7

    with pytest.raises(TooFarAheadError):
        validate_booking_window(settings, _ist_utc(2026, 12, 21, 10, 0), 30, now)  # today + 8

    with pytest.raises(NotTodayError):
        validate_booking_window(settings, _ist_utc(2026, 12, 12, 10, 0), 30, now)  # yesterday

    with pytest.raises(ValidationError):
        validate_booking_window(settings, _ist_utc(2026, 12, 13, 9, 30), 30, now)

    with pytest.raises(ShopClosedError):
        validate_booking_window(settings, _ist_utc(2026, 12, 13, 12, 45), 30, now)

    with pytest.raises(ShopClosedError):
        validate_booking_window(settings, _ist_utc(2026, 12, 13, 20, 45), 30, now)


def test_check_slot_available_and_find_free_slots_for_specific_and_anyone() -> None:
    settings = _settings(
        open_time="10:00", close_time="15:00", lunch_start="13:00", lunch_end="14:00"
    )
    now = _ist_utc(2026, 12, 13, 10, 0)
    barbers = [
        BarberDTO(id=1, name="B1", status="open", active=True),
        BarberDTO(id=2, name="B2", status="open", active=True),
        BarberDTO(id=3, name="B3", status="off", active=True),
    ]
    entries = [
        _entry(1, barber_id=1, booked_time=_ist_utc(2026, 12, 13, 11, 0), duration_minutes=30),
        _entry(2, barber_id=None, booked_time=_ist_utc(2026, 12, 13, 11, 0), duration_minutes=30),
    ]

    # At 11:00 both working barbers are committed (1 assigned + 1 anyone)
    assert (
        check_slot_available(barbers, entries, _ist_utc(2026, 12, 13, 11, 0), 30, now, 1) is False
    )
    assert check_slot_available(barbers, entries, _ist_utc(2026, 12, 13, 11, 0), 30, now, 2) is True
    assert (
        check_slot_available(barbers, entries, _ist_utc(2026, 12, 13, 11, 0), 30, now, None)
        is False
    )

    slots = find_free_slots(
        settings, barbers, entries, 30, now, target_barber_id=None, step_minutes=30
    )
    slot_starts = [s.start_time for s in slots]
    assert _ist_utc(2026, 12, 13, 10, 0) in slot_starts
    assert _ist_utc(2026, 12, 13, 11, 0) not in slot_starts
    assert _ist_utc(2026, 12, 13, 13, 0) not in slot_starts
    assert _ist_utc(2026, 12, 13, 14, 0) in slot_starts


def test_estimate_wait_times_balances_anyone_and_skips_lunch() -> None:
    settings = _settings(lunch_start="13:00", lunch_end="14:00")
    now = _ist_utc(2026, 12, 13, 12, 40)
    barbers = [
        BarberDTO(id=1, name="B1", status="open", active=True),
        BarberDTO(id=2, name="B2", status="open", active=True),
    ]
    entries = [
        _entry(
            1,
            barber_id=1,
            entry_type="walk_in",
            duration_minutes=30,
            state="in_progress",
            started_at=_ist_utc(2026, 12, 13, 12, 30),
        ),
        _entry(2, barber_id=None, entry_type="walk_in", duration_minutes=30, state="waiting"),
    ]

    waits = estimate_wait_times(settings, barbers, entries, now)
    # Barber 1 finishes current at 13:00 (20 min). Barber 2 is free now and takes the 30-min
    # "anyone" walk-in, which crosses 13:00 lunch -> finishes at 14:30.
    assert waits.estimated_wait_minutes == 20
    b1_wait = next(b for b in waits.barbers if b.barber_id == 1)
    b2_wait = next(b for b in waits.barbers if b.barber_id == 2)
    assert b1_wait.estimated_wait_minutes == 20
    assert b2_wait.waiting_count == 1
    assert b2_wait.next_free_at == _ist_utc(2026, 12, 13, 14, 30)


def test_pick_next_entry_for_barber_enforces_booked_first_and_starts_walkin_when_not_due() -> None:
    now = _ist_utc(2026, 12, 13, 10, 0)
    early_walkin = _entry(
        1,
        barber_id=1,
        entry_type="walk_in",
        duration_minutes=30,
        created_at=_ist_utc(2026, 12, 13, 9, 45),
    )
    due_booking = _entry(
        2,
        barber_id=1,
        entry_type="booked",
        booked_time=_ist_utc(2026, 12, 13, 10, 5),
        duration_minutes=30,
        created_at=_ist_utc(2026, 12, 13, 9, 55),
    )

    picked = pick_next_entry_for_barber(1, [early_walkin, due_booking], now)
    assert picked is not None
    assert picked.id == 2

    # Booking at 10:20 (> 10 min checkin window) lets the walk-in start immediately (Option B)
    later_booking = _entry(
        3,
        barber_id=1,
        entry_type="booked",
        booked_time=_ist_utc(2026, 12, 13, 10, 20),
        duration_minutes=30,
    )
    picked_walkin = pick_next_entry_for_barber(1, [early_walkin, later_booking], now)
    assert picked_walkin is not None
    assert picked_walkin.id == 1


def test_validate_booking_window_uses_the_booking_dates_weekday_and_lunch() -> None:
    settings = _settings()  # weekly off is Tuesday
    now = _ist_utc(2026, 12, 13, 10, 0)  # Sunday: not the off day

    with pytest.raises(ShopClosedError):
        validate_booking_window(settings, _ist_utc(2026, 12, 15, 11, 0), 30, now)  # Tuesday
    with pytest.raises(ShopClosedError):
        validate_booking_window(settings, _ist_utc(2026, 12, 16, 13, 15), 30, now)  # lunch
    with pytest.raises(ShopClosedError):
        validate_booking_window(settings, _ist_utc(2026, 12, 16, 8, 30), 30, now)  # before open

    on_off_day = _ist_utc(2026, 12, 15, 10, 0)  # today is Tuesday: tomorrow is bookable
    validate_booking_window(settings, _ist_utc(2026, 12, 16, 10, 0), 30, on_off_day)


def test_validate_booking_window_today_only_when_max_days_is_zero() -> None:
    settings = _settings(max_booking_days_ahead=0)
    now = _ist_utc(2026, 12, 13, 10, 0)
    validate_booking_window(settings, _ist_utc(2026, 12, 13, 11, 0), 30, now)
    with pytest.raises(TooFarAheadError):
        validate_booking_window(settings, _ist_utc(2026, 12, 14, 10, 0), 30, now)


def test_barbers_available_on_honours_leave_and_todays_status_only_today() -> None:
    barbers = [
        BarberDTO(id=1, name="B1", status="open", active=True),
        BarberDTO(id=2, name="B2", status="off", active=True),
        BarberDTO(id=3, name="B3", status="open", active=False),
    ]
    today, tomorrow = date(2026, 12, 13), date(2026, 12, 14)

    on_today = barbers_available_on(barbers, today, today, set())
    assert [(b.id, b.status) for b in on_today] == [(1, "open"), (2, "off")]

    on_tomorrow = barbers_available_on(barbers, tomorrow, today, {1})
    assert [(b.id, b.status) for b in on_tomorrow] == [(2, "open")]  # off today, open tomorrow


def test_find_free_slots_on_a_future_date_starts_at_opening_and_skips_off_days() -> None:
    settings = _settings(close_time="11:00", lunch_start=None, lunch_end=None)
    now = _ist_utc(2026, 12, 13, 10, 20)
    barbers = [BarberDTO(id=1, name="B1", status="open", active=True)]
    tomorrow_entry = _entry(1, barber_id=1, booked_time=_ist_utc(2026, 12, 14, 9, 30))

    today_slots = find_free_slots(settings, barbers, [tomorrow_entry], 30, now, step_minutes=30)
    assert [s.start_time for s in today_slots] == [_ist_utc(2026, 12, 13, 10, 30)]

    tomorrow = find_free_slots(
        settings, barbers, [tomorrow_entry], 30, now, step_minutes=30, on_date=date(2026, 12, 14)
    )
    assert [s.start_time for s in tomorrow] == [
        _ist_utc(2026, 12, 14, 9, 0),
        _ist_utc(2026, 12, 14, 10, 0),
        _ist_utc(2026, 12, 14, 10, 30),
    ]
    assert find_free_slots(settings, barbers, [], 30, now, on_date=date(2026, 12, 15)) == []
    assert find_free_slots(settings, barbers, [], 30, now, on_date=date(2026, 12, 21)) == []
