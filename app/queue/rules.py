"""Pure queue domain rules (time windows, no-shows, wait times, slot finding, priority).

All functions in this module are pure and accept an explicit `now: datetime`
with zero database or wall-clock side effects.
"""

from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from math import ceil
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.queue.errors import (
    NotTodayError,
    ShopClosedError,
    TooFarAheadError,
    ValidationError,
)
from app.queue.schemas import (
    BarberDTO,
    BarberWaitTimeDTO,
    QueueEntryDTO,
    ShopSettingsDTO,
    ShopStatusDTO,
    TimeSlotDTO,
    WaitTimeDTO,
)

DEFAULT_BOOKING_CHECKIN_WINDOW_MINUTES = 10


def ensure_utc(dt: datetime) -> datetime:
    """Normalize a datetime (naive SQLite or aware) to timezone-aware UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def parse_hhmm(value: str) -> time:
    """Parse an HH:MM 24-hour string into a datetime.time."""
    hour_str, minute_str = value.split(":", maxsplit=1)
    return time(hour=int(hour_str), minute=int(minute_str))


def _local_datetime(local_date: date, local_time: time, tz: ZoneInfo) -> datetime:
    return datetime.combine(local_date, local_time, tzinfo=tz)


def local_today(now: datetime, timezone_name: str) -> date:
    """The shop-local calendar date of `now`."""
    return ensure_utc(now).astimezone(ZoneInfo(timezone_name)).date()


def local_day_bounds_utc(day: date, timezone_name: str) -> tuple[datetime, datetime]:
    """Return (start_of_day_utc, start_of_next_day_utc) for a shop-local date."""
    tz = ZoneInfo(timezone_name)
    start_local = datetime.combine(day, time.min, tzinfo=tz)
    end_local = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz)
    return start_local.astimezone(UTC), end_local.astimezone(UTC)


def local_date_bounds_utc(now: datetime, timezone_name: str) -> tuple[datetime, datetime]:
    """Return (start_of_today_utc, start_of_tomorrow_utc) in the shop's timezone."""
    return local_day_bounds_utc(local_today(now, timezone_name), timezone_name)


def last_bookable_day(settings: ShopSettingsDTO, now: datetime) -> date:
    """Last shop-local date a booking may fall on (today + max_booking_days_ahead)."""
    return local_today(now, settings.timezone) + timedelta(days=settings.max_booking_days_ahead)


def is_weekly_off(settings: ShopSettingsDTO, day: date) -> bool:
    return settings.weekly_off_day is not None and day.weekday() == settings.weekly_off_day


def barbers_available_on(
    barbers: Sequence[BarberDTO],
    on_date: date,
    today: date,
    leave_barber_ids: set[int],
) -> list[BarberDTO]:
    """Barbers who can take bookings on `on_date`.

    Active and not on leave that day. Today's live status (`off`) only matters for today;
    on a later day every such barber counts as open, because status is set each morning.
    """
    available: list[BarberDTO] = []
    for barber in barbers:
        if not barber.active or barber.id in leave_barber_ids:
            continue
        if on_date == today:
            available.append(barber)
        else:
            available.append(barber.model_copy(update={"status": "open"}))
    return available


def validate_shop_settings_values(
    *,
    timezone_name: str,
    open_time: str,
    close_time: str,
    lunch_start: str | None,
    lunch_end: str | None,
    weekly_off_day: int | None,
    late_grace_minutes: int,
) -> None:
    """Validate cross-field shop settings invariants."""
    try:
        ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise ValidationError(f"Unknown timezone: {timezone_name}") from exc

    open_t = parse_hhmm(open_time)
    close_t = parse_hhmm(close_time)
    if open_t >= close_t:
        raise ValidationError("open_time must be earlier than close_time")

    if (lunch_start is None) != (lunch_end is None):
        raise ValidationError("lunch_start and lunch_end must both be set or both be null")

    if lunch_start is not None and lunch_end is not None:
        ls = parse_hhmm(lunch_start)
        le = parse_hhmm(lunch_end)
        if ls >= le:
            raise ValidationError("lunch_start must be earlier than lunch_end")
        if ls < open_t or le > close_t:
            raise ValidationError("Lunch break must fall within opening hours")

    if weekly_off_day is not None and not (0 <= weekly_off_day <= 6):
        raise ValidationError("weekly_off_day must be between 0 (Monday) and 6 (Sunday)")

    if late_grace_minutes < 0:
        raise ValidationError("late_grace_minutes cannot be negative")


def _next_open_day_at_open(
    start_date: date,
    open_t: time,
    weekly_off_day: int | None,
    tz: ZoneInfo,
) -> datetime:
    candidate = start_date
    for _ in range(8):
        if weekly_off_day is None or candidate.weekday() != weekly_off_day:
            return _local_datetime(candidate, open_t, tz).astimezone(UTC)
        candidate += timedelta(days=1)
    return _local_datetime(start_date + timedelta(days=1), open_t, tz).astimezone(UTC)


def evaluate_shop_status(
    settings: ShopSettingsDTO,
    barbers: Sequence[BarberDTO],
    waiting_count: int,
    now: datetime,
) -> ShopStatusDTO:
    """Compute whether the shop is currently open, on lunch break, closed, or on weekly off."""
    tz = ZoneInfo(settings.timezone)
    local_now = ensure_utc(now).astimezone(tz)
    local_date = local_now.date()
    local_time = local_now.time()
    open_t = parse_hhmm(settings.open_time)
    close_t = parse_hhmm(settings.close_time)
    open_barbers = sum(1 for b in barbers if b.active and b.status == "open")

    if settings.weekly_off_day is not None and local_date.weekday() == settings.weekly_off_day:
        return ShopStatusDTO(
            is_open=False,
            state="weekly_off",
            reason="Weekly off day",
            open_barbers=open_barbers,
            total_waiting=waiting_count,
            next_open_at=_next_open_day_at_open(
                local_date + timedelta(days=1), open_t, settings.weekly_off_day, tz
            ),
        )

    if local_time < open_t:
        return ShopStatusDTO(
            is_open=False,
            state="closed",
            reason="Before opening hours",
            open_barbers=open_barbers,
            total_waiting=waiting_count,
            next_open_at=_local_datetime(local_date, open_t, tz).astimezone(UTC),
        )

    if local_time >= close_t:
        return ShopStatusDTO(
            is_open=False,
            state="closed",
            reason="After closing hours",
            open_barbers=open_barbers,
            total_waiting=waiting_count,
            next_open_at=_next_open_day_at_open(
                local_date + timedelta(days=1), open_t, settings.weekly_off_day, tz
            ),
        )

    if settings.lunch_start is not None and settings.lunch_end is not None:
        lunch_s = parse_hhmm(settings.lunch_start)
        lunch_e = parse_hhmm(settings.lunch_end)
        if lunch_s <= local_time < lunch_e:
            return ShopStatusDTO(
                is_open=False,
                state="lunch_break",
                reason="Lunch break",
                open_barbers=open_barbers,
                total_waiting=waiting_count,
                next_open_at=_local_datetime(local_date, lunch_e, tz).astimezone(UTC),
            )

    return ShopStatusDTO(
        is_open=True,
        state="open",
        reason=None,
        open_barbers=open_barbers,
        total_waiting=waiting_count,
        next_open_at=None,
    )


def find_expired_no_show_ids(
    entries: Sequence[QueueEntryDTO],
    late_grace_minutes: int,
    now: datetime,
    *,
    barbers: Sequence[BarberDTO] | None = None,
) -> list[int]:
    """Return IDs of waiting bookings past grace unless the chair is busy in_progress."""
    now_utc = ensure_utc(now)
    grace = timedelta(minutes=late_grace_minutes)
    busy_barber_ids = {
        e.barber_id for e in entries if e.state == "in_progress" and e.barber_id is not None
    }
    all_working_busy = False
    if barbers is not None:
        open_barber_ids = {b.id for b in barbers if b.active and b.status != "off"}
        all_working_busy = bool(open_barber_ids) and open_barber_ids.issubset(busy_barber_ids)

    expired: list[int] = []
    for entry in entries:
        if (
            entry.type == "booked"
            and entry.state == "waiting"
            and entry.booked_time is not None
            and now_utc > ensure_utc(entry.booked_time) + grace
        ):
            if entry.barber_id is not None and entry.barber_id in busy_barber_ids:
                continue
            if entry.barber_id is None and all_working_busy:
                continue
            expired.append(entry.id)
    return expired


def is_same_local_day(dt: datetime, reference: datetime, timezone_name: str) -> bool:
    """Return True if dt and reference fall on the same calendar date in timezone_name."""
    tz = ZoneInfo(timezone_name)
    return ensure_utc(dt).astimezone(tz).date() == ensure_utc(reference).astimezone(tz).date()


def _intervals_overlap(
    a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime
) -> bool:
    return a_start < b_end and b_start < a_end


def validate_booking_window(
    settings: ShopSettingsDTO,
    booked_time: datetime,
    duration_minutes: int,
    now: datetime,
) -> None:
    """Ensure a slot is between today and the last bookable day, not in the past, and
    inside that day's open non-lunch hours (and not on the weekly off day)."""
    tz = ZoneInfo(settings.timezone)
    now_utc = ensure_utc(now)
    slot_start = ensure_utc(booked_time)
    slot_end = slot_start + timedelta(minutes=duration_minutes)

    local_now = now_utc.astimezone(tz)
    local_start = slot_start.astimezone(tz)
    local_end = slot_end.astimezone(tz)
    day = local_start.date()

    if day < local_now.date():
        raise NotTodayError("Booked date is in the past")

    if day > last_bookable_day(settings, now_utc):
        raise TooFarAheadError(
            f"Bookings are only allowed up to {settings.max_booking_days_ahead} days ahead"
        )

    if slot_start < now_utc:
        raise ValidationError("Booked time cannot be in the past")

    if is_weekly_off(settings, day):
        raise ShopClosedError("Shop is closed for weekly off day")

    open_dt = _local_datetime(day, parse_hhmm(settings.open_time), tz)
    close_dt = _local_datetime(day, parse_hhmm(settings.close_time), tz)
    if local_start < open_dt or local_end > close_dt:
        raise ShopClosedError("Requested slot is outside shop opening hours")

    if settings.lunch_start is not None and settings.lunch_end is not None:
        lunch_s = _local_datetime(day, parse_hhmm(settings.lunch_start), tz)
        lunch_e = _local_datetime(day, parse_hhmm(settings.lunch_end), tz)
        if _intervals_overlap(local_start, local_end, lunch_s, lunch_e):
            raise ShopClosedError("Requested slot overlaps the lunch break")


def _active_busy_interval(
    entry: QueueEntryDTO, now_utc: datetime
) -> tuple[datetime, datetime] | None:
    if entry.state == "in_progress":
        start = ensure_utc(entry.started_at) if entry.started_at is not None else now_utc
        end = max(now_utc, start + timedelta(minutes=entry.duration_minutes))
        return now_utc, end
    if entry.state == "waiting" and entry.type == "booked" and entry.booked_time is not None:
        start = ensure_utc(entry.booked_time)
        return start, start + timedelta(minutes=entry.duration_minutes)
    return None


def check_slot_available(
    barbers: Sequence[BarberDTO],
    active_entries: Sequence[QueueEntryDTO],
    booked_time: datetime,
    duration_minutes: int,
    now: datetime,
    target_barber_id: int | None = None,
) -> bool:
    """Return True if the requested slot has capacity for target_barber_id (or anyone)."""
    now_utc = ensure_utc(now)
    slot_start = ensure_utc(booked_time)
    slot_end = slot_start + timedelta(minutes=duration_minutes)

    eligible_barbers = [b for b in barbers if b.active and b.status != "off"]
    if target_barber_id is not None:
        if not any(b.id == target_barber_id for b in eligible_barbers):
            return False
        for entry in active_entries:
            if entry.barber_id != target_barber_id:
                continue
            interval = _active_busy_interval(entry, now_utc)
            if interval is not None and _intervals_overlap(
                slot_start, slot_end, interval[0], interval[1]
            ):
                return False
        return True

    if not eligible_barbers:
        return False

    eligible_ids = {b.id for b in eligible_barbers}
    busy_barbers: set[int] = set()
    anyone_overlaps = 0

    for entry in active_entries:
        interval = _active_busy_interval(entry, now_utc)
        if interval is None or not _intervals_overlap(
            slot_start, slot_end, interval[0], interval[1]
        ):
            continue
        if entry.barber_id is None:
            anyone_overlaps += 1
        elif entry.barber_id in eligible_ids:
            busy_barbers.add(entry.barber_id)

    return len(busy_barbers) + anyone_overlaps < len(eligible_barbers)


def find_free_slots(
    settings: ShopSettingsDTO,
    barbers: Sequence[BarberDTO],
    active_entries: Sequence[QueueEntryDTO],
    duration_minutes: int,
    now: datetime,
    target_barber_id: int | None = None,
    step_minutes: int = 15,
    on_date: date | None = None,
) -> list[TimeSlotDTO]:
    """Return available booking slots on `on_date` (default today) at `step_minutes` steps.

    `barbers` must already be the barbers available that day (see `barbers_available_on`).
    """
    if step_minutes <= 0 or duration_minutes <= 0:
        raise ValidationError("step_minutes and duration_minutes must be positive")

    tz = ZoneInfo(settings.timezone)
    now_utc = ensure_utc(now)
    local_now = now_utc.astimezone(tz)
    local_date = on_date if on_date is not None else local_now.date()

    if local_date < local_now.date() or local_date > last_bookable_day(settings, now_utc):
        return []
    if is_weekly_off(settings, local_date):
        return []

    open_dt = _local_datetime(local_date, parse_hhmm(settings.open_time), tz)
    close_dt = _local_datetime(local_date, parse_hhmm(settings.close_time), tz)

    # Start at opening time or the next `step_minutes` boundary after `local_now`.
    if local_now <= open_dt:
        cursor = open_dt
    else:
        minutes_since_open = ceil((local_now - open_dt).total_seconds() / 60)
        snapped = ((minutes_since_open + step_minutes - 1) // step_minutes) * step_minutes
        cursor = open_dt + timedelta(minutes=snapped)

    slots: list[TimeSlotDTO] = []
    step = timedelta(minutes=step_minutes)
    dur = timedelta(minutes=duration_minutes)

    while cursor + dur <= close_dt:
        candidate_utc = cursor.astimezone(UTC)
        try:
            validate_booking_window(settings, candidate_utc, duration_minutes, now_utc)
        except (ShopClosedError, NotTodayError, TooFarAheadError, ValidationError):
            cursor += step
            continue

        if check_slot_available(
            barbers=barbers,
            active_entries=active_entries,
            booked_time=candidate_utc,
            duration_minutes=duration_minutes,
            now=now_utc,
            target_barber_id=target_barber_id,
        ):
            slots.append(TimeSlotDTO(start_time=candidate_utc, end_time=candidate_utc + dur))

        cursor += step

    return slots


def _advance_past_lunch(
    cursor: datetime,
    duration_minutes: int,
    settings: ShopSettingsDTO,
) -> datetime:
    """Advance cursor by duration_minutes, skipping over today's lunch break if needed."""
    tz = ZoneInfo(settings.timezone)
    local_cursor = ensure_utc(cursor).astimezone(tz)
    dur = timedelta(minutes=duration_minutes)

    if settings.lunch_start is not None and settings.lunch_end is not None:
        lunch_s = _local_datetime(local_cursor.date(), parse_hhmm(settings.lunch_start), tz)
        lunch_e = _local_datetime(local_cursor.date(), parse_hhmm(settings.lunch_end), tz)
        if lunch_s <= local_cursor < lunch_e or local_cursor < lunch_s < local_cursor + dur:
            local_cursor = lunch_e

    return (local_cursor + dur).astimezone(UTC)


def estimate_wait_times(
    settings: ShopSettingsDTO,
    barbers: Sequence[BarberDTO],
    active_entries: Sequence[QueueEntryDTO],
    now: datetime,
    target_barber_id: int | None = None,
) -> WaitTimeDTO:
    """Estimate current wait time per barber and overall."""
    now_utc = ensure_utc(now)
    active_barbers = [b for b in barbers if b.active]

    cursors: dict[int, datetime] = {}
    waiting_counts: dict[int, int] = {b.id: 0 for b in active_barbers}

    for barber in active_barbers:
        if barber.status == "off":
            continue
        cursor = now_utc
        for entry in active_entries:
            if entry.barber_id == barber.id and entry.state == "in_progress":
                started = ensure_utc(entry.started_at) if entry.started_at is not None else now_utc
                cursor = max(cursor, started + timedelta(minutes=entry.duration_minutes))

        assigned_waiting = sorted(
            (e for e in active_entries if e.barber_id == barber.id and e.state == "waiting"),
            key=lambda e: (
                0 if e.type == "booked" else 1,
                ensure_utc(e.booked_time)
                if e.booked_time is not None
                else ensure_utc(e.created_at),
                ensure_utc(e.created_at),
                e.id,
            ),
        )
        for entry in assigned_waiting:
            waiting_counts[barber.id] += 1
            if entry.type == "booked" and entry.booked_time is not None:
                cursor = max(cursor, ensure_utc(entry.booked_time))
            cursor = _advance_past_lunch(cursor, entry.duration_minutes, settings)

        cursors[barber.id] = cursor

    # Distribute "anyone" waiting entries greedily onto the earliest-free non-off barber.
    anyone_waiting = sorted(
        (e for e in active_entries if e.barber_id is None and e.state == "waiting"),
        key=lambda e: (
            0 if e.type == "booked" else 1,
            ensure_utc(e.booked_time) if e.booked_time is not None else ensure_utc(e.created_at),
            ensure_utc(e.created_at),
            e.id,
        ),
    )
    available_barbers = [b for b in active_barbers if b.status != "off"]
    for entry in anyone_waiting:
        if not available_barbers:
            break
        chosen = min(
            available_barbers,
            key=lambda b: (cursors[b.id], 0 if b.status == "open" else 1, b.id),
        )
        waiting_counts[chosen.id] += 1
        start_at = cursors[chosen.id]
        if entry.type == "booked" and entry.booked_time is not None:
            start_at = max(start_at, ensure_utc(entry.booked_time))
        cursors[chosen.id] = _advance_past_lunch(start_at, entry.duration_minutes, settings)

    barber_waits: list[BarberWaitTimeDTO] = []
    for barber in active_barbers:
        if barber.status == "off":
            assigned_only = sum(
                1 for e in active_entries if e.barber_id == barber.id and e.state == "waiting"
            )
            barber_waits.append(
                BarberWaitTimeDTO(
                    barber_id=barber.id,
                    barber_name=barber.name,
                    status=barber.status,
                    waiting_count=assigned_only,
                    estimated_wait_minutes=0,
                    next_free_at=None,
                )
            )
            continue

        free_at = cursors[barber.id]
        wait_mins = max(0, ceil((free_at - now_utc).total_seconds() / 60))
        barber_waits.append(
            BarberWaitTimeDTO(
                barber_id=barber.id,
                barber_name=barber.name,
                status=barber.status,
                waiting_count=waiting_counts[barber.id],
                estimated_wait_minutes=wait_mins,
                next_free_at=free_at,
            )
        )

    if target_barber_id is not None:
        target = next((b for b in barber_waits if b.barber_id == target_barber_id), None)
        if target is not None:
            return WaitTimeDTO(
                estimated_wait_minutes=target.estimated_wait_minutes,
                next_free_at=target.next_free_at,
                barbers=barber_waits,
            )

    working_waits = [b for b in barber_waits if b.status != "off"]
    if not working_waits:
        return WaitTimeDTO(estimated_wait_minutes=0, next_free_at=None, barbers=barber_waits)

    best = min(
        working_waits,
        key=lambda b: (0 if b.status == "open" else 1, b.estimated_wait_minutes, b.barber_id),
    )
    return WaitTimeDTO(
        estimated_wait_minutes=best.estimated_wait_minutes,
        next_free_at=best.next_free_at,
        barbers=barber_waits,
    )


def pick_next_entry_for_barber(
    barber_id: int,
    entries: Sequence[QueueEntryDTO],
    now: datetime,
    checkin_window_minutes: int = DEFAULT_BOOKING_CHECKIN_WINDOW_MINUTES,
) -> QueueEntryDTO | None:
    """Choose the next waiting entry for `barber_id` using booked-first priority."""
    now_utc = ensure_utc(now)
    eligible = [e for e in entries if e.state == "waiting" and e.barber_id in (barber_id, None)]

    due_cutoff = now_utc + timedelta(minutes=checkin_window_minutes)
    due_bookings = sorted(
        (
            e
            for e in eligible
            if e.type == "booked"
            and e.booked_time is not None
            and ensure_utc(e.booked_time) <= due_cutoff
        ),
        key=lambda e: (
            0 if e.barber_id == barber_id else 1,
            ensure_utc(e.booked_time),  # type: ignore[arg-type]
            ensure_utc(e.created_at),
            e.id,
        ),
    )
    if due_bookings:
        return due_bookings[0]

    walk_ins = sorted(
        (e for e in eligible if e.type == "walk_in"),
        key=lambda e: (ensure_utc(e.created_at), e.id),
    )
    return walk_ins[0] if walk_ins else None


def order_queue_entries(entries: Sequence[QueueEntryDTO]) -> list[QueueEntryDTO]:
    """Order active queue entries: in_progress, then waiting bookings, then walk-ins."""

    def _sort_key(entry: QueueEntryDTO) -> tuple[int, datetime, datetime, int]:
        if entry.state == "in_progress":
            started = (
                ensure_utc(entry.started_at) if entry.started_at else ensure_utc(entry.created_at)
            )
            return (0, started, ensure_utc(entry.created_at), entry.id)
        if entry.type == "booked" and entry.booked_time is not None:
            return (1, ensure_utc(entry.booked_time), ensure_utc(entry.created_at), entry.id)
        return (2, ensure_utc(entry.created_at), ensure_utc(entry.created_at), entry.id)

    return sorted(entries, key=_sort_key)
