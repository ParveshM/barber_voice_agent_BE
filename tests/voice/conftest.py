"""Shared fixtures for voice tests: a migrated temp database with fake shop data."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from alembic import command
from alembic.config import Config

from app.queue.db import create_db_engine, create_session_factory
from app.queue.schemas import BarberCreate, BarberUpdate, ServiceCreate, ServiceUpdate
from app.queue.seed import seed_dev_data
from app.queue.service import QueueService
from app.voice.context import CallContext
from app.voice.tools import QueueTools

IST = ZoneInfo("Asia/Kolkata")
CALLER = "+910000000001"  # fake
OTHER_CALLER = "+910000000002"  # fake


def ist(hour: int, minute: int) -> datetime:
    """Sunday 2026-12-13 in IST, as UTC (the fake shop's weekly off is Tuesday)."""
    return datetime(2026, 12, 13, hour, minute, tzinfo=IST).astimezone(UTC)


class Clock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current


@dataclass
class Shop:
    service: QueueService
    tools: QueueTools
    clock: Clock


@pytest.fixture()
def shop(tmp_path: Path) -> Iterator[Shop]:
    db_url = f"sqlite:///{(tmp_path / 'voice.db').as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    engine = create_db_engine(db_url)
    factory = create_session_factory(engine)
    seed_dev_data(factory)
    clock = Clock(ist(11, 30))
    service = QueueService(factory, clock=clock)

    # Replace the sample seed with the fake shop from docs/conversation-design.md.
    for barber in service.list_barbers():
        service.update_barber(barber.id, BarberUpdate(active=False))
    for item in service.list_services():
        service.update_service(item.id, ServiceUpdate(active=False))
    service.create_barber(BarberCreate(name="Suresh"))
    service.create_barber(BarberCreate(name="Anil"))
    service.create_service(ServiceCreate(name="Haircut", duration_minutes=30, price_inr=150))
    service.create_service(ServiceCreate(name="Shave", duration_minutes=15, price_inr=80))
    service.create_service(
        ServiceCreate(name="Haircut + Shave", duration_minutes=45, price_inr=220)
    )
    try:
        yield Shop(service=service, tools=QueueTools(service, clock), clock=clock)
    finally:
        engine.dispose()


def new_ctx(phone: str | None = CALLER) -> CallContext:
    return CallContext(call_id="test", caller_phone=phone, started_at=ist(11, 30), turn=1)
