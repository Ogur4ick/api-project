"""Расширение «Повторяющиеся брони»: серия и её вхождения.

Revision ID: 0002_recurring
Revises: 0001_initial
Create Date: 2026-12-22
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002_recurring"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "booking_series",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "resource_id",
            sa.BigInteger(),
            sa.ForeignKey("resources.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("weekday", sa.SmallInteger(), nullable=False),
        sa.Column("local_start_time", sa.Time(), nullable=False),
        sa.Column("local_end_time", sa.Time(), nullable=False),
        sa.Column("frequency", sa.String(16), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_until", sa.Date(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("comment", sa.String(500), nullable=True),
        sa.Column(
            "skipped_dates",
            postgresql.JSONB(),
            nullable=False,
            server_default="[]",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        # Правила расписания продублированы в БД: сервис — не единственный,
        # кто может писать в таблицу, а некорректное правило ломает генерацию.
        sa.CheckConstraint("weekday BETWEEN 0 AND 6", name="ck_booking_series_weekday"),
        sa.CheckConstraint("valid_until >= valid_from", name="ck_booking_series_period"),
        sa.CheckConstraint("local_end_time > local_start_time", name="ck_booking_series_time"),
        sa.CheckConstraint("status IN ('active', 'cancelled')", name="ck_booking_series_status"),
        sa.CheckConstraint(
            "frequency IN ('weekly', 'biweekly')", name="ck_booking_series_frequency"
        ),
    )
    op.create_index(
        "ix_booking_series_user_id_created_at",
        "booking_series",
        ["user_id", "created_at"],
    )
    op.create_index(
        "ix_booking_series_resource_id_weekday",
        "booking_series",
        ["resource_id", "weekday"],
    )

    op.create_table(
        "booking_series_occurrences",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "series_id",
            sa.BigInteger(),
            sa.ForeignKey("booking_series.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "booking_id",
            sa.BigInteger(),
            sa.ForeignKey("bookings.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("occurs_on", sa.Date(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        # Одно вхождение на дату: повторный проход генератора не создаст дубль.
        sa.UniqueConstraint("series_id", "occurs_on", name="uq_booking_series_occurrence"),
    )
    op.create_index(
        "ix_booking_series_occurrences_booking_id",
        "booking_series_occurrences",
        ["booking_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_booking_series_occurrences_booking_id",
        table_name="booking_series_occurrences",
    )
    op.drop_table("booking_series_occurrences")
    op.drop_index("ix_booking_series_resource_id_weekday", table_name="booking_series")
    op.drop_index("ix_booking_series_user_id_created_at", table_name="booking_series")
    op.drop_table("booking_series")
