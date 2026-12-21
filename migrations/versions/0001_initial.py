"""Начальная схема: пользователи, переговорные, брони, ключи идемпотентности.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-21
"""

from __future__ import annotations

from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

SEED_USERS = (
    ("alice", "alice-secret", "employee"),
    ("bob", "bob-secret", "employee"),
    ("admin", "admin-secret", "admin"),
)


def upgrade() -> None:
    # btree_gist нужен для EXCLUDE по паре (равенство, пересечение диапазонов).
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")

    op.create_table(
        "users",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("username", sa.String(64), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("role", sa.String(16), nullable=False, server_default="employee"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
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
        sa.CheckConstraint("role IN ('employee', 'admin')", name="role_allowed"),
    )

    op.create_table(
        "resources",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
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
        sa.CheckConstraint("capacity > 0", name="capacity_positive"),
    )
    op.create_index("ix_resources_is_active_id", "resources", ["is_active", "id"])

    op.create_table(
        "bookings",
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
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("comment", sa.String(500), nullable=True),
        sa.Column("calendar_data_stale", sa.Boolean(), nullable=False, server_default="false"),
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
        sa.CheckConstraint("ends_at > starts_at", name="ends_after_starts"),
        sa.CheckConstraint(
            "status IN ('pending', 'confirmed', 'cancelled')",
            name="status_allowed",
        ),
    )

    # Главная гарантия: в одной переговорке активные брони не пересекаются.
    # Условие WHERE исключает отменённые — отмена освобождает слот.
    # Диапазон полуоткрытый '[)', поэтому 10:00-11:00 и 11:00-12:00 не конфликтуют.
    op.execute(
        """
        ALTER TABLE bookings
        ADD CONSTRAINT bookings_no_overlap
        EXCLUDE USING gist (
            resource_id WITH =,
            tstzrange(starts_at, ends_at, '[)') WITH &&
        )
        WHERE (status <> 'cancelled')
        """
    )

    op.create_index("ix_bookings_user_id_starts_at", "bookings", ["user_id", "starts_at"])
    op.create_index("ix_bookings_resource_id_starts_at", "bookings", ["resource_id", "starts_at"])
    op.create_index("ix_bookings_created_at", "bookings", ["created_at"])
    op.create_index("ix_bookings_status_created_at", "bookings", ["status", "created_at"])

    op.create_table(
        "idempotency_keys",
        sa.Column("key", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column(
            "booking_id",
            sa.BigInteger(),
            sa.ForeignKey("bookings.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index("ix_idempotency_keys_booking_id", "idempotency_keys", ["booking_id"])

    _seed_users()


def _seed_users() -> None:
    """Учебные учётные записи из брифа. Пароли хешируются здесь же."""
    from app.security import hash_password

    bind = op.get_bind()
    now = datetime.now(timezone.utc)
    for username, password, role in SEED_USERS:
        bind.execute(
            sa.text(
                """
                INSERT INTO users (username, password_hash, role, is_active,
                                   created_at, updated_at)
                VALUES (:username, :password_hash, :role, true, :now, :now)
                ON CONFLICT (username) DO NOTHING
                """
            ),
            {
                "username": username,
                "password_hash": hash_password(password),
                "role": role,
                "now": now,
            },
        )


def downgrade() -> None:
    op.drop_table("idempotency_keys")
    op.drop_table("bookings")
    op.drop_table("resources")
    op.drop_table("users")
