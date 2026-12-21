from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import event, inspect, text
from sqlalchemy.exc import IntegrityError

from app.queue.db import create_db_engine, create_session_factory, read_session, write_session
from app.queue.models import Barber, Callback, Customer, QueueEntry, Service, ShopSettings
from app.queue.seed import FAKE_BARBERS, FAKE_SERVICES, seed_dev_data
from app.queue.seed import main as seed_main


def _alembic_config(db_url: str) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def _migrated_db(tmp_path: Path) -> tuple[str, Path]:
    db_path = tmp_path / "nested" / "test_barber.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    command.upgrade(_alembic_config(db_url), "head")
    return db_url, db_path


def test_alembic_upgrade_downgrade_and_schema_parity(tmp_path: Path) -> None:
    db_path = tmp_path / "migrations.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    cfg = _alembic_config(db_url)

    command.upgrade(cfg, "head")
    command.check(cfg)

    engine = create_db_engine(db_url)
    try:
        inspector = inspect(engine)
        assert set(inspector.get_table_names()) == {
            "alembic_version",
            "barber_leaves",
            "barbers",
            "callbacks",
            "customers",
            "queue_entries",
            "services",
            "shop_settings",
        }
        queue_indexes = {idx["name"] for idx in inspector.get_indexes("queue_entries")}
        assert queue_indexes == {
            "ix_queue_entries_barber_state",
            "ix_queue_entries_customer_state",
            "ix_queue_entries_state_created",
        }
    finally:
        engine.dispose()

    command.downgrade(cfg, "base")
    engine = create_db_engine(db_url)
    try:
        assert set(inspect(engine).get_table_names()) == {"alembic_version"}
    finally:
        engine.dispose()

    command.upgrade(cfg, "head")
    engine = create_db_engine(db_url)
    try:
        assert "shop_settings" in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_sqlite_pragmas_enabled_on_file_db(tmp_path: Path) -> None:
    db_url, _ = _migrated_db(tmp_path)
    engine = create_db_engine(db_url)
    try:
        with engine.connect() as conn:
            journal_mode = conn.execute(text("PRAGMA journal_mode")).scalar_one()
            foreign_keys = conn.execute(text("PRAGMA foreign_keys")).scalar_one()
            busy_timeout = conn.execute(text("PRAGMA busy_timeout")).scalar_one()

        assert str(journal_mode).lower() == "wal"
        assert foreign_keys == 1
        assert busy_timeout == 5000
    finally:
        engine.dispose()


def test_write_session_uses_begin_immediate(tmp_path: Path) -> None:
    db_url, _ = _migrated_db(tmp_path)
    engine = create_db_engine(db_url)
    seen_sql: list[str] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _record_sql(
        _conn: object,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: object,
        _executemany: bool,
    ) -> None:
        seen_sql.append(statement)

    try:
        factory = create_session_factory(engine)
        with write_session(factory) as session:
            session.add(Barber(name="Barber One", status="open", active=True))

        assert any(stmt.strip().upper() == "BEGIN IMMEDIATE" for stmt in seen_sql)

        with read_session(factory) as session:
            barbers = session.query(Barber).all()
            assert len(barbers) == 1
            assert barbers[0].name == "Barber One"
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "bad_kwargs",
    [
        {"id": 2, "open_time": "09:00", "close_time": "21:00"},
        {"id": 1, "open_time": "21:00", "close_time": "09:00"},
        {"id": 1, "open_time": "09:00", "close_time": "21:00", "lunch_start": "13:00"},
        {
            "id": 1,
            "open_time": "09:00",
            "close_time": "21:00",
            "lunch_start": "14:00",
            "lunch_end": "13:00",
        },
        {"id": 1, "open_time": "09:00", "close_time": "21:00", "weekly_off_day": 7},
        {"id": 1, "open_time": "09:00", "close_time": "21:00", "late_grace_minutes": -1},
    ],
)
def test_shop_settings_constraints_reject_invalid_rows(
    tmp_path: Path, bad_kwargs: dict[str, object]
) -> None:
    db_url, _ = _migrated_db(tmp_path)
    engine = create_db_engine(db_url)
    try:
        factory = create_session_factory(engine)
        with pytest.raises(IntegrityError), write_session(factory) as session:
            session.add(ShopSettings(**bad_kwargs))
    finally:
        engine.dispose()


def test_barber_and_service_constraints_and_partial_unique_indexes(tmp_path: Path) -> None:
    db_url, _ = _migrated_db(tmp_path)
    engine = create_db_engine(db_url)
    try:
        factory = create_session_factory(engine)

        # Invalid barber status rejected
        with pytest.raises(IntegrityError), write_session(factory) as session:
            session.add(Barber(name="Barber X", status="busy", active=True))

        # Active barber name must be unique case-insensitively, inactive names can be reused
        with write_session(factory) as session:
            session.add(Barber(name="Barber Alpha", status="open", active=False))
            session.add(Barber(name="Barber Alpha", status="open", active=True))

        with pytest.raises(IntegrityError), write_session(factory) as session:
            session.add(Barber(name="barber alpha", status="open", active=True))

        # Invalid service duration / price rejected
        with pytest.raises(IntegrityError), write_session(factory) as session:
            session.add(Service(name="Bad Dur", duration_minutes=0, price_inr=100))

        with pytest.raises(IntegrityError), write_session(factory) as session:
            session.add(Service(name="Bad Price", duration_minutes=15, price_inr=-10))

        # Active service name unique case-insensitively
        with write_session(factory) as session:
            session.add(Service(name="Haircut", duration_minutes=30, price_inr=150))

        with pytest.raises(IntegrityError), write_session(factory) as session:
            session.add(Service(name="haircut", duration_minutes=20, price_inr=120))
    finally:
        engine.dispose()


def test_customer_and_queue_entry_constraints(tmp_path: Path) -> None:
    db_url, _ = _migrated_db(tmp_path)
    engine = create_db_engine(db_url)
    try:
        factory = create_session_factory(engine)

        # Multiple NULL phones allowed; duplicate non-null phone rejected
        with write_session(factory) as session:
            anon1 = Customer(phone=None, name="Walkin A")
            anon2 = Customer(phone=None, name="Walkin B")
            named = Customer(phone="+910000000001", name="Caller One")
            service = Service(name="Haircut", duration_minutes=30, price_inr=150)
            session.add_all([anon1, anon2, named, service])

        with pytest.raises(IntegrityError), write_session(factory) as session:
            session.add(Customer(phone="+910000000001", name="Duplicate"))

        # walk_in with booked_time rejected
        with pytest.raises(IntegrityError), write_session(factory) as session:
            session.add(
                QueueEntry(
                    customer_id=named.id,
                    service_id=service.id,
                    type="walk_in",
                    booked_time=datetime.now(UTC),
                    duration_minutes=30,
                    price_inr=150,
                )
            )

        # booked without booked_time rejected
        with pytest.raises(IntegrityError), write_session(factory) as session:
            session.add(
                QueueEntry(
                    customer_id=named.id,
                    service_id=service.id,
                    type="booked",
                    booked_time=None,
                    duration_minutes=30,
                    price_inr=150,
                )
            )

        # Foreign key violation rejected
        with pytest.raises(IntegrityError), write_session(factory) as session:
            session.add(Callback(customer_id=9999, reason="asked_for_barber"))
    finally:
        engine.dispose()


def test_seed_dev_data_is_idempotent_and_blocked_in_production(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url, _ = _migrated_db(tmp_path)
    engine = create_db_engine(db_url)
    try:
        factory = create_session_factory(engine)
        seed_dev_data(factory)
        seed_dev_data(factory)

        with read_session(factory) as session:
            assert session.query(ShopSettings).count() == 1
            assert session.query(Barber).count() == len(FAKE_BARBERS)
            assert session.query(Service).count() == len(FAKE_SERVICES)
    finally:
        engine.dispose()

    monkeypatch.setenv("APP_ENV", "production")
    from app.core.config import get_settings

    get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="production"):
            seed_main()
    finally:
        get_settings.cache_clear()
