from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from alembic import command
from alembic.config import Config

from app.queue.db import create_db_engine, create_session_factory
from app.queue.errors import ConflictError, NotFoundError, ShopClosedError, SlotTakenError
from app.queue.schemas import (
    BarberCreate,
    BarberStatusUpdate,
    BarberUpdate,
    BookingCreate,
    CallbackCreate,
    NextCustomerRequest,
    ServiceCreate,
    ServiceUpdate,
    ShopSettingsUpdate,
    WalkInCreate,
)
from app.queue.seed import seed_dev_data
from app.queue.service import QueueService

IST = ZoneInfo("Asia/Kolkata")


def _ist_utc(hour: int, minute: int, *, day: int = 13) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=IST).astimezone(UTC)


class _Clock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current


@pytest.fixture()
def service_ctx(tmp_path: Path) -> tuple[QueueService, _Clock]:
    db_path = tmp_path / "service.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    engine = create_db_engine(db_url)
    factory = create_session_factory(engine)
    seed_dev_data(factory)

    clock = _Clock(_ist_utc(10, 0))
    service = QueueService(factory, clock=clock)
    try:
        yield service, clock
    finally:
        engine.dispose()


def test_dynamic_shop_settings_barbers_and_services_apply_immediately(
    service_ctx: tuple[QueueService, _Clock],
) -> None:
    svc, clock = service_ctx

    # Initially 13:00-14:00 is lunch break -> booking at 13:15 fails
    with pytest.raises(ShopClosedError):
        svc.create_booking(
            BookingCreate(
                customer_phone="+910000000001",
                customer_name="Caller One",
                barber_id=1,
                service_id=1,
                booked_time=_ist_utc(13, 15),
            )
        )

    # Remove lunch break and change grace period dynamically
    updated = svc.update_shop_settings(
        ShopSettingsUpdate(lunch_start=None, lunch_end=None, late_grace_minutes=10)
    )
    assert updated.lunch_start is None
    assert updated.late_grace_minutes == 10

    booking = svc.create_booking(
        BookingCreate(
            customer_phone="+910000000001",
            customer_name="Caller One",
            barber_id=1,
            service_id=1,
            booked_time=_ist_utc(13, 15),
        )
    )
    assert booking.duration_minutes == 30
    assert booking.price_inr == 150

    # Update service price and duration; existing booking keeps its snapshotted values
    svc.update_service(1, ServiceUpdate(duration_minutes=45, price_inr=250))
    listed = svc.list_queue()
    assert listed[0].duration_minutes == 30
    assert listed[0].price_inr == 150

    # Create a new service and new barber dynamically
    new_service = svc.create_service(
        ServiceCreate(name="Head Massage", duration_minutes=20, price_inr=120)
    )
    new_barber = svc.create_barber(BarberCreate(name="Barber Three", status="open"))
    assert new_barber.active is True

    # Deactivate barber -> hidden from active list and rejected for new bookings
    svc.update_barber(new_barber.id, BarberUpdate(name="Barber Three Updated", active=False))
    assert all(b.id != new_barber.id for b in svc.list_barbers())
    assert any(b.name == "Barber Three Updated" for b in svc.list_barbers(include_inactive=True))

    with pytest.raises(ConflictError):
        svc.create_booking(
            BookingCreate(
                customer_phone="+910000000002",
                barber_id=new_barber.id,
                service_id=new_service.id,
                booked_time=_ist_utc(15, 0),
            )
        )


def test_duplicate_booking_returns_existing_and_slot_taken_blocks_conflict(
    service_ctx: tuple[QueueService, _Clock],
) -> None:
    svc, _ = service_ctx

    first = svc.create_booking(
        BookingCreate(
            customer_phone="+910000000001",
            customer_name="Caller One",
            barber_id=1,
            service_id=1,
            booked_time=_ist_utc(11, 0),
        )
    )
    assert first.duplicate is False

    # Same customer + same barber today returns existing booking with duplicate=True
    dup = svc.create_booking(
        BookingCreate(
            customer_phone="+910000000001",
            customer_name="Caller One",
            barber_id=1,
            service_id=1,
            booked_time=_ist_utc(12, 0),
        )
    )
    assert dup.duplicate is True
    assert dup.id == first.id

    # Different customer at overlapping time on barber 1 fails with SlotTakenError
    with pytest.raises(SlotTakenError):
        svc.create_booking(
            BookingCreate(
                customer_phone="+910000000002",
                barber_id=1,
                service_id=1,
                booked_time=_ist_utc(11, 15),
            )
        )

    # Lookup by phone & cancel frees the slot
    found = svc.get_bookings_by_phone("+910000000001")
    assert len(found) == 1
    cancelled = svc.cancel_booking(first.id)
    assert cancelled.state == "cancelled"

    second = svc.create_booking(
        BookingCreate(
            customer_phone="+910000000002",
            barber_id=1,
            service_id=1,
            booked_time=_ist_utc(11, 0),
        )
    )
    assert second.duplicate is False


def test_no_show_expiry_frees_slot_after_grace_period(
    service_ctx: tuple[QueueService, _Clock],
) -> None:
    svc, clock = service_ctx

    booking = svc.create_booking(
        BookingCreate(
            customer_phone="+910000000001",
            barber_id=1,
            service_id=1,
            booked_time=_ist_utc(10, 15),
        )
    )

    # Advance past 10:15 + 15 min grace -> 10:31
    clock.current = _ist_utc(10, 31)
    assert svc.list_queue() == []

    # Cancel now sees it transitioned to no_show
    with pytest.raises(ConflictError, match="no_show"):
        svc.cancel_booking(booking.id)


def test_walk_in_running_past_booking_grace_does_not_expire_waiting_booking(
    service_ctx: tuple[QueueService, _Clock],
) -> None:
    svc, clock = service_ctx

    # Booking at 10:20 (> 10 min away from 10:00), walk-in added at 10:00
    booking = svc.create_booking(
        BookingCreate(
            customer_phone="+910000000004",
            barber_id=1,
            service_id=1,
            booked_time=_ist_utc(10, 20),
        )
    )
    walkin = svc.create_walk_in(
        WalkInCreate(customer_name="Walkin Early", barber_id=1, service_id=1)
    )

    # At 10:00, booking is > 10 min away -> walk-in starts immediately
    step1 = svc.next_customer(NextCustomerRequest(barber_id=1))
    assert step1.started_entry is not None
    assert step1.started_entry.id == walkin.id

    # Walk-in runs until 10:40 (past 10:20 + 15 min grace). Booking must NOT expire to no_show!
    clock.current = _ist_utc(10, 40)
    assert any(e.id == booking.id for e in svc.list_queue(barber_id=1))

    step2 = svc.next_customer(NextCustomerRequest(barber_id=1))
    assert step2.completed_entry is not None
    assert step2.completed_entry.id == walkin.id
    assert step2.started_entry is not None
    assert step2.started_entry.id == booking.id


def test_mark_no_show_works_for_waiting_and_in_progress_bookings(
    service_ctx: tuple[QueueService, _Clock],
) -> None:
    svc, _ = service_ctx

    waiting_booking = svc.create_booking(
        BookingCreate(
            customer_phone="+910000000005",
            barber_id=1,
            service_id=1,
            booked_time=_ist_utc(10, 5),
        )
    )
    started_booking = svc.create_booking(
        BookingCreate(
            customer_phone="+910000000006",
            barber_id=2,
            service_id=1,
            booked_time=_ist_utc(10, 5),
        )
    )
    svc.next_customer(NextCustomerRequest(barber_id=2))

    marked_waiting = svc.mark_no_show(waiting_booking.id)
    assert marked_waiting.state == "no_show"

    marked_started = svc.mark_no_show(started_booking.id)
    assert marked_started.state == "no_show"
    assert svc.list_queue() == []

    with pytest.raises(ConflictError):
        svc.mark_no_show(marked_waiting.id)

    with pytest.raises(NotFoundError):
        svc.mark_no_show(9999)


def test_walk_in_booked_first_next_and_anyone_assignment(
    service_ctx: tuple[QueueService, _Clock],
) -> None:
    svc, clock = service_ctx

    walkin = svc.create_walk_in(
        WalkInCreate(customer_name="Walkin Guest", barber_id=None, service_id=1)
    )
    assert walkin.barber_id is None

    # Create a due booking at 10:05 for barber 1
    booking = svc.create_booking(
        BookingCreate(
            customer_phone="+910000000003",
            customer_name="Booked Guest",
            barber_id=1,
            service_id=2,
            booked_time=_ist_utc(10, 5),
        )
    )

    # Barber 1 calls next -> gets booked customer first
    step1 = svc.next_customer(NextCustomerRequest(barber_id=1))
    assert step1.completed_entry is None
    assert step1.started_entry is not None
    assert step1.started_entry.id == booking.id

    # Barber 2 calls next -> gets "anyone" walk-in and gets assigned to barber 2
    step2 = svc.next_customer(NextCustomerRequest(barber_id=2))
    assert step2.started_entry is not None
    assert step2.started_entry.id == walkin.id
    assert step2.started_entry.barber_id == 2

    # Barber 1 puts self on break and calls next -> completes booking, starts nobody
    clock.current = _ist_utc(10, 20)
    svc.set_barber_status(1, BarberStatusUpdate(status="break"))
    step3 = svc.next_customer(NextCustomerRequest(barber_id=1))
    assert step3.completed_entry is not None
    assert step3.completed_entry.state == "done"
    assert step3.started_entry is None


def test_callbacks_lifecycle(service_ctx: tuple[QueueService, _Clock]) -> None:
    svc, _ = service_ctx

    cb = svc.create_callback(
        CallbackCreate(
            customer_phone="+910000000009",
            customer_name="Caller Nine",
            reason="asked_for_barber",
        )
    )
    assert cb.resolved is False
    assert len(svc.list_callbacks(resolved=False)) == 1

    resolved = svc.resolve_callback(cb.id)
    assert resolved.resolved is True
    assert resolved.resolved_at is not None
    assert svc.list_callbacks(resolved=False) == []

    with pytest.raises(ConflictError):
        svc.resolve_callback(cb.id)

    with pytest.raises(NotFoundError):
        svc.resolve_callback(9999)
