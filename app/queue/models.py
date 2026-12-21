"""SQLAlchemy ORM models for the queue database (see docs/data-model.md)."""

from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.queue.db import utc_now


class Base(DeclarativeBase):
    """Base class for all queue module ORM models."""


class ShopSettings(Base):
    """Single-row dynamic shop configuration table."""

    __tablename__ = "shop_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_shop_settings_single_row"),
        CheckConstraint("open_time < close_time", name="ck_shop_settings_open_before_close"),
        CheckConstraint(
            "(lunch_start IS NULL AND lunch_end IS NULL) OR "
            "(lunch_start IS NOT NULL AND lunch_end IS NOT NULL AND lunch_start < lunch_end)",
            name="ck_shop_settings_lunch_window",
        ),
        CheckConstraint(
            "weekly_off_day IS NULL OR (weekly_off_day BETWEEN 0 AND 6)",
            name="ck_shop_settings_weekly_off_day",
        ),
        CheckConstraint("late_grace_minutes >= 0", name="ck_shop_settings_grace_non_negative"),
        CheckConstraint(
            "max_booking_days_ahead BETWEEN 0 AND 30",
            name="ck_shop_settings_max_booking_days_ahead",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    timezone: Mapped[str] = mapped_column(Text, nullable=False, default="Asia/Kolkata")
    open_time: Mapped[str] = mapped_column(Text, nullable=False)
    close_time: Mapped[str] = mapped_column(Text, nullable=False)
    lunch_start: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    lunch_end: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    weekly_off_day: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    late_grace_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=15)
    max_booking_days_ahead: Mapped[int] = mapped_column(Integer, nullable=False, default=7)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class Barber(Base):
    """Shop barber with live status and soft-deactivation flag."""

    __tablename__ = "barbers"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'break', 'off')", name="ck_barbers_status"),
        CheckConstraint("active IN (0, 1)", name="ck_barbers_active"),
        Index("ix_barbers_active", "active"),
        Index(
            "uq_barbers_active_name",
            text("lower(name)"),
            unique=True,
            sqlite_where=text("active = 1"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="open")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class BarberLeave(Base):
    """One shop-local day a barber is away. Configuration, so removing it deletes the row."""

    __tablename__ = "barber_leaves"
    __table_args__ = (
        UniqueConstraint("barber_id", "leave_date", name="uq_barber_leaves_barber_date"),
        Index("ix_barber_leaves_date", "leave_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    barber_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("barbers.id", ondelete="RESTRICT"), nullable=False
    )
    leave_date: Mapped[date] = mapped_column(Date, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class Service(Base):
    """Shop service catalog entry with duration and price."""

    __tablename__ = "services"
    __table_args__ = (
        CheckConstraint("duration_minutes > 0", name="ck_services_duration_positive"),
        CheckConstraint("price_inr >= 0", name="ck_services_price_non_negative"),
        CheckConstraint("active IN (0, 1)", name="ck_services_active"),
        Index("ix_services_active", "active"),
        Index(
            "uq_services_active_name",
            text("lower(name)"),
            unique=True,
            sqlite_where=text("active = 1"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    price_inr: Mapped[int] = mapped_column(Integer, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class Customer(Base):
    """Caller or walk-in customer record keyed by E.164 phone when available."""

    __tablename__ = "customers"
    __table_args__ = (
        Index(
            "uq_customers_phone",
            "phone",
            unique=True,
            sqlite_where=text("phone IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    phone: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    name: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    usual_barber_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("barbers.id", ondelete="SET NULL"), nullable=True, default=None
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class QueueEntry(Base):
    """Append-only booking (today or a later day in the window) or walk-in queue entry."""

    __tablename__ = "queue_entries"
    __table_args__ = (
        CheckConstraint("type IN ('booked', 'walk_in')", name="ck_queue_entries_type"),
        CheckConstraint(
            "state IN ('waiting', 'in_progress', 'done', 'cancelled', 'no_show')",
            name="ck_queue_entries_state",
        ),
        CheckConstraint(
            "(type = 'booked' AND booked_time IS NOT NULL) OR "
            "(type = 'walk_in' AND booked_time IS NULL)",
            name="ck_queue_entries_booked_time",
        ),
        CheckConstraint("duration_minutes > 0", name="ck_queue_entries_duration_positive"),
        CheckConstraint("price_inr >= 0", name="ck_queue_entries_price_non_negative"),
        Index("ix_queue_entries_state_created", "state", "created_at"),
        Index("ix_queue_entries_barber_state", "barber_id", "state", "booked_time"),
        Index("ix_queue_entries_customer_state", "customer_id", "state"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    customer_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False
    )
    barber_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("barbers.id", ondelete="RESTRICT"), nullable=True, default=None
    )
    service_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("services.id", ondelete="RESTRICT"), nullable=False
    )
    type: Mapped[str] = mapped_column(Text, nullable=False)
    booked_time: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    price_inr: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False, default="waiting")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )


class Callback(Base):
    """Caller callback request created when the caller asks for a barber or AI falls back."""

    __tablename__ = "callbacks"
    __table_args__ = (
        CheckConstraint("resolved IN (0, 1)", name="ck_callbacks_resolved"),
        Index("ix_callbacks_resolved_created", "resolved", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    customer_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    resolved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )
