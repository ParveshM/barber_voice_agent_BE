"""A fresh fake shop on a temporary SQLite database, one per eval case.

Same fake shop as tests/voice/conftest.py and docs/conversation-design.md: barbers Suresh
and Anil; Haircut (30 min), Shave (15), Haircut + Shave (45); 09:00-21:00, lunch 13:00-14:00,
weekly off Tuesday. Clearly fake data only.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, time
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from alembic import command
from alembic.config import Config

from app.queue.db import create_db_engine, create_session_factory
from app.queue.schemas import (
    BarberCreate,
    BarberLeaveCreate,
    BarberStatusUpdate,
    BarberUpdate,
    BookingCreate,
    ServiceCreate,
    ServiceUpdate,
    WalkInCreate,
)
from app.queue.seed import FAKE_DEFAULT_SETTINGS, seed_dev_data
from app.queue.service import QueueService
from evals.cases import Case, FinalBooking

MIGRATIONS = str(Path(__file__).resolve().parent.parent / "app" / "queue" / "migrations")
TZ = ZoneInfo(str(FAKE_DEFAULT_SETTINGS["timezone"]))
WALK_IN_CALLER = "+910000000009"  # fake
FAKE_BARBERS = ("Suresh", "Anil")
FAKE_SERVICES = (("Haircut", 30, 150), ("Shave", 15, 80), ("Haircut + Shave", 45, 220))


class FixedClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current


@dataclass
class FakeShop:
    service: QueueService
    clock: FixedClock
    barber_ids: dict[str, int]
    service_ids: dict[str, int]


def _local(case: Case, day_offset: int, hhmm: str) -> datetime:
    hour, minute = (int(p) for p in hhmm.split(":"))
    return datetime.combine(case.day(day_offset), time(hour, minute), tzinfo=TZ).astimezone(UTC)


def _barber_id(shop: FakeShop, name: str) -> int | None:
    return None if name == "anyone" else shop.barber_ids[name]


@contextmanager
def fake_shop(case: Case) -> Iterator[FakeShop]:
    with TemporaryDirectory(prefix="barber-eval-") as tmp:
        db_url = f"sqlite:///{(Path(tmp) / 'eval.db').as_posix()}"
        cfg = Config()  # no ini file: keeps alembic from reconfiguring logging per case
        cfg.set_main_option("script_location", MIGRATIONS)
        cfg.set_main_option("sqlalchemy.url", db_url)
        command.upgrade(cfg, "head")
        engine = create_db_engine(db_url)
        try:
            factory = create_session_factory(engine)
            seed_dev_data(factory)
            now = case.now_local.replace(tzinfo=TZ).astimezone(UTC)
            clock = FixedClock(now)
            service = QueueService(factory, clock=clock)
            shop = _build(service, clock)
            _apply_setup(shop, case)
            yield shop
        finally:
            engine.dispose()


def _build(service: QueueService, clock: FixedClock) -> FakeShop:
    for barber in service.list_barbers():
        service.update_barber(barber.id, BarberUpdate(active=False))
    for item in service.list_services():
        service.update_service(item.id, ServiceUpdate(active=False))
    barber_ids = {n: service.create_barber(BarberCreate(name=n)).id for n in FAKE_BARBERS}
    service_ids = {
        name: service.create_service(
            ServiceCreate(name=name, duration_minutes=minutes, price_inr=price)
        ).id
        for name, minutes, price in FAKE_SERVICES
    }
    return FakeShop(service, clock, barber_ids, service_ids)


def _apply_setup(shop: FakeShop, case: Case) -> None:
    setup = case.setup
    for walk_in in setup.walk_ins:
        for _ in range(walk_in.count):
            shop.service.create_walk_in(
                WalkInCreate(
                    customer_phone=WALK_IN_CALLER,
                    barber_id=_barber_id(shop, walk_in.barber),
                    service_id=shop.service_ids[walk_in.service],
                )
            )
    for booking in setup.bookings:
        shop.service.create_booking(
            BookingCreate(
                customer_phone=booking.caller,
                barber_id=_barber_id(shop, booking.barber),
                service_id=shop.service_ids[booking.service],
                booked_time=_local(case, booking.day, booking.time),
            )
        )
    for leave in setup.leave:
        shop.service.add_leave(
            shop.barber_ids[leave.barber], BarberLeaveCreate(date=case.day(leave.day))
        )
    for name, status in setup.barber_status.items():
        shop.service.set_barber_status(shop.barber_ids[name], BarberStatusUpdate(status=status))


def caller_bookings(shop: FakeShop, case: Case) -> list[FinalBooking]:
    """The caller's active bookings now, in the same shape as the case's expectation."""
    phone = case.caller_phone
    if phone is None:
        return []
    today = case.now_local.date()
    found: list[FinalBooking] = []
    for b in shop.service.get_bookings_by_phone(phone):
        local = b.booked_time.astimezone(TZ)
        found.append(
            FinalBooking(
                service=b.service_name,
                time=local.strftime("%H:%M"),
                day=(local.date() - today).days,
                barber=b.barber_name or "anyone",
            )
        )
    return found
