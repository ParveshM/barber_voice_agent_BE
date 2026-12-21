"""Bookings up to N days ahead (shop_settings.max_booking_days_ahead) and barber leave days

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # SQLite cannot add a CHECK constraint with ALTER TABLE; batch mode rebuilds the table.
    with op.batch_alter_table("shop_settings") as batch:
        batch.add_column(
            sa.Column(
                "max_booking_days_ahead",
                sa.Integer(),
                nullable=False,
                server_default=sa.text("7"),
            )
        )
        batch.create_check_constraint(
            "ck_shop_settings_max_booking_days_ahead",
            "max_booking_days_ahead BETWEEN 0 AND 30",
        )

    op.create_table(
        "barber_leaves",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("barber_id", sa.Integer(), nullable=False),
        sa.Column("leave_date", sa.Date(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["barber_id"], ["barbers.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("barber_id", "leave_date", name="uq_barber_leaves_barber_date"),
    )
    op.create_index("ix_barber_leaves_date", "barber_leaves", ["leave_date"])


def downgrade() -> None:
    op.drop_index("ix_barber_leaves_date", table_name="barber_leaves")
    op.drop_table("barber_leaves")
    with op.batch_alter_table("shop_settings") as batch:
        batch.drop_constraint("ck_shop_settings_max_booking_days_ahead", type_="check")
        batch.drop_column("max_booking_days_ahead")
