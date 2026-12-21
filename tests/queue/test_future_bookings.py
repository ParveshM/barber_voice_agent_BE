"""Bookings up to N days ahead and barber leave days (service layer and REST API)."""

from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from alembic import command
from alembic.config import Config

from app.queue.db import create_db_engine, create_session_factory
from app.queue.errors import (
    BarberOnLeaveError,
    ConflictError,
    NotFoundError,
    NotTodayError,
    ShopClosedError,
    SlotTakenError,
    TooFarAheadError,
    ValidationError,
)
from app.queue.schemas import (
    BarberLeaveCreate,
    BarberStatusUpdate,
    BookingCreate,
    NextCustomerRequest,
    ShopSettingsUpdate,
    WalkInCreate,
)
from app.queue.seed import seed_dev_data
from app.queue.service import QueueService

IST = ZoneInfo("Asia/Kolkata")
CALLER = "+910000000001"  # fake
OTHER = "+910000000002"  # fake
TODAY = date(2026, 12, 13)  # Sunday; the fake shop's weekly off is Tuesday (15th)
FRIDAY = date(2026, 12, 18)


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=IST).astimezone(UTC)


class _Clock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current


@pytest.fixture()
def svc(tmp_path: Path) -> QueueService:
    db_url = f"sqlite:///{(tmp_path / 'future.db').as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    engine = create_db_engine(db_url)
    factory = create_session_factory(engine)
    seed_dev_data(factory)
    yield QueueService(factory, clock=_Clock(at(13, 10, 0)))
    engine.dispose()


def book(svc: QueueService, when: datetime, *, barber_id: int | None = 1, phone: str = CALLER):
    return svc.create_booking(
        BookingCreate(customer_phone=phone, barber_id=barber_id, service_id=1, booked_time=when)
    )


# --- Booking window ---


def test_book_days_ahead_within_the_limit(svc: QueueService) -> None:
    assert book(svc, at(16, 16)).booked_time == at(16, 16)  # 3 days ahead
    assert book(svc, at(20, 18), barber_id=2).booked_time == at(20, 18)  # today + 7
    with pytest.raises(TooFarAheadError):
        book(svc, at(21, 10))  # today + 8
    with pytest.raises(NotTodayError):
        book(svc, at(12, 10))  # yesterday


def test_limit_comes_from_shop_settings(svc: QueueService) -> None:
    assert svc.get_shop_settings().max_booking_days_ahead == 7
    svc.update_shop_settings(ShopSettingsUpdate(max_booking_days_ahead=1))
    book(svc, at(14, 10))
    with pytest.raises(TooFarAheadError):
        book(svc, at(16, 10))


def test_weekly_off_is_checked_on_the_booking_date(svc: QueueService) -> None:
    with pytest.raises(ShopClosedError):
        book(svc, at(15, 11))  # next Tuesday, while today is Sunday


def test_barber_off_today_can_be_booked_tomorrow(svc: QueueService) -> None:
    svc.set_barber_status(2, BarberStatusUpdate(status="off"))
    with pytest.raises(ConflictError):
        book(svc, at(13, 16), barber_id=2)
    assert book(svc, at(14, 16), barber_id=2).barber_id == 2


def test_slot_taken_on_a_future_day_only_blocks_that_day(svc: QueueService) -> None:
    book(svc, at(14, 16), phone=OTHER)
    with pytest.raises(SlotTakenError):
        book(svc, at(14, 16))
    assert book(svc, at(13, 16)).booked_time == at(13, 16)  # same time today is free


# --- Duplicate rule is per day ---


def test_duplicate_rule_is_per_day(svc: QueueService) -> None:
    first = book(svc, at(14, 16))
    again = book(svc, at(14, 17))
    assert again.duplicate is True and again.id == first.id
    other_day = book(svc, at(16, 16))
    assert other_day.duplicate is False and other_day.id != first.id


# --- Today's queue stays today ---


def test_future_bookings_stay_out_of_todays_queue(svc: QueueService) -> None:
    future = book(svc, at(14, 10))
    assert svc.list_queue() == []
    assert svc.get_shop_status().total_waiting == 0
    wait = svc.get_wait_time(barber_id=1)
    assert wait.estimated_wait_minutes == 0
    assert all(b.waiting_count == 0 for b in wait.barbers)

    result = svc.next_customer(NextCustomerRequest(barber_id=1))
    assert result.started_entry is None

    svc.create_walk_in(WalkInCreate(service_id=1, barber_id=1))
    assert [e.type for e in svc.list_queue()] == ["walk_in"]

    svc._clock.current = at(13, 20, 30)  # type: ignore[attr-defined]  # late in the day
    [still_waiting] = [b for b in svc.get_bookings_by_phone(CALLER) if b.id == future.id]
    assert still_waiting.state == "waiting"  # never marked no-show today


def test_bookings_by_phone_include_upcoming_and_list_by_date(svc: QueueService) -> None:
    later = book(svc, at(16, 16))
    today = book(svc, at(13, 16), barber_id=2)
    assert [b.id for b in svc.get_bookings_by_phone(CALLER)] == [today.id, later.id]
    assert [b.id for b in svc.list_bookings_on(date(2026, 12, 16))] == [later.id]
    assert [b.id for b in svc.list_bookings_on()] == [today.id]


# --- Leave days ---


def test_barber_on_leave_cannot_be_booked_but_anyone_can(svc: QueueService) -> None:
    svc.add_leave(2, BarberLeaveCreate(date=FRIDAY))
    with pytest.raises(BarberOnLeaveError):
        book(svc, at(18, 16), barber_id=2)

    first_anyone = book(svc, at(18, 16), barber_id=None)
    assert first_anyone.barber_id is None
    book(svc, at(18, 16), barber_id=1, phone=OTHER)  # barber 1 now full at 16:00
    with pytest.raises(SlotTakenError):
        book(svc, at(18, 16), barber_id=None, phone="+910000000003")

    slots = svc.find_free_slots(service_id=1, barber_id=2, on_date=FRIDAY)
    assert slots == []
    assert svc.find_free_slots(service_id=1, barber_id=2, on_date=date(2026, 12, 19))


def test_adding_leave_lists_affected_bookings_without_cancelling(svc: QueueService) -> None:
    booking = book(svc, at(18, 16), barber_id=2)
    book(svc, at(18, 17), barber_id=1, phone=OTHER)
    result = svc.add_leave(2, BarberLeaveCreate(date=FRIDAY, reason="Wedding"))
    assert result.leave.date == FRIDAY
    assert [b.id for b in result.affected_bookings] == [booking.id]
    assert svc.list_bookings_on(FRIDAY)[0].state == "waiting"


def test_leave_validation_listing_and_removal(svc: QueueService) -> None:
    with pytest.raises(ValidationError):
        svc.add_leave(1, BarberLeaveCreate(date=date(2026, 12, 12)))
    with pytest.raises(NotFoundError):
        svc.add_leave(99, BarberLeaveCreate(date=FRIDAY))
    svc.add_leave(1, BarberLeaveCreate(date=FRIDAY))
    with pytest.raises(ConflictError):
        svc.add_leave(1, BarberLeaveCreate(date=FRIDAY))
    svc.add_leave(1, BarberLeaveCreate(date=TODAY))

    assert [leave.date for leave in svc.list_leave(barber_id=1)] == [TODAY, FRIDAY]
    assert [leave.date for leave in svc.list_leave(barber_id=1, from_date=FRIDAY)] == [FRIDAY]
    assert svc.list_leave(barber_id=2) == []

    svc.remove_leave(1, FRIDAY)
    assert [leave.date for leave in svc.list_leave(barber_id=1)] == [TODAY]
    with pytest.raises(NotFoundError):
        svc.remove_leave(1, FRIDAY)
