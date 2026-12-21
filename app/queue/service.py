"""Public queue service interface used by REST routes and voice agent tools."""

from collections.abc import Callable, Sequence
from datetime import date, datetime

from sqlalchemy.orm import Session, sessionmaker

from app.queue import repository, rules
from app.queue.db import (
    create_db_engine,
    create_session_factory,
    read_session,
    utc_now,
    write_session,
)
from app.queue.errors import (
    BarberOnLeaveError,
    ConflictError,
    NotFoundError,
    NotTodayError,
    QueueError,
    ShopClosedError,
    SlotTakenError,
    TooFarAheadError,
    ValidationError,
)
from app.queue.schemas import (
    BarberCreate,
    BarberDTO,
    BarberLeaveCreate,
    BarberLeaveDTO,
    BarberLeaveResult,
    BarberStatusUpdate,
    BarberUpdate,
    BookingCreate,
    BookingDTO,
    CallbackCreate,
    CallbackDTO,
    NextCustomerRequest,
    NextCustomerResponse,
    QueueEntryDTO,
    ServiceCreate,
    ServiceDTO,
    ServiceUpdate,
    ShopSettingsDTO,
    ShopSettingsUpdate,
    ShopStatusDTO,
    TimeSlotDTO,
    WaitTimeDTO,
    WalkInCreate,
)

# Public interface of the queue module. Other modules (app.voice) import only from here.
__all__ = [
    "BarberDTO",
    "BarberLeaveDTO",
    "BarberOnLeaveError",
    "BookingCreate",
    "BookingDTO",
    "CallbackCreate",
    "CallbackDTO",
    "ConflictError",
    "NotFoundError",
    "NotTodayError",
    "QueueError",
    "QueueService",
    "ServiceDTO",
    "ShopClosedError",
    "ShopSettingsDTO",
    "ShopStatusDTO",
    "SlotTakenError",
    "TimeSlotDTO",
    "TooFarAheadError",
    "ValidationError",
    "WaitTimeDTO",
    "create_queue_service",
    "utc_now",
]


class QueueService:
    """Transactional service layer for all queue, barber, service, and shop operations."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._session_factory = session_factory
        self._clock = clock

    def _now(self) -> datetime:
        return rules.ensure_utc(self._clock())

    @staticmethod
    def _require_settings(session: Session) -> ShopSettingsDTO:
        row = repository.get_shop_settings(session)
        if row is None:
            raise NotFoundError("Shop settings have not been initialized")
        return repository.to_shop_settings_dto(row)

    @staticmethod
    def _today_entries(
        session: Session, settings: ShopSettingsDTO, now: datetime
    ) -> list[QueueEntryDTO]:
        """Today's active queue: bookings for later days never count here."""
        _, end_of_today = rules.local_date_bounds_utc(now, settings.timezone)
        return repository.list_active_queue_entries(session, before_utc=end_of_today)

    @staticmethod
    def _expire_no_shows_in_tx(
        session: Session,
        settings: ShopSettingsDTO,
        now: datetime,
        *,
        barbers: Sequence[BarberDTO] | None = None,
    ) -> list[QueueEntryDTO]:
        """Mark today's late bookings no-show; return today's remaining active entries."""
        active = QueueService._today_entries(session, settings, now)
        resolved_barbers = (
            barbers
            if barbers is not None
            else [repository.to_barber_dto(b) for b in repository.list_barbers(session)]
        )
        expired_ids = rules.find_expired_no_show_ids(
            active, settings.late_grace_minutes, now, barbers=resolved_barbers
        )
        if not expired_ids:
            return active
        repository.mark_entries_no_show(session, expired_ids, finished_at=now)
        expired_set = set(expired_ids)
        return [entry for entry in active if entry.id not in expired_set]

    @staticmethod
    def _filter_unexpired(
        entries: list[QueueEntryDTO],
        late_grace_minutes: int,
        now: datetime,
        *,
        barbers: Sequence[BarberDTO] | None = None,
    ) -> list[QueueEntryDTO]:
        expired = set(
            rules.find_expired_no_show_ids(entries, late_grace_minutes, now, barbers=barbers)
        )
        if not expired:
            return entries
        return [entry for entry in entries if entry.id not in expired]

    # --- Dynamic shop settings ---

    def get_shop_settings(self) -> ShopSettingsDTO:
        with read_session(self._session_factory) as session:
            return self._require_settings(session)

    def update_shop_settings(self, data: ShopSettingsUpdate) -> ShopSettingsDTO:
        now = self._now()
        with write_session(self._session_factory) as session:
            row = repository.get_shop_settings(session)
            if row is None:
                raise NotFoundError("Shop settings have not been initialized")

            fields = data.model_fields_set
            new_timezone = data.timezone if "timezone" in fields and data.timezone else row.timezone
            new_open = data.open_time if "open_time" in fields and data.open_time else row.open_time
            new_close = (
                data.close_time if "close_time" in fields and data.close_time else row.close_time
            )
            new_lunch_start = data.lunch_start if "lunch_start" in fields else row.lunch_start
            new_lunch_end = data.lunch_end if "lunch_end" in fields else row.lunch_end
            new_off_day = data.weekly_off_day if "weekly_off_day" in fields else row.weekly_off_day
            new_grace = (
                data.late_grace_minutes
                if "late_grace_minutes" in fields and data.late_grace_minutes is not None
                else row.late_grace_minutes
            )
            new_max_days = (
                data.max_booking_days_ahead
                if "max_booking_days_ahead" in fields and data.max_booking_days_ahead is not None
                else row.max_booking_days_ahead
            )

            rules.validate_shop_settings_values(
                timezone_name=new_timezone,
                open_time=new_open,
                close_time=new_close,
                lunch_start=new_lunch_start,
                lunch_end=new_lunch_end,
                weekly_off_day=new_off_day,
                late_grace_minutes=new_grace,
            )

            row.timezone = new_timezone
            row.open_time = new_open
            row.close_time = new_close
            row.lunch_start = new_lunch_start
            row.lunch_end = new_lunch_end
            row.weekly_off_day = new_off_day
            row.late_grace_minutes = new_grace
            row.max_booking_days_ahead = new_max_days
            row.updated_at = now
            session.flush()
            return repository.to_shop_settings_dto(row)

    def get_shop_status(self) -> ShopStatusDTO:
        now = self._now()
        with read_session(self._session_factory) as session:
            settings = self._require_settings(session)
            barbers = [repository.to_barber_dto(b) for b in repository.list_barbers(session)]
            active = self._filter_unexpired(
                self._today_entries(session, settings, now),
                settings.late_grace_minutes,
                now,
                barbers=barbers,
            )
            waiting_count = sum(1 for entry in active if entry.state == "waiting")
            return rules.evaluate_shop_status(settings, barbers, waiting_count, now)

    # --- Barbers ---

    def list_barbers(self, *, include_inactive: bool = False) -> list[BarberDTO]:
        with read_session(self._session_factory) as session:
            return [
                repository.to_barber_dto(row)
                for row in repository.list_barbers(session, include_inactive=include_inactive)
            ]

    def create_barber(self, data: BarberCreate) -> BarberDTO:
        now = self._now()
        with write_session(self._session_factory) as session:
            if repository.get_active_barber_by_name(session, data.name) is not None:
                raise ConflictError(f"Active barber named '{data.name}' already exists")
            row = repository.create_barber(session, name=data.name, status=data.status, now=now)
            return repository.to_barber_dto(row)

    def update_barber(self, barber_id: int, data: BarberUpdate) -> BarberDTO:
        now = self._now()
        with write_session(self._session_factory) as session:
            row = repository.get_barber(session, barber_id)
            if row is None:
                raise NotFoundError(f"Barber {barber_id} not found")

            fields = data.model_fields_set
            new_name = data.name if "name" in fields and data.name is not None else row.name
            new_active = (
                data.active if "active" in fields and data.active is not None else row.active
            )

            if new_active:
                clash = repository.get_active_barber_by_name(
                    session, new_name, exclude_id=barber_id
                )
                if clash is not None:
                    raise ConflictError(f"Active barber named '{new_name}' already exists")

            row.name = new_name
            row.active = new_active
            row.updated_at = now
            session.flush()
            return repository.to_barber_dto(row)

    def set_barber_status(self, barber_id: int, data: BarberStatusUpdate) -> BarberDTO:
        now = self._now()
        with write_session(self._session_factory) as session:
            row = repository.get_barber(session, barber_id)
            if row is None:
                raise NotFoundError(f"Barber {barber_id} not found")
            if not row.active:
                raise ConflictError("Cannot change status of an inactive barber")
            row.status = data.status
            row.updated_at = now
            session.flush()
            return repository.to_barber_dto(row)

    # --- Services ---

    def list_services(self, *, include_inactive: bool = False) -> list[ServiceDTO]:
        with read_session(self._session_factory) as session:
            return [
                repository.to_service_dto(row)
                for row in repository.list_services(session, include_inactive=include_inactive)
            ]

    def create_service(self, data: ServiceCreate) -> ServiceDTO:
        now = self._now()
        with write_session(self._session_factory) as session:
            if repository.get_active_service_by_name(session, data.name) is not None:
                raise ConflictError(f"Active service named '{data.name}' already exists")
            row = repository.create_service(
                session,
                name=data.name,
                duration_minutes=data.duration_minutes,
                price_inr=data.price_inr,
                now=now,
            )
            return repository.to_service_dto(row)

    def update_service(self, service_id: int, data: ServiceUpdate) -> ServiceDTO:
        now = self._now()
        with write_session(self._session_factory) as session:
            row = repository.get_service(session, service_id)
            if row is None:
                raise NotFoundError(f"Service {service_id} not found")

            fields = data.model_fields_set
            new_name = data.name if "name" in fields and data.name is not None else row.name
            new_duration = (
                data.duration_minutes
                if "duration_minutes" in fields and data.duration_minutes is not None
                else row.duration_minutes
            )
            new_price = (
                data.price_inr
                if "price_inr" in fields and data.price_inr is not None
                else row.price_inr
            )
            new_active = (
                data.active if "active" in fields and data.active is not None else row.active
            )

            if new_active:
                clash = repository.get_active_service_by_name(
                    session, new_name, exclude_id=service_id
                )
                if clash is not None:
                    raise ConflictError(f"Active service named '{new_name}' already exists")

            row.name = new_name
            row.duration_minutes = new_duration
            row.price_inr = new_price
            row.active = new_active
            row.updated_at = now
            session.flush()
            return repository.to_service_dto(row)

    # --- Queue reads & slot discovery ---

    def list_queue(self, *, barber_id: int | None = None) -> list[QueueEntryDTO]:
        now = self._now()
        with read_session(self._session_factory) as session:
            settings = self._require_settings(session)
            if barber_id is not None and repository.get_barber(session, barber_id) is None:
                raise NotFoundError(f"Barber {barber_id} not found")
            barbers = [repository.to_barber_dto(b) for b in repository.list_barbers(session)]
            unexpired = self._filter_unexpired(
                self._today_entries(session, settings, now),
                settings.late_grace_minutes,
                now,
                barbers=barbers,
            )
            if barber_id is not None:
                unexpired = [e for e in unexpired if e.barber_id == barber_id]
            return rules.order_queue_entries(unexpired)

    def get_wait_time(
        self, *, barber_id: int | None = None, service_id: int | None = None
    ) -> WaitTimeDTO:
        now = self._now()
        with read_session(self._session_factory) as session:
            settings = self._require_settings(session)
            if barber_id is not None and repository.get_barber(session, barber_id) is None:
                raise NotFoundError(f"Barber {barber_id} not found")
            if service_id is not None and repository.get_service(session, service_id) is None:
                raise NotFoundError(f"Service {service_id} not found")

            barbers = [repository.to_barber_dto(b) for b in repository.list_barbers(session)]
            active = self._filter_unexpired(
                self._today_entries(session, settings, now),
                settings.late_grace_minutes,
                now,
                barbers=barbers,
            )
            return rules.estimate_wait_times(
                settings=settings,
                barbers=barbers,
                active_entries=active,
                now=now,
                target_barber_id=barber_id,
            )

    def find_free_slots(
        self,
        *,
        service_id: int,
        barber_id: int | None = None,
        step_minutes: int = 15,
        on_date: date | None = None,
    ) -> list[TimeSlotDTO]:
        """Free booking slots on `on_date` (default today), honouring leave days."""
        now = self._now()
        with read_session(self._session_factory) as session:
            settings = self._require_settings(session)
            service = repository.get_service(session, service_id)
            if service is None:
                raise NotFoundError(f"Service {service_id} not found")
            if not service.active:
                raise ConflictError("Service is inactive")
            if barber_id is not None:
                barber = repository.get_barber(session, barber_id)
                if barber is None:
                    raise NotFoundError(f"Barber {barber_id} not found")
                if not barber.active:
                    raise ConflictError("Barber is inactive")

            barbers = [repository.to_barber_dto(b) for b in repository.list_barbers(session)]
            today = rules.local_today(now, settings.timezone)
            day = on_date if on_date is not None else today
            active = self._filter_unexpired(
                repository.list_active_queue_entries(session),
                settings.late_grace_minutes,
                now,
                barbers=barbers,
            )
            return rules.find_free_slots(
                settings=settings,
                barbers=rules.barbers_available_on(
                    barbers, day, today, repository.barber_ids_on_leave(session, day)
                ),
                active_entries=active,
                duration_minutes=service.duration_minutes,
                now=now,
                target_barber_id=barber_id,
                step_minutes=step_minutes,
                on_date=day,
            )

    # --- Queue writes (serialized via BEGIN IMMEDIATE) ---

    def create_booking(self, data: BookingCreate) -> BookingDTO:
        now = self._now()
        with write_session(self._session_factory) as session:
            settings = self._require_settings(session)
            self._expire_no_shows_in_tx(session, settings, now)
            booked_utc = rules.ensure_utc(data.booked_time)
            today = rules.local_today(now, settings.timezone)
            day = rules.local_today(booked_utc, settings.timezone)
            on_leave = repository.barber_ids_on_leave(session, day)

            service = repository.get_service(session, data.service_id)
            if service is None:
                raise NotFoundError(f"Service {data.service_id} not found")
            if not service.active:
                raise ConflictError("Selected service is inactive")

            if data.barber_id is not None:
                barber = repository.get_barber(session, data.barber_id)
                if barber is None:
                    raise NotFoundError(f"Barber {data.barber_id} not found")
                if not barber.active:
                    raise ConflictError("Selected barber is inactive")
                if barber.id in on_leave:
                    raise BarberOnLeaveError(f"Selected barber is on leave on {day.isoformat()}")
                if day == today and barber.status == "off":
                    raise ConflictError("Selected barber is currently off")

            customer = repository.get_or_create_customer(
                session,
                phone=data.customer_phone,
                name=data.customer_name,
                now=now,
            )

            day_start, day_end = rules.local_day_bounds_utc(day, settings.timezone)
            existing = repository.find_duplicate_active_booking(
                session,
                customer_id=customer.id,
                barber_id=data.barber_id,
                day_start_utc=day_start,
                day_end_utc=day_end,
            )
            if existing is not None:
                return existing

            rules.validate_booking_window(settings, booked_utc, service.duration_minutes, now)

            barbers = [repository.to_barber_dto(b) for b in repository.list_barbers(session)]
            if not rules.check_slot_available(
                barbers=rules.barbers_available_on(barbers, day, today, on_leave),
                active_entries=repository.list_active_queue_entries(session),
                booked_time=booked_utc,
                duration_minutes=service.duration_minutes,
                now=now,
                target_barber_id=data.barber_id,
            ):
                raise SlotTakenError("Requested time slot is already booked")

            entry = repository.create_queue_entry(
                session,
                customer_id=customer.id,
                barber_id=data.barber_id,
                service_id=service.id,
                entry_type="booked",
                booked_time=booked_utc,
                duration_minutes=service.duration_minutes,
                price_inr=service.price_inr,
                now=now,
            )
            dto = repository.get_booking_dto(session, entry.id, duplicate=False)
            assert dto is not None
            return dto

    def get_bookings_by_phone(self, phone: str) -> list[BookingDTO]:
        now = self._now()
        with read_session(self._session_factory) as session:
            settings = self._require_settings(session)
            barbers = [repository.to_barber_dto(b) for b in repository.list_barbers(session)]
            day_start, _ = rules.local_date_bounds_utc(now, settings.timezone)
            bookings = repository.list_active_bookings(session, from_utc=day_start, phone=phone)
            expired_ids = set(
                rules.find_expired_no_show_ids(
                    self._today_entries(session, settings, now),
                    settings.late_grace_minutes,
                    now,
                    barbers=barbers,
                )
            )
            return [b for b in bookings if b.id not in expired_ids]

    def list_bookings_on(self, on_date: date | None = None) -> list[BookingDTO]:
        """Active bookings for one shop-local day (default today), by time."""
        now = self._now()
        with read_session(self._session_factory) as session:
            settings = self._require_settings(session)
            day = on_date if on_date is not None else rules.local_today(now, settings.timezone)
            day_start, day_end = rules.local_day_bounds_utc(day, settings.timezone)
            return repository.list_active_bookings(session, from_utc=day_start, until_utc=day_end)

    def _finish_booking(
        self,
        booking_id: int,
        *,
        target_state: str,
        allowed_states: tuple[str, ...],
        action_label: str,
    ) -> BookingDTO:
        now = self._now()
        with write_session(self._session_factory) as session:
            settings = self._require_settings(session)
            self._expire_no_shows_in_tx(session, settings, now)

            entry = repository.get_queue_entry_row(session, booking_id)
            if entry is None or entry.type != "booked":
                raise NotFoundError(f"Booking {booking_id} not found")
            if entry.state not in allowed_states:
                raise ConflictError(f"Cannot {action_label} booking in state '{entry.state}'")

            repository.mark_entry_finished(
                session,
                entry,
                state=target_state,  # type: ignore[arg-type]
                finished_at=now,
            )
            dto = repository.get_booking_dto(session, entry.id, duplicate=False)
            assert dto is not None
            return dto

    def cancel_booking(self, booking_id: int) -> BookingDTO:
        return self._finish_booking(
            booking_id,
            target_state="cancelled",
            allowed_states=("waiting",),
            action_label="cancel",
        )

    def mark_no_show(self, booking_id: int) -> BookingDTO:
        return self._finish_booking(
            booking_id,
            target_state="no_show",
            allowed_states=("waiting", "in_progress"),
            action_label="mark no-show for",
        )

    def create_walk_in(self, data: WalkInCreate) -> QueueEntryDTO:
        now = self._now()
        with write_session(self._session_factory) as session:
            settings = self._require_settings(session)
            active_entries = self._expire_no_shows_in_tx(session, settings, now)

            barbers = [repository.to_barber_dto(b) for b in repository.list_barbers(session)]
            waiting_count = sum(1 for e in active_entries if e.state == "waiting")
            status = rules.evaluate_shop_status(settings, barbers, waiting_count, now)
            if not status.is_open:
                raise ShopClosedError(f"Shop is currently {status.state}")

            service = repository.get_service(session, data.service_id)
            if service is None:
                raise NotFoundError(f"Service {data.service_id} not found")
            if not service.active:
                raise ConflictError("Selected service is inactive")

            if data.barber_id is not None:
                barber = repository.get_barber(session, data.barber_id)
                if barber is None:
                    raise NotFoundError(f"Barber {data.barber_id} not found")
                if not barber.active:
                    raise ConflictError("Selected barber is inactive")
                if barber.status == "off":
                    raise ConflictError("Selected barber is currently off")
            elif not any(b.active and b.status != "off" for b in barbers):
                raise ConflictError("No barbers are currently working")

            customer = repository.get_or_create_customer(
                session,
                phone=data.customer_phone,
                name=data.customer_name,
                now=now,
            )
            entry = repository.create_queue_entry(
                session,
                customer_id=customer.id,
                barber_id=data.barber_id,
                service_id=service.id,
                entry_type="walk_in",
                booked_time=None,
                duration_minutes=service.duration_minutes,
                price_inr=service.price_inr,
                now=now,
            )
            dto = repository.get_queue_entry_dto(session, entry.id)
            assert dto is not None
            return dto

    def next_customer(self, data: NextCustomerRequest) -> NextCustomerResponse:
        now = self._now()
        with write_session(self._session_factory) as session:
            settings = self._require_settings(session)
            barber = repository.get_barber(session, data.barber_id)
            if barber is None:
                raise NotFoundError(f"Barber {data.barber_id} not found")
            if not barber.active:
                raise ConflictError("Cannot advance queue for an inactive barber")

            self._expire_no_shows_in_tx(session, settings, now)

            completed_dto: QueueEntryDTO | None = None
            in_progress = repository.find_in_progress_entry(session, barber.id)
            if in_progress is not None:
                repository.mark_entry_finished(session, in_progress, state="done", finished_at=now)
                completed_dto = repository.get_queue_entry_dto(session, in_progress.id)

            if barber.status == "off":
                if completed_dto is None:
                    raise ConflictError("Barber is currently off")
                return NextCustomerResponse(completed_entry=completed_dto, started_entry=None)

            if barber.status == "break":
                return NextCustomerResponse(completed_entry=completed_dto, started_entry=None)

            active_after = self._today_entries(session, settings, now)
            picked = rules.pick_next_entry_for_barber(barber.id, active_after, now)
            started_dto: QueueEntryDTO | None = None
            if picked is not None:
                picked_row = repository.get_queue_entry_row(session, picked.id)
                assert picked_row is not None
                repository.mark_entry_started(
                    session, picked_row, barber_id=barber.id, started_at=now
                )
                started_dto = repository.get_queue_entry_dto(session, picked_row.id)

            return NextCustomerResponse(completed_entry=completed_dto, started_entry=started_dto)

    # --- Barber leave days ---

    def _require_barber(self, session: Session, barber_id: int) -> None:
        if repository.get_barber(session, barber_id) is None:
            raise NotFoundError(f"Barber {barber_id} not found")

    def list_leave(
        self,
        *,
        barber_id: int | None = None,
        from_date: date | None = None,
        to_date: date | None = None,
    ) -> list[BarberLeaveDTO]:
        """Leave days from `from_date` (default today), for one barber or all."""
        now = self._now()
        with read_session(self._session_factory) as session:
            settings = self._require_settings(session)
            if barber_id is not None:
                self._require_barber(session, barber_id)
            start = (
                from_date if from_date is not None else rules.local_today(now, settings.timezone)
            )
            rows = repository.list_leaves(
                session, from_date=start, to_date=to_date, barber_id=barber_id
            )
            return [repository.to_leave_dto(row) for row in rows]

    def add_leave(self, barber_id: int, data: BarberLeaveCreate) -> BarberLeaveResult:
        """Mark a barber away for a day. Existing bookings stay; they are returned so the
        barber can call those customers."""
        now = self._now()
        with write_session(self._session_factory) as session:
            settings = self._require_settings(session)
            barber = repository.get_barber(session, barber_id)
            if barber is None:
                raise NotFoundError(f"Barber {barber_id} not found")
            if not barber.active:
                raise ConflictError("Cannot add leave for an inactive barber")
            if data.date < rules.local_today(now, settings.timezone):
                raise ValidationError("Leave date cannot be in the past")
            if repository.get_leave(session, barber_id, data.date) is not None:
                raise ConflictError(f"Barber is already on leave on {data.date.isoformat()}")

            row = repository.create_leave(
                session, barber_id=barber_id, day=data.date, reason=data.reason, now=now
            )
            day_start, day_end = rules.local_day_bounds_utc(data.date, settings.timezone)
            affected = [
                b
                for b in repository.list_active_bookings(
                    session, from_utc=day_start, until_utc=day_end
                )
                if b.barber_id == barber_id
            ]
            return BarberLeaveResult(leave=repository.to_leave_dto(row), affected_bookings=affected)

    def remove_leave(self, barber_id: int, on_date: date) -> None:
        with write_session(self._session_factory) as session:
            self._require_barber(session, barber_id)
            row = repository.get_leave(session, barber_id, on_date)
            if row is None:
                raise NotFoundError(f"No leave on {on_date.isoformat()} for barber {barber_id}")
            repository.delete_leave(session, row)

    # --- Callbacks ---

    def list_callbacks(self, *, resolved: bool | None = None) -> list[CallbackDTO]:
        with read_session(self._session_factory) as session:
            return repository.list_callbacks(session, resolved=resolved)

    def create_callback(self, data: CallbackCreate) -> CallbackDTO:
        now = self._now()
        with write_session(self._session_factory) as session:
            customer = repository.get_or_create_customer(
                session,
                phone=data.customer_phone,
                name=data.customer_name,
                now=now,
            )
            row = repository.create_callback(
                session, customer_id=customer.id, reason=data.reason, now=now
            )
            dto = repository.get_callback_dto(session, row.id)
            assert dto is not None
            return dto

    def resolve_callback(self, callback_id: int) -> CallbackDTO:
        now = self._now()
        with write_session(self._session_factory) as session:
            row = repository.get_callback_row(session, callback_id)
            if row is None:
                raise NotFoundError(f"Callback {callback_id} not found")
            if row.resolved:
                raise ConflictError("Callback is already resolved")
            row.resolved = True
            row.resolved_at = now
            session.flush()
            dto = repository.get_callback_dto(session, row.id)
            assert dto is not None
            return dto


def create_queue_service(
    database_url: str,
    *,
    clock: Callable[[], datetime] = utc_now,
) -> tuple[QueueService, Callable[[], None]]:
    """Build a QueueService backed by `database_url` and return a cleanup callback."""
    engine = create_db_engine(database_url)
    factory = create_session_factory(engine)
    return QueueService(factory, clock=clock), engine.dispose
