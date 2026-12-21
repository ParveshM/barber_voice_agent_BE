"""Database repository helpers for the queue module."""

from collections.abc import Sequence
from datetime import date, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.queue.models import (
    Barber,
    BarberLeave,
    Callback,
    Customer,
    QueueEntry,
    Service,
    ShopSettings,
)
from app.queue.rules import ensure_utc
from app.queue.schemas import (
    BarberDTO,
    BarberLeaveDTO,
    BarberStatus,
    BookingDTO,
    CallbackDTO,
    QueueEntryDTO,
    QueueEntryState,
    QueueEntryType,
    ServiceDTO,
    ShopSettingsDTO,
)


def to_shop_settings_dto(row: ShopSettings) -> ShopSettingsDTO:
    return ShopSettingsDTO(
        timezone=row.timezone,
        open_time=row.open_time,
        close_time=row.close_time,
        lunch_start=row.lunch_start,
        lunch_end=row.lunch_end,
        weekly_off_day=row.weekly_off_day,
        late_grace_minutes=row.late_grace_minutes,
        max_booking_days_ahead=row.max_booking_days_ahead,
        updated_at=ensure_utc(row.updated_at),
    )


def to_barber_dto(row: Barber) -> BarberDTO:
    return BarberDTO(
        id=row.id,
        name=row.name,
        status=row.status,  # type: ignore[arg-type]
        active=row.active,
    )


def to_service_dto(row: Service) -> ServiceDTO:
    return ServiceDTO(
        id=row.id,
        name=row.name,
        duration_minutes=row.duration_minutes,
        price_inr=row.price_inr,
        active=row.active,
    )


def _entry_to_dto(
    entry: QueueEntry,
    customer: Customer,
    barber: Barber | None,
    service: Service,
) -> QueueEntryDTO:
    return QueueEntryDTO(
        id=entry.id,
        customer_id=entry.customer_id,
        customer_phone=customer.phone,
        customer_name=customer.name,
        barber_id=entry.barber_id,
        barber_name=barber.name if barber is not None else None,
        service_id=entry.service_id,
        service_name=service.name,
        type=entry.type,  # type: ignore[arg-type]
        booked_time=ensure_utc(entry.booked_time) if entry.booked_time is not None else None,
        duration_minutes=entry.duration_minutes,
        price_inr=entry.price_inr,
        state=entry.state,  # type: ignore[arg-type]
        created_at=ensure_utc(entry.created_at),
        started_at=ensure_utc(entry.started_at) if entry.started_at is not None else None,
        finished_at=ensure_utc(entry.finished_at) if entry.finished_at is not None else None,
    )


def _entry_to_booking_dto(
    entry: QueueEntry,
    customer: Customer,
    barber: Barber | None,
    service: Service,
    *,
    duplicate: bool = False,
) -> BookingDTO:
    assert customer.phone is not None
    assert entry.booked_time is not None
    return BookingDTO(
        id=entry.id,
        customer_id=entry.customer_id,
        customer_phone=customer.phone,
        customer_name=customer.name,
        barber_id=entry.barber_id,
        barber_name=barber.name if barber is not None else None,
        service_id=entry.service_id,
        service_name=service.name,
        booked_time=ensure_utc(entry.booked_time),
        duration_minutes=entry.duration_minutes,
        price_inr=entry.price_inr,
        state=entry.state,  # type: ignore[arg-type]
        duplicate=duplicate,
        created_at=ensure_utc(entry.created_at),
    )


def get_shop_settings(session: Session) -> ShopSettings | None:
    return session.get(ShopSettings, 1)


def list_barbers(session: Session, *, include_inactive: bool = False) -> list[Barber]:
    stmt = select(Barber).order_by(Barber.id.asc())
    if not include_inactive:
        stmt = stmt.where(Barber.active.is_(True))
    return list(session.scalars(stmt))


def get_barber(session: Session, barber_id: int) -> Barber | None:
    return session.get(Barber, barber_id)


def get_active_barber_by_name(
    session: Session, name: str, *, exclude_id: int | None = None
) -> Barber | None:
    stmt = select(Barber).where(
        Barber.active.is_(True),
        func.lower(Barber.name) == name.lower(),
    )
    if exclude_id is not None:
        stmt = stmt.where(Barber.id != exclude_id)
    return session.scalars(stmt).first()


def create_barber(session: Session, *, name: str, status: BarberStatus, now: datetime) -> Barber:
    row = Barber(name=name, status=status, active=True, created_at=now, updated_at=now)
    session.add(row)
    session.flush()
    return row


def list_services(session: Session, *, include_inactive: bool = False) -> list[Service]:
    stmt = select(Service).order_by(Service.id.asc())
    if not include_inactive:
        stmt = stmt.where(Service.active.is_(True))
    return list(session.scalars(stmt))


def get_service(session: Session, service_id: int) -> Service | None:
    return session.get(Service, service_id)


def get_active_service_by_name(
    session: Session, name: str, *, exclude_id: int | None = None
) -> Service | None:
    stmt = select(Service).where(
        Service.active.is_(True),
        func.lower(Service.name) == name.lower(),
    )
    if exclude_id is not None:
        stmt = stmt.where(Service.id != exclude_id)
    return session.scalars(stmt).first()


def create_service(
    session: Session, *, name: str, duration_minutes: int, price_inr: int, now: datetime
) -> Service:
    row = Service(
        name=name,
        duration_minutes=duration_minutes,
        price_inr=price_inr,
        active=True,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    session.flush()
    return row


def get_or_create_customer(
    session: Session, *, phone: str | None, name: str | None, now: datetime
) -> Customer:
    if phone is not None:
        existing = session.scalars(select(Customer).where(Customer.phone == phone)).first()
        if existing is not None:
            if name is not None and existing.name is None:
                existing.name = name
                existing.updated_at = now
                session.flush()
            return existing

    customer = Customer(phone=phone, name=name, created_at=now, updated_at=now)
    session.add(customer)
    session.flush()
    return customer


def list_active_queue_entries(
    session: Session, *, barber_id: int | None = None, before_utc: datetime | None = None
) -> list[QueueEntryDTO]:
    """Waiting and in-progress entries.

    `before_utc` (start of tomorrow) keeps today's queue to today: bookings for later days
    are left out, walk-ins (no booked time) are always kept.
    """
    stmt = (
        select(QueueEntry, Customer, Barber, Service)
        .join(Customer, QueueEntry.customer_id == Customer.id)
        .outerjoin(Barber, QueueEntry.barber_id == Barber.id)
        .join(Service, QueueEntry.service_id == Service.id)
        .where(QueueEntry.state.in_(("waiting", "in_progress")))
    )
    if barber_id is not None:
        stmt = stmt.where(QueueEntry.barber_id == barber_id)
    if before_utc is not None:
        stmt = stmt.where(
            or_(QueueEntry.booked_time.is_(None), QueueEntry.booked_time < before_utc)
        )

    rows = session.execute(stmt).all()
    return [
        _entry_to_dto(entry, customer, barber, service) for entry, customer, barber, service in rows
    ]


def get_queue_entry_row(session: Session, entry_id: int) -> QueueEntry | None:
    return session.get(QueueEntry, entry_id)


def get_queue_entry_dto(session: Session, entry_id: int) -> QueueEntryDTO | None:
    stmt = (
        select(QueueEntry, Customer, Barber, Service)
        .join(Customer, QueueEntry.customer_id == Customer.id)
        .outerjoin(Barber, QueueEntry.barber_id == Barber.id)
        .join(Service, QueueEntry.service_id == Service.id)
        .where(QueueEntry.id == entry_id)
    )
    row = session.execute(stmt).first()
    if row is None:
        return None
    entry, customer, barber, service = row
    return _entry_to_dto(entry, customer, barber, service)


def get_booking_dto(
    session: Session, entry_id: int, *, duplicate: bool = False
) -> BookingDTO | None:
    stmt = (
        select(QueueEntry, Customer, Barber, Service)
        .join(Customer, QueueEntry.customer_id == Customer.id)
        .outerjoin(Barber, QueueEntry.barber_id == Barber.id)
        .join(Service, QueueEntry.service_id == Service.id)
        .where(QueueEntry.id == entry_id, QueueEntry.type == "booked")
    )
    row = session.execute(stmt).first()
    if row is None:
        return None
    entry, customer, barber, service = row
    return _entry_to_booking_dto(entry, customer, barber, service, duplicate=duplicate)


def find_duplicate_active_booking(
    session: Session,
    *,
    customer_id: int,
    barber_id: int | None,
    day_start_utc: datetime,
    day_end_utc: datetime,
) -> BookingDTO | None:
    stmt = (
        select(QueueEntry, Customer, Barber, Service)
        .join(Customer, QueueEntry.customer_id == Customer.id)
        .outerjoin(Barber, QueueEntry.barber_id == Barber.id)
        .join(Service, QueueEntry.service_id == Service.id)
        .where(
            QueueEntry.customer_id == customer_id,
            QueueEntry.type == "booked",
            QueueEntry.state.in_(("waiting", "in_progress")),
            QueueEntry.booked_time >= day_start_utc,
            QueueEntry.booked_time < day_end_utc,
        )
    )
    if barber_id is None:
        stmt = stmt.where(QueueEntry.barber_id.is_(None))
    else:
        stmt = stmt.where(QueueEntry.barber_id == barber_id)

    row = session.execute(stmt).first()
    if row is None:
        return None
    entry, customer, barber, service = row
    return _entry_to_booking_dto(entry, customer, barber, service, duplicate=True)


def list_active_bookings(
    session: Session,
    *,
    from_utc: datetime,
    until_utc: datetime | None = None,
    phone: str | None = None,
) -> list[BookingDTO]:
    """Waiting and in-progress bookings from `from_utc` (until `until_utc`), by time."""
    stmt = (
        select(QueueEntry, Customer, Barber, Service)
        .join(Customer, QueueEntry.customer_id == Customer.id)
        .outerjoin(Barber, QueueEntry.barber_id == Barber.id)
        .join(Service, QueueEntry.service_id == Service.id)
        .where(
            QueueEntry.type == "booked",
            QueueEntry.state.in_(("waiting", "in_progress")),
            QueueEntry.booked_time >= from_utc,
        )
        .order_by(QueueEntry.booked_time.asc(), QueueEntry.id.asc())
    )
    if until_utc is not None:
        stmt = stmt.where(QueueEntry.booked_time < until_utc)
    if phone is not None:
        stmt = stmt.where(Customer.phone == phone)
    rows = session.execute(stmt).all()
    return [
        _entry_to_booking_dto(entry, customer, barber, service)
        for entry, customer, barber, service in rows
    ]


def create_queue_entry(
    session: Session,
    *,
    customer_id: int,
    barber_id: int | None,
    service_id: int,
    entry_type: QueueEntryType,
    booked_time: datetime | None,
    duration_minutes: int,
    price_inr: int,
    now: datetime,
) -> QueueEntry:
    row = QueueEntry(
        customer_id=customer_id,
        barber_id=barber_id,
        service_id=service_id,
        type=entry_type,
        booked_time=booked_time,
        duration_minutes=duration_minutes,
        price_inr=price_inr,
        state="waiting",
        created_at=now,
    )
    session.add(row)
    session.flush()
    return row


def mark_entries_no_show(
    session: Session, entry_ids: Sequence[int], *, finished_at: datetime
) -> None:
    if not entry_ids:
        return
    rows = list(session.scalars(select(QueueEntry).where(QueueEntry.id.in_(entry_ids))))
    for row in rows:
        if row.state == "waiting":
            row.state = "no_show"
            row.finished_at = finished_at
    session.flush()


def find_in_progress_entry(session: Session, barber_id: int) -> QueueEntry | None:
    stmt = select(QueueEntry).where(
        QueueEntry.barber_id == barber_id,
        QueueEntry.state == "in_progress",
    )
    return session.scalars(stmt).first()


def mark_entry_started(
    session: Session, entry: QueueEntry, *, barber_id: int, started_at: datetime
) -> None:
    entry.barber_id = barber_id
    entry.state = "in_progress"
    entry.started_at = started_at
    session.flush()


def mark_entry_finished(
    session: Session, entry: QueueEntry, *, state: QueueEntryState, finished_at: datetime
) -> None:
    entry.state = state
    entry.finished_at = finished_at
    session.flush()


def list_callbacks(session: Session, *, resolved: bool | None = None) -> list[CallbackDTO]:
    stmt = (
        select(Callback, Customer)
        .join(Customer, Callback.customer_id == Customer.id)
        .order_by(Callback.created_at.asc(), Callback.id.asc())
    )
    if resolved is not None:
        stmt = stmt.where(Callback.resolved.is_(resolved))
    rows = session.execute(stmt).all()
    return [
        CallbackDTO(
            id=cb.id,
            customer_id=cb.customer_id,
            customer_phone=cust.phone,
            customer_name=cust.name,
            reason=cb.reason,
            resolved=cb.resolved,
            created_at=ensure_utc(cb.created_at),
            resolved_at=ensure_utc(cb.resolved_at) if cb.resolved_at is not None else None,
        )
        for cb, cust in rows
    ]


def get_callback_row(session: Session, callback_id: int) -> Callback | None:
    return session.get(Callback, callback_id)


def get_callback_dto(session: Session, callback_id: int) -> CallbackDTO | None:
    stmt = (
        select(Callback, Customer)
        .join(Customer, Callback.customer_id == Customer.id)
        .where(Callback.id == callback_id)
    )
    row = session.execute(stmt).first()
    if row is None:
        return None
    cb, cust = row
    return CallbackDTO(
        id=cb.id,
        customer_id=cb.customer_id,
        customer_phone=cust.phone,
        customer_name=cust.name,
        reason=cb.reason,
        resolved=cb.resolved,
        created_at=ensure_utc(cb.created_at),
        resolved_at=ensure_utc(cb.resolved_at) if cb.resolved_at is not None else None,
    )


def create_callback(session: Session, *, customer_id: int, reason: str, now: datetime) -> Callback:
    row = Callback(customer_id=customer_id, reason=reason, resolved=False, created_at=now)
    session.add(row)
    session.flush()
    return row


def to_leave_dto(row: BarberLeave) -> BarberLeaveDTO:
    return BarberLeaveDTO(
        barber_id=row.barber_id,
        date=row.leave_date,
        reason=row.reason,
        created_at=ensure_utc(row.created_at),
    )


def list_leaves(
    session: Session,
    *,
    from_date: date,
    to_date: date | None = None,
    barber_id: int | None = None,
) -> list[BarberLeave]:
    stmt = (
        select(BarberLeave)
        .where(BarberLeave.leave_date >= from_date)
        .order_by(BarberLeave.leave_date.asc(), BarberLeave.barber_id.asc())
    )
    if to_date is not None:
        stmt = stmt.where(BarberLeave.leave_date <= to_date)
    if barber_id is not None:
        stmt = stmt.where(BarberLeave.barber_id == barber_id)
    return list(session.scalars(stmt))


def barber_ids_on_leave(session: Session, day: date) -> set[int]:
    stmt = select(BarberLeave.barber_id).where(BarberLeave.leave_date == day)
    return set(session.scalars(stmt))


def get_leave(session: Session, barber_id: int, day: date) -> BarberLeave | None:
    stmt = select(BarberLeave).where(
        BarberLeave.barber_id == barber_id, BarberLeave.leave_date == day
    )
    return session.scalars(stmt).first()


def create_leave(
    session: Session, *, barber_id: int, day: date, reason: str | None, now: datetime
) -> BarberLeave:
    row = BarberLeave(barber_id=barber_id, leave_date=day, reason=reason, created_at=now)
    session.add(row)
    session.flush()
    return row


def delete_leave(session: Session, row: BarberLeave) -> None:
    session.delete(row)
    session.flush()
