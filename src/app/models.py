"""Declarative models: the schema description used to build SQL statements.

They mirror migrations/versions/0001_initial.py (checked by tests/integration/test_models.py).
Use them only in statements such as
``update(User).where(...).values(balance=User.balance - n).returning(...)``. Never load
objects and change balance or status attributes in Python (constitution XI).
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.domain import GenerationStatus


class Base(DeclarativeBase):
    pass


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("balance >= 0", name="users_balance_non_negative"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    balance: Mapped[int] = mapped_column(BigInteger, server_default="0")


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (CheckConstraint("amount > 0", name="payments_amount_positive"),)

    payment_id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    amount: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = _created_at()


class Generation(Base):
    __tablename__ = "generations"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'done', 'failed')", name="generations_status_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(Text, server_default=GenerationStatus.PENDING.value)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LedgerEntry(Base):
    __tablename__ = "ledger"
    __table_args__ = (
        CheckConstraint("type IN ('topup', 'charge', 'refund')", name="ledger_type_valid"),
        CheckConstraint(
            "(type = 'topup' AND amount > 0"
            " AND payment_id IS NOT NULL AND generation_id IS NULL)"
            " OR (type = 'charge' AND amount < 0"
            " AND generation_id IS NOT NULL AND payment_id IS NULL)"
            " OR (type = 'refund' AND amount > 0"
            " AND generation_id IS NOT NULL AND payment_id IS NULL)",
            name="ledger_type_sign_reference",
        ),
        Index(
            "ledger_topup_once_per_payment",
            "payment_id",
            unique=True,
            postgresql_where=text("type = 'topup'"),
        ),
        Index(
            "ledger_charge_once_per_generation",
            "generation_id",
            unique=True,
            postgresql_where=text("type = 'charge'"),
        ),
        Index(
            "ledger_refund_once_per_generation",
            "generation_id",
            unique=True,
            postgresql_where=text("type = 'refund'"),
        ),
        Index("ledger_user_history", "user_id", text("id DESC")),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    type: Mapped[str] = mapped_column(Text)
    amount: Mapped[int] = mapped_column(BigInteger)
    payment_id: Mapped[str | None] = mapped_column(Text, ForeignKey("payments.payment_id"))
    generation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("generations.id"))
    created_at: Mapped[datetime] = _created_at()
