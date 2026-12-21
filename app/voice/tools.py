"""Agent tools: thin adapters over `app.queue.service` (docs/conversation-design.md, section 4).

Rules enforced here, in code, whatever the LLM does:
- The caller's phone number comes only from `CallContext`; no tool takes it as an argument.
- Results are built field by field, so phone numbers and other customers' data never reach
  the LLM.
- Barber and service names are free text, matched against the live lists (never enums).
- Dates are resolved here: only YYYY-MM-DD between today and the shop's last bookable day.
- Writes need a read-back first: `book_slot` only after `check_availability` found the same
  slot (same day) in an earlier caller turn; `cancel_my_booking` only after `get_my_booking`
  showed it.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field
from pydantic import ValidationError as ArgsError

from app.queue.service import (
    BarberDTO,
    BarberOnLeaveError,
    BookingCreate,
    BookingDTO,
    CallbackCreate,
    ConflictError,
    NotTodayError,
    QueueError,
    QueueService,
    ServiceDTO,
    ShopClosedError,
    ShopSettingsDTO,
    SlotTakenError,
    TooFarAheadError,
    ValidationError,
)
from app.voice.context import CallContext, SlotKey
from app.voice.llm import ToolCall, ToolSpec

ToolResultData = dict[str, object]

_TIME_PATTERN = re.compile(r"^\s*(\d{1,2})[:.](\d{2})\s*$")
_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_LONG_DIGITS = re.compile(r"\d{6,}")
_ANYONE = {"", "any", "anyone", "anybody", "ആരായാലും", "ആരെങ്കിലും"}
_MAX_NEAREST = 2
_MAX_FREE_DAYS = 3


def _err(code: str, **extra: object) -> ToolResultData:
    return {"error": code, **extra}


# --- Arguments (validated before any service call; CLAUDE.md section 13) ---


class _Args(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class _NoArgs(_Args):
    pass


class _WaitArgs(_Args):
    barber_name: str | None = Field(default=None, max_length=80)


class _SlotArgs(_Args):
    service_name: str = Field(min_length=1, max_length=80)
    time: str = Field(min_length=3, max_length=8)
    date: str | None = Field(default=None, max_length=20)
    barber_name: str | None = Field(default=None, max_length=80)


class _CancelArgs(_Args):
    date: str | None = Field(default=None, max_length=20)
    time: str | None = Field(default=None, max_length=8)


class _CallbackArgs(_Args):
    reason: str = Field(min_length=1, max_length=200)


_STR = {"type": "string"}
_BARBER = {"type": "string", "description": "Barber name as listed; omit for anyone."}
_SERVICE = {"type": "string", "description": "Service name as listed."}
_TIME = {"type": "string", "description": "Time, 24-hour HH:MM."}
_DATE = {
    "type": "string",
    "description": "Date YYYY-MM-DD taken from the calendar in your instructions; omit for today.",
}


def _params(props: dict[str, object], required: list[str]) -> dict[str, object]:
    return {"type": "object", "properties": props, "required": required}


TOOL_SPECS: list[ToolSpec] = [
    ToolSpec(
        "get_shop_status",
        "Whole shop only: open, lunch break or off, and how many are waiting. "
        "For one barber, use get_wait_time with barber_name.",
        _params({}, []),
    ),
    ToolSpec(
        "get_wait_time",
        "Current wait for one barber, or for anyone if barber_name is omitted.",
        _params({"barber_name": _BARBER}, []),
    ),
    ToolSpec(
        "check_availability",
        "Check if a service can be booked on a day (today if date is omitted) at a time. "
        "Does not book.",
        _params(
            {"service_name": _SERVICE, "date": _DATE, "time": _TIME, "barber_name": _BARBER},
            ["service_name", "time"],
        ),
    ),
    ToolSpec(
        "book_slot",
        "Save a booking. Only after check_availability found it free, you read back day, "
        "time, barber and service, and the caller clearly said yes.",
        _params(
            {"service_name": _SERVICE, "date": _DATE, "time": _TIME, "barber_name": _BARBER},
            ["service_name", "time"],
        ),
    ),
    ToolSpec(
        "get_my_booking",
        "Look up the caller's bookings from today onwards (the caller's number is known "
        "automatically).",
        _params({}, []),
    ),
    ToolSpec(
        "cancel_my_booking",
        "Cancel one of the caller's bookings. Only after reading it back and the caller said "
        "yes. Pass date and time only if the caller has more than one booking.",
        _params({"date": _DATE, "time": _TIME}, []),
    ),
    ToolSpec(
        "create_callback",
        "Ask the barber to call the caller back. Short reason in Malayalam; no phone numbers.",
        _params({"reason": _STR}, ["reason"]),
    ),
]


class QueueTools:
    """Runs one tool call against the queue service for one call context."""

    def __init__(self, service: QueueService, clock: Callable[[], datetime]) -> None:
        self._service = service
        self._clock = clock
        self._handlers: dict[str, Callable[[CallContext, dict[str, object]], ToolResultData]] = {
            "get_shop_status": self._get_shop_status,
            "get_wait_time": self._get_wait_time,
            "check_availability": self._check_availability,
            "book_slot": self._book_slot,
            "get_my_booking": self._get_my_booking,
            "cancel_my_booking": self._cancel_my_booking,
            "create_callback": self._create_callback,
        }

    @property
    def specs(self) -> list[ToolSpec]:
        return TOOL_SPECS

    def list_barbers(self) -> list[BarberDTO]:
        return self._service.list_barbers()

    def list_services(self) -> list[ServiceDTO]:
        return self._service.list_services()

    def shop_settings(self) -> ShopSettingsDTO:
        return self._service.get_shop_settings()

    def run(self, ctx: CallContext, call: ToolCall) -> ToolResultData:
        handler = self._handlers.get(call.name)
        if handler is None:
            return _err("unknown_tool")
        try:
            return handler(ctx, call.args)
        except ArgsError:
            return _err("invalid_arguments")
        except QueueError:
            return _err("system_error")

    def create_fallback_callback(self, ctx: CallContext, reason: str) -> bool:
        """Used by the agent's fallback path, without the LLM."""
        if ctx.caller_phone is None:
            return False
        self._service.create_callback(
            CallbackCreate(customer_phone=ctx.caller_phone, reason=reason[:200])
        )
        return True

    # --- Read tools ---

    def _get_shop_status(self, _ctx: CallContext, args: dict[str, object]) -> ToolResultData:
        _NoArgs.model_validate(args)
        status = self._service.get_shop_status()
        tz = self._tz()
        result: ToolResultData = {
            "state": status.state,
            "open_barbers": status.open_barbers,
            "total_waiting": status.total_waiting,
        }
        if status.next_open_at is not None:
            result["next_open_day"] = self._day_label(status.next_open_at, tz)
            result["next_open_time"] = _hhmm(status.next_open_at, tz)
        return result

    def _get_wait_time(self, _ctx: CallContext, args: dict[str, object]) -> ToolResultData:
        parsed = _WaitArgs.model_validate(args)
        barber, error = self._resolve_barber(parsed.barber_name, None)
        if error:
            return error
        wait = self._service.get_wait_time(barber_id=barber.id if barber else None)
        barbers = [b for b in wait.barbers if barber is None or b.barber_id == barber.id]
        return {
            "estimated_wait_minutes": wait.estimated_wait_minutes,
            "barbers": [
                {
                    "name": b.barber_name,
                    "status": b.status,
                    "waiting_count": b.waiting_count,
                    "estimated_wait_minutes": b.estimated_wait_minutes,
                }
                for b in barbers
            ],
        }

    def _check_availability(self, ctx: CallContext, args: dict[str, object]) -> ToolResultData:
        parsed = _SlotArgs.model_validate(args)
        resolved = self._resolve_slot(parsed)
        if isinstance(resolved, dict):
            return resolved
        service, barber, day, hhmm, start = resolved
        starts = self._free_starts(service, barber, day)
        view = _slot_view(service, day, self._today(), hhmm, barber)
        if start in starts:
            ctx.checked_slots[_slot_key(service, day, hhmm, barber)] = ctx.turn
            return {"available": True, **view}
        return {"available": False, "nearest_times": self._nearest(starts, start), **view}

    def _get_my_booking(self, ctx: CallContext, args: dict[str, object]) -> ToolResultData:
        _NoArgs.model_validate(args)
        if ctx.caller_phone is None:
            return _err("caller_id_hidden")
        tz, today = self._tz(), self._today()
        bookings = [
            b for b in self._service.get_bookings_by_phone(ctx.caller_phone) if b.state == "waiting"
        ]
        if not bookings:
            return _err("no_booking")
        for booking in bookings:
            ctx.seen_bookings[_booking_key(booking, tz)] = (booking.id, ctx.turn)
        return {"bookings": [_booking_view(b, tz, today) for b in bookings]}

    # --- Write tools ---

    def _book_slot(self, ctx: CallContext, args: dict[str, object]) -> ToolResultData:
        parsed = _SlotArgs.model_validate(args)
        if ctx.caller_phone is None:
            return _err("caller_id_hidden")
        resolved = self._resolve_slot(parsed)
        if isinstance(resolved, dict):
            return resolved
        service, barber, day, hhmm, start = resolved
        checked_turn = ctx.checked_slots.get(_slot_key(service, day, hhmm, barber))
        if checked_turn is None or checked_turn >= ctx.turn:
            return _err(
                "not_confirmed",
                hint="Call check_availability, read the slot back and wait for the caller's yes.",
            )
        try:
            booking = self._service.create_booking(
                BookingCreate(
                    customer_phone=ctx.caller_phone,
                    barber_id=barber.id if barber else None,
                    service_id=service.id,
                    booked_time=start,
                )
            )
        except SlotTakenError:
            starts = self._free_starts(service, barber, day)
            return _err("slot_taken", nearest_times=self._nearest(starts, start))
        except QueueError as exc:
            return self._booking_error(exc)
        view = _booking_view(booking, self._tz(), self._today())
        if booking.duplicate:
            return {"already_booked": True, **view}
        return {"booked": True, **view}

    def _cancel_my_booking(self, ctx: CallContext, args: dict[str, object]) -> ToolResultData:
        parsed = _CancelArgs.model_validate(args)
        if ctx.caller_phone is None:
            return _err("caller_id_hidden")
        shown = {key: bid for key, (bid, turn) in ctx.seen_bookings.items() if turn < ctx.turn}
        if not shown:
            return _err(
                "not_confirmed", hint="Call get_my_booking, read it back and wait for a yes."
            )
        booking_id = _pick_booking(shown, parsed)
        if booking_id is None:
            today = self._today()
            return _err("which_booking", bookings=[_key_view(k, today) for k in sorted(shown)])
        try:
            cancelled = self._service.cancel_booking(booking_id)
        except QueueError:
            return _err("no_booking")
        ctx.seen_bookings = {k: v for k, v in ctx.seen_bookings.items() if v[0] != booking_id}
        return {"cancelled": True, **_booking_view(cancelled, self._tz(), self._today())}

    def _create_callback(self, ctx: CallContext, args: dict[str, object]) -> ToolResultData:
        parsed = _CallbackArgs.model_validate(args)
        if ctx.caller_phone is None:
            return _err("caller_id_hidden")
        reason = _LONG_DIGITS.sub("…", parsed.reason)
        self._service.create_callback(
            CallbackCreate(customer_phone=ctx.caller_phone, reason=reason)
        )
        return {"created": True}

    # --- Helpers ---

    def _now(self) -> datetime:
        now = self._clock()
        return now.replace(tzinfo=UTC) if now.tzinfo is None else now

    def _tz(self) -> ZoneInfo:
        return ZoneInfo(self._service.get_shop_settings().timezone)

    def _today(self) -> date:
        return self._now().astimezone(self._tz()).date()

    def _resolve_day(self, value: str | None) -> date | ToolResultData:
        """A YYYY-MM-DD date between today and the last bookable day; omitted = today."""
        settings = self._service.get_shop_settings()
        today = self._now().astimezone(ZoneInfo(settings.timezone)).date()
        if value is None or not value.strip():
            return today
        if not _DATE_PATTERN.match(value):
            return _err("unclear_date")
        try:
            day = date.fromisoformat(value)
        except ValueError:
            return _err("unclear_date")
        if day < today:
            return _err("unclear_date", today=today.isoformat())
        if day > today + timedelta(days=settings.max_booking_days_ahead):
            return _err("too_far_ahead", max_days=settings.max_booking_days_ahead)
        return day

    def _resolve_barber(
        self, name: str | None, day: date | None
    ) -> tuple[BarberDTO | None, ToolResultData | None]:
        """Match a barber. With `day`, also check leave that day (live status only today)."""
        if name is None or name.casefold() in _ANYONE:
            return None, None
        barbers = self._service.list_barbers()
        match = _match_name(name, barbers)
        if match is None:
            return None, _err("unknown_barber", valid_barbers=[b.name for b in barbers])
        if day is not None and day in self._leave_days(match.id):
            return None, _err(
                "barber_on_leave", barber_name=match.name, free_days=self._free_days(match.id)
            )
        if (day is None or day == self._today()) and match.status == "off":
            return None, _err("barber_off", barber_name=match.name)
        return match, None

    def _leave_days(self, barber_id: int) -> set[date]:
        return {leave.date for leave in self._service.list_leave(barber_id=barber_id)}

    def _free_days(self, barber_id: int) -> list[ToolResultData]:
        """The barber's next bookable days (not on leave, not the weekly off), at most 3."""
        settings = self._service.get_shop_settings()
        today, leave = self._today(), self._leave_days(barber_id)
        days: list[ToolResultData] = []
        for offset in range(settings.max_booking_days_ahead + 1):
            day = today + timedelta(days=offset)
            off = settings.weekly_off_day is not None and day.weekday() == settings.weekly_off_day
            if day not in leave and not off:
                days.append({"date": day.isoformat(), "day": _day_label(day, today)})
            if len(days) == _MAX_FREE_DAYS:
                break
        return days

    def _resolve_slot(
        self, args: _SlotArgs
    ) -> tuple[ServiceDTO, BarberDTO | None, date, str, datetime] | ToolResultData:
        services = self._service.list_services()
        service = _match_name(args.service_name, services)
        if service is None:
            return _err("unknown_service", valid_services=[s.name for s in services])
        day = self._resolve_day(args.date)
        if isinstance(day, dict):
            return day
        barber, error = self._resolve_barber(args.barber_name, day)
        if error:
            return error
        hhmm = _normalise_time(args.time)
        if hhmm is None:
            return _err("unclear_time")
        settings = self._service.get_shop_settings()
        tz = ZoneInfo(settings.timezone)
        now_local = self._now().astimezone(tz)
        start_local = datetime.combine(day, time.fromisoformat(hhmm), tz)
        start = start_local.astimezone(UTC)
        if start_local < now_local:
            return {
                **_err("time_passed", now=now_local.strftime("%H:%M")),
                "nearest_times": self._nearest(self._free_starts(service, barber, day), start),
            }
        closed = _closed_reason(settings, start_local, service.duration_minutes)
        if closed:
            nearest = self._nearest(self._free_starts(service, barber, day), start)
            return {**closed, "nearest_times": nearest}
        return service, barber, day, hhmm, start

    def _free_starts(
        self, service: ServiceDTO, barber: BarberDTO | None, day: date
    ) -> list[datetime]:
        """Real free start times that day, so the LLM never has to make one up."""
        slots = self._service.find_free_slots(
            service_id=service.id, barber_id=barber.id if barber else None, on_date=day
        )
        return [s.start_time for s in slots]

    def _nearest(self, starts: list[datetime], wanted: datetime) -> list[str]:
        tz = self._tz()
        closest = sorted(starts, key=lambda s: abs((s - wanted).total_seconds()))[:_MAX_NEAREST]
        return [_hhmm(s, tz) for s in sorted(closest)]

    def _day_label(self, moment: datetime, tz: ZoneInfo) -> str:
        return _day_label(moment.astimezone(tz).date(), self._now().astimezone(tz).date())

    def _booking_error(self, exc: QueueError) -> ToolResultData:
        if isinstance(exc, NotTodayError):
            return _err("unclear_date")
        if isinstance(exc, TooFarAheadError):
            max_days = self._service.get_shop_settings().max_booking_days_ahead
            return _err("too_far_ahead", max_days=max_days)
        if isinstance(exc, BarberOnLeaveError):
            return _err("barber_on_leave")
        if isinstance(exc, ShopClosedError):
            return _err("shop_closed")
        if isinstance(exc, ValidationError):
            return _err("time_passed")
        if isinstance(exc, ConflictError) and "off" in exc.message:
            return _err("barber_off")
        return _err("system_error")


# --- Pure helpers ---


def _normalise_time(value: str) -> str | None:
    match = _TIME_PATTERN.match(value)
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        return None
    return f"{hour:02d}:{minute:02d}"


def _match_name[T: (BarberDTO, ServiceDTO)](name: str, items: list[T]) -> T | None:
    """Case-insensitive exact match, else a unique match on the first word of the name."""
    wanted = " ".join(name.casefold().split())
    exact = [i for i in items if " ".join(i.name.casefold().split()) == wanted]
    if exact:
        return exact[0]
    first_word = [i for i in items if i.name.casefold().split()[:1] == [wanted]]
    return first_word[0] if len(first_word) == 1 else None


def _hhmm(moment: datetime, tz: ZoneInfo) -> str:
    return moment.astimezone(tz).strftime("%H:%M")


def _day_label(day: date, today: date) -> str:
    """ "today", "tomorrow" or the English weekday; the prompt calendar maps it to Malayalam."""
    if day == today:
        return "today"
    if day == today + timedelta(days=1):
        return "tomorrow"
    return day.strftime("%A")


def _slot_key(service: ServiceDTO, day: date, hhmm: str, barber: BarberDTO | None) -> SlotKey:
    return (service.id, day.isoformat(), hhmm, barber.id if barber else None)


def _slot_view(
    service: ServiceDTO, day: date, today: date, hhmm: str, barber: BarberDTO | None
) -> ToolResultData:
    return {
        "service_name": service.name,
        "date": day.isoformat(),
        "day": _day_label(day, today),
        "time": hhmm,
        "barber_name": barber.name if barber else "anyone",
    }


def _booking_key(booking: BookingDTO, tz: ZoneInfo) -> str:
    return booking.booked_time.astimezone(tz).strftime("%Y-%m-%d %H:%M")


def _key_view(key: str, today: date) -> ToolResultData:
    day_iso, hhmm = key.split(" ")
    return {"date": day_iso, "day": _day_label(date.fromisoformat(day_iso), today), "time": hhmm}


def _pick_booking(shown: dict[str, int], args: _CancelArgs) -> int | None:
    """The one shown booking the caller means, or None when it is not clear which."""
    keys = list(shown)
    if args.date:
        keys = [k for k in keys if k.split(" ")[0] == args.date.strip()]
    if args.time is not None:
        wanted = _normalise_time(args.time)
        keys = [k for k in keys if k.split(" ")[1] == wanted]
    return shown[keys[0]] if len(keys) == 1 else None


def _booking_view(booking: BookingDTO, tz: ZoneInfo, today: date) -> ToolResultData:
    """Only what the caller may hear. Never the phone number."""
    day = booking.booked_time.astimezone(tz).date()
    return {
        "barber_name": booking.barber_name or "anyone",
        "service_name": booking.service_name,
        "date": day.isoformat(),
        "day": _day_label(day, today),
        "time": _hhmm(booking.booked_time, tz),
    }


def _closed_reason(
    settings: ShopSettingsDTO, start: datetime, duration_minutes: int
) -> ToolResultData | None:
    hours = {"open_time": settings.open_time, "close_time": settings.close_time}
    if settings.weekly_off_day is not None and start.weekday() == settings.weekly_off_day:
        return _err("shop_closed", reason="weekly_off")
    end = start + timedelta(minutes=duration_minutes)
    day, tz = start.date(), start.tzinfo
    open_at = datetime.combine(day, time.fromisoformat(settings.open_time), tz)
    close_at = datetime.combine(day, time.fromisoformat(settings.close_time), tz)
    if start < open_at or end > close_at:
        return _err("shop_closed", reason="outside_hours", **hours)
    if settings.lunch_start and settings.lunch_end:
        lunch_s = datetime.combine(day, time.fromisoformat(settings.lunch_start), tz)
        lunch_e = datetime.combine(day, time.fromisoformat(settings.lunch_end), tz)
        if start < lunch_e and end > lunch_s:
            return _err(
                "shop_closed",
                reason="lunch_break",
                lunch_start=settings.lunch_start,
                lunch_end=settings.lunch_end,
            )
    return None
