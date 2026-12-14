"""SQLite database engine, session helpers, and serialized write transactions."""

from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from sqlalchemy import Connection, Engine, create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool


def utc_now() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def _is_memory_sqlite(database_url: str) -> bool:
    url = make_url(database_url)
    return url.get_backend_name() == "sqlite" and url.database in (None, "", ":memory:")


def _ensure_sqlite_parent_dir(database_url: str) -> None:
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite" or _is_memory_sqlite(database_url):
        return
    assert url.database is not None
    Path(url.database).parent.mkdir(parents=True, exist_ok=True)


def create_db_engine(database_url: str) -> Engine:
    """Create a SQLAlchemy engine configured for SQLite WAL mode and BEGIN IMMEDIATE."""
    url = make_url(database_url)
    is_sqlite = url.get_backend_name() == "sqlite"
    is_memory = _is_memory_sqlite(database_url)

    _ensure_sqlite_parent_dir(database_url)

    if is_sqlite:
        connect_args: dict[str, object] = {"check_same_thread": False}
        if is_memory:
            engine = create_engine(
                database_url,
                connect_args=connect_args,
                poolclass=StaticPool,
            )
        else:
            engine = create_engine(database_url, connect_args=connect_args)
    else:
        engine = create_engine(database_url)

    if is_sqlite:

        @event.listens_for(engine, "connect")
        def _on_connect(dbapi_connection: object, _connection_record: object) -> None:
            # Let SQLAlchemy emit explicit BEGIN / BEGIN IMMEDIATE via the begin hook.
            dbapi_connection.isolation_level = None  # type: ignore[attr-defined]
            cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
            try:
                cursor.execute("PRAGMA foreign_keys = ON")
                cursor.execute("PRAGMA busy_timeout = 5000")
                if not is_memory:
                    cursor.execute("PRAGMA journal_mode = WAL")
            finally:
                cursor.close()

        @event.listens_for(engine, "begin")
        def _on_begin(conn: Connection) -> None:
            mode = cast(str | None, conn.get_execution_options().get("sqlite_begin_mode"))
            if mode == "IMMEDIATE":
                conn.exec_driver_sql("BEGIN IMMEDIATE")
            else:
                conn.exec_driver_sql("BEGIN")

    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a configured SQLAlchemy sessionmaker for an engine."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@contextmanager
def read_session(factory: sessionmaker[Session]) -> Generator[Session]:
    """Yield a read-only database session that closes on exit."""
    with factory() as session:
        yield session


@contextmanager
def write_session(factory: sessionmaker[Session]) -> Generator[Session]:
    """Yield a database session wrapped in a serialized BEGIN IMMEDIATE transaction."""
    with factory() as session:
        session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
