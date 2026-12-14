"""Initial queue schema (shop_settings, barbers, services, customers, queue_entries, callbacks)

Revision ID: 0001
Revises:
Create Date: 2026-12-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "shop_settings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("timezone", sa.Text(), nullable=False),
        sa.Column("open_time", sa.Text(), nullable=False),
        sa.Column("close_time", sa.Text(), nullable=False),
        sa.Column("lunch_start", sa.Text(), nullable=True),
        sa.Column("lunch_end", sa.Text(), nullable=True),
        sa.Column("weekly_off_day", sa.Integer(), nullable=True),
        sa.Column("late_grace_minutes", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_shop_settings_single_row"),
        sa.CheckConstraint("open_time < close_time", name="ck_shop_settings_open_before_close"),
        sa.CheckConstraint(
            "(lunch_start IS NULL AND lunch_end IS NULL) OR "
            "(lunch_start IS NOT NULL AND lunch_end IS NOT NULL AND lunch_start < lunch_end)",
            name="ck_shop_settings_lunch_window",
        ),
        sa.CheckConstraint(
            "weekly_off_day IS NULL OR (weekly_off_day BETWEEN 0 AND 6)",
            name="ck_shop_settings_weekly_off_day",
        ),
        sa.CheckConstraint("late_grace_minutes >= 0", name="ck_shop_settings_grace_non_negative"),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_table(
        "barbers",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('open', 'break', 'off')", name="ck_barbers_status"),
        sa.CheckConstraint("active IN (0, 1)", name="ck_barbers_active"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_barbers_active", "barbers", ["active"], unique=False)
    op.create_index(
        "uq_barbers_active_name",
        "barbers",
        [sa.text("lower(name)")],
        unique=True,
        sqlite_where=sa.text("active = 1"),
    )

    op.create_table(
        "services",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("duration_minutes", sa.Integer(), nullable=False),
        sa.Column("price_inr", sa.Integer(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("duration_minutes > 0", name="ck_services_duration_positive"),
        sa.CheckConstraint("price_inr >= 0", name="ck_services_price_non_negative"),
        sa.CheckConstraint("active IN (0, 1)", name="ck_services_active"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_services_active", "services", ["active"], unique=False)
    op.create_index(
        "uq_services_active_name",
        "services",
        [sa.text("lower(name)")],
        unique=True,
        sqlite_where=sa.text("active = 1"),
    )

    op.create_table(
        "customers",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("phone", sa.Text(), nullable=True),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("usual_barber_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["usual_barber_id"], ["barbers.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_customers_phone",
        "customers",
        ["phone"],
        unique=True,
        sqlite_where=sa.text("phone IS NOT NULL"),
    )

    op.create_table(
        "queue_entries",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("customer_id", sa.Integer(), nullable=False),
        sa.Column("barber_id", sa.Integer(), nullable=True),
        sa.Column("service_id", sa.Integer(), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("booked_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_minutes", sa.Integer(), nullable=False),
        sa.Column("price_inr", sa.Integer(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("type IN ('booked', 'walk_in')", name="ck_queue_entries_type"),
        sa.CheckConstraint(
            "state IN ('waiting', 'in_progress', 'done', 'cancelled', 'no_show')",
            name="ck_queue_entries_state",
        ),
        sa.CheckConstraint(
            "(type = 'booked' AND booked_time IS NOT NULL) OR "
            "(type = 'walk_in' AND booked_time IS NULL)",
            name="ck_queue_entries_booked_time",
        ),
        sa.CheckConstraint("duration_minutes > 0", name="ck_queue_entries_duration_positive"),
        sa.CheckConstraint("price_inr >= 0", name="ck_queue_entries_price_non_negative"),
        sa.ForeignKeyConstraint(["barber_id"], ["barbers.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["service_id"], ["services.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_queue_entries_barber_state",
        "queue_entries",
        ["barber_id", "state", "booked_time"],
        unique=False,
    )
    op.create_index(
        "ix_queue_entries_customer_state",
        "queue_entries",
        ["customer_id", "state"],
        unique=False,
    )
    op.create_index(
        "ix_queue_entries_state_created",
        "queue_entries",
        ["state", "created_at"],
        unique=False,
    )

    op.create_table(
        "callbacks",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("customer_id", sa.Integer(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("resolved", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("resolved IN (0, 1)", name="ck_callbacks_resolved"),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_callbacks_resolved_created",
        "callbacks",
        ["resolved", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_callbacks_resolved_created", table_name="callbacks")
    op.drop_table("callbacks")
    op.drop_index("ix_queue_entries_state_created", table_name="queue_entries")
    op.drop_index("ix_queue_entries_customer_state", table_name="queue_entries")
    op.drop_index("ix_queue_entries_barber_state", table_name="queue_entries")
    op.drop_table("queue_entries")
    op.drop_index("uq_customers_phone", table_name="customers")
    op.drop_table("customers")
    op.drop_index("uq_services_active_name", table_name="services")
    op.drop_index("ix_services_active", table_name="services")
    op.drop_table("services")
    op.drop_index("uq_barbers_active_name", table_name="barbers")
    op.drop_index("ix_barbers_active", table_name="barbers")
    op.drop_table("barbers")
    op.drop_table("shop_settings")
