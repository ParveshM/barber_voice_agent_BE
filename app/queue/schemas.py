"""Pydantic schemas (DTOs) for the queue service and future REST/tool boundaries."""

from datetime import date, datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

BarberStatus = Literal["open", "break", "off"]
ShopState = Literal["open", "lunch_break", "closed", "weekly_off"]
QueueEntryType = Literal["booked", "walk_in"]
QueueEntryState = Literal["waiting", "in_progress", "done", "cancelled", "no_show"]

E164_PHONE_PATTERN = r"^\+[1-9][0-9]{7,14}$"
HHMM_PATTERN = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"


def _validate_timezone(value: str) -> str:
    try:
        ZoneInfo(value)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Unknown timezone: {value}") from exc
    return value


class _StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ShopStatusDTO(BaseModel):
    is_open: bool
    state: ShopState
    reason: str | None = None
    open_barbers: int = Field(ge=0)
    total_waiting: int = Field(ge=0)
    next_open_at: datetime | None = None


class ShopSettingsDTO(BaseModel):
    timezone: str
    open_time: str
    close_time: str
    lunch_start: str | None = None
    lunch_end: str | None = None
    weekly_off_day: int | None = Field(default=None, ge=0, le=6)
    late_grace_minutes: int = Field(ge=0, le=180)
    max_booking_days_ahead: int = Field(default=7, ge=0, le=30)
    updated_at: datetime


class ShopSettingsUpdate(_StrictInput):
    timezone: str | None = None
    open_time: str | None = Field(default=None, pattern=HHMM_PATTERN)
    close_time: str | None = Field(default=None, pattern=HHMM_PATTERN)
    lunch_start: str | None = Field(default=None, pattern=HHMM_PATTERN)
    lunch_end: str | None = Field(default=None, pattern=HHMM_PATTERN)
    weekly_off_day: int | None = Field(default=None, ge=0, le=6)
    late_grace_minutes: int | None = Field(default=None, ge=0, le=180)
    max_booking_days_ahead: int | None = Field(default=None, ge=0, le=30)

    @field_validator("timezone")
    @classmethod
    def _check_timezone(cls, value: str | None) -> str | None:
        if value is not None:
            return _validate_timezone(value)
        return value

    @model_validator(mode="after")
    def _require_any_field(self) -> "ShopSettingsUpdate":
        if not self.model_fields_set:
            raise ValueError("At least one setting field must be provided")
        return self


class BarberDTO(BaseModel):
    id: int = Field(ge=1)
    name: str
    status: BarberStatus
    active: bool


class BarberCreate(_StrictInput):
    name: str = Field(min_length=1, max_length=80)
    status: BarberStatus = "open"


class BarberUpdate(_StrictInput):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    active: bool | None = None

    @model_validator(mode="after")
    def _require_any_field(self) -> "BarberUpdate":
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided")
        return self


class BarberStatusUpdate(_StrictInput):
    status: BarberStatus


class BarberLeaveDTO(BaseModel):
    barber_id: int = Field(ge=1)
    date: date
    reason: str | None = None
    created_at: datetime


class BarberLeaveCreate(_StrictInput):
    date: date
    reason: str | None = Field(default=None, min_length=1, max_length=80)


class ServiceDTO(BaseModel):
    id: int = Field(ge=1)
    name: str
    duration_minutes: int = Field(ge=1)
    price_inr: int = Field(ge=0)
    active: bool


class ServiceCreate(_StrictInput):
    name: str = Field(min_length=1, max_length=80)
    duration_minutes: int = Field(ge=1, le=480)
    price_inr: int = Field(ge=0)


class ServiceUpdate(_StrictInput):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    duration_minutes: int | None = Field(default=None, ge=1, le=480)
    price_inr: int | None = Field(default=None, ge=0)
    active: bool | None = None

    @model_validator(mode="after")
    def _require_any_field(self) -> "ServiceUpdate":
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided")
        return self


class QueueEntryDTO(BaseModel):
    id: int = Field(ge=1)
    customer_id: int = Field(ge=1)
    customer_phone: str | None = None
    customer_name: str | None = None
    barber_id: int | None = Field(default=None, ge=1)
    barber_name: str | None = None
    service_id: int = Field(ge=1)
    service_name: str
    type: QueueEntryType
    booked_time: datetime | None = None
    duration_minutes: int = Field(ge=1)
    price_inr: int = Field(ge=0)
    state: QueueEntryState
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class BookingDTO(BaseModel):
    id: int = Field(ge=1)
    customer_id: int = Field(ge=1)
    customer_phone: str
    customer_name: str | None = None
    barber_id: int | None = Field(default=None, ge=1)
    barber_name: str | None = None
    service_id: int = Field(ge=1)
    service_name: str
    booked_time: datetime
    duration_minutes: int = Field(ge=1)
    price_inr: int = Field(ge=0)
    state: QueueEntryState
    duplicate: bool = False
    created_at: datetime


class BookingCreate(_StrictInput):
    customer_phone: str = Field(pattern=E164_PHONE_PATTERN)
    customer_name: str | None = Field(default=None, min_length=1, max_length=80)
    barber_id: int | None = Field(default=None, ge=1)
    service_id: int = Field(ge=1)
    booked_time: datetime


class WalkInCreate(_StrictInput):
    customer_phone: str | None = Field(default=None, pattern=E164_PHONE_PATTERN)
    customer_name: str | None = Field(default=None, min_length=1, max_length=80)
    barber_id: int | None = Field(default=None, ge=1)
    service_id: int = Field(ge=1)


class NextCustomerRequest(_StrictInput):
    barber_id: int = Field(ge=1)


class NextCustomerResponse(BaseModel):
    completed_entry: QueueEntryDTO | None = None
    started_entry: QueueEntryDTO | None = None


class BarberWaitTimeDTO(BaseModel):
    barber_id: int = Field(ge=1)
    barber_name: str
    status: BarberStatus
    waiting_count: int = Field(ge=0)
    estimated_wait_minutes: int = Field(ge=0)
    next_free_at: datetime | None = None


class WaitTimeDTO(BaseModel):
    estimated_wait_minutes: int = Field(ge=0)
    next_free_at: datetime | None = None
    barbers: list[BarberWaitTimeDTO]


class CallbackDTO(BaseModel):
    id: int = Field(ge=1)
    customer_id: int = Field(ge=1)
    customer_phone: str | None = None
    customer_name: str | None = None
    reason: str
    resolved: bool
    created_at: datetime
    resolved_at: datetime | None = None


class CallbackCreate(_StrictInput):
    customer_phone: str = Field(pattern=E164_PHONE_PATTERN)
    customer_name: str | None = Field(default=None, min_length=1, max_length=80)
    reason: str = Field(min_length=1, max_length=200)


class TimeSlotDTO(BaseModel):
    start_time: datetime
    end_time: datetime


class BarberLeaveResult(BaseModel):
    leave: BarberLeaveDTO
    affected_bookings: list[BookingDTO]
