"""Idempotent fake seed data for local development and tests only.

Never invoke in production; real shop settings, barbers, and services are
configured and updated dynamically via the API.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.queue.db import create_db_engine, create_session_factory, write_session
from app.queue.models import Barber, Service, ShopSettings

FAKE_DEFAULT_SETTINGS = {
    "id": 1,
    "timezone": "Asia/Kolkata",
    "open_time": "09:00",
    "close_time": "21:00",
    "lunch_start": "13:00",
    "lunch_end": "14:00",
    "weekly_off_day": 1,
    "late_grace_minutes": 15,
    "max_booking_days_ahead": 7,
}

FAKE_BARBERS = (
    {"name": "Barber One (Sample)", "status": "open"},
    {"name": "Barber Two (Sample)", "status": "open"},
)

FAKE_SERVICES = (
    {"name": "Sample Haircut", "duration_minutes": 30, "price_inr": 150},
    {"name": "Sample Beard Trim", "duration_minutes": 15, "price_inr": 100},
    {"name": "Sample Haircut + Beard", "duration_minutes": 45, "price_inr": 220},
)


def seed_dev_data(factory: sessionmaker[Session]) -> None:
    """Insert clearly fake shop settings, barbers, and services if missing."""
    with write_session(factory) as session:
        if session.get(ShopSettings, 1) is None:
            session.add(ShopSettings(**FAKE_DEFAULT_SETTINGS))

        existing_barbers = {
            name.lower()
            for name in session.scalars(select(Barber.name).where(Barber.active.is_(True)))
        }
        for barber in FAKE_BARBERS:
            if barber["name"].lower() not in existing_barbers:
                session.add(Barber(name=barber["name"], status=barber["status"], active=True))

        existing_services = {
            name.lower()
            for name in session.scalars(select(Service.name).where(Service.active.is_(True)))
        }
        for service in FAKE_SERVICES:
            if service["name"].lower() not in existing_services:
                session.add(
                    Service(
                        name=service["name"],
                        duration_minutes=service["duration_minutes"],
                        price_inr=service["price_inr"],
                        active=True,
                    )
                )


def main() -> None:
    settings = get_settings()
    if settings.app_env == "production":
        raise RuntimeError("Refusing to run fake dev seed in production environment")

    engine = create_db_engine(settings.database_url)
    try:
        seed_dev_data(create_session_factory(engine))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
