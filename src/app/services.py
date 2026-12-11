"""Business operations. Each takes the request's session and never commits.

Every data change is a single SQL statement computed by PostgreSQL (constitution XI): no
reading a value into Python, changing it and writing it back.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain import (
    InsufficientCredits,
    PaymentConflict,
    PaymentDetails,
    PaymentReplay,
    compare_payment,
)
from app.models import Generation, LedgerEntry, Payment, User


@dataclass(frozen=True)
class TopupResult:
    credited: bool
    balance: int


async def topup(
    session: AsyncSession, user_id: uuid.UUID, payment_id: str, amount: int
) -> TopupResult:
    # The user row must exist for the foreign keys; created only by a topup (FR-005).
    await session.execute(pg_insert(User).values(id=user_id).on_conflict_do_nothing())
    # The unique payment_id serializes concurrent replays: a second INSERT waits for the
    # first transaction and then does nothing (research.md R4).
    inserted = (
        await session.execute(
            pg_insert(Payment)
            .values(payment_id=payment_id, user_id=user_id, amount=amount)
            .on_conflict_do_nothing()
            .returning(Payment.payment_id)
        )
    ).scalar_one_or_none()
    if inserted is None:
        existing = (
            await session.execute(
                select(Payment.user_id, Payment.amount).where(Payment.payment_id == payment_id)
            )
        ).one()
        replay = compare_payment(
            PaymentDetails(existing.user_id, existing.amount), PaymentDetails(user_id, amount)
        )
        if replay is PaymentReplay.CONFLICT:
            # Raising rolls the request transaction back, including a just-created user.
            raise PaymentConflict("payment_id was already used with a different user_id or amount")
        balance = (
            await session.execute(select(User.balance).where(User.id == user_id))
        ).scalar_one()
        return TopupResult(credited=False, balance=balance)
    balance = (
        await session.execute(
            update(User)
            .where(User.id == user_id)
            .values(balance=User.balance + amount)
            .returning(User.balance)
        )
    ).scalar_one()
    await session.execute(
        insert(LedgerEntry).values(
            user_id=user_id, type="topup", amount=amount, payment_id=payment_id
        )
    )
    return TopupResult(credited=True, balance=balance)


@dataclass(frozen=True)
class GenerationResult:
    id: uuid.UUID
    user_id: uuid.UUID
    status: str
    balance: int


async def start_generation(
    session: AsyncSession, user_id: uuid.UUID, cost: int
) -> GenerationResult:
    # One conditional UPDATE both checks and charges: concurrent requests queue on the row
    # lock and each re-checks `balance >= cost` after the previous one commits
    # (research.md R5). No row means not enough credits or no such user; nothing is written.
    balance = (
        await session.execute(
            update(User)
            .where(User.id == user_id, User.balance >= cost)
            .values(balance=User.balance - cost)
            .returning(User.balance)
        )
    ).scalar_one_or_none()
    if balance is None:
        raise InsufficientCredits("not enough credits to start a generation")
    generation = (
        await session.execute(
            insert(Generation).values(user_id=user_id).returning(Generation.id, Generation.status)
        )
    ).one()
    await session.execute(
        insert(LedgerEntry).values(
            user_id=user_id, type="charge", amount=-cost, generation_id=generation.id
        )
    )
    return GenerationResult(
        id=generation.id, user_id=user_id, status=generation.status, balance=balance
    )


@dataclass(frozen=True)
class CompleteResult:
    id: uuid.UUID
    user_id: uuid.UUID
    status: str


async def complete_generation(
    session: AsyncSession, generation_id: uuid.UUID, ok: bool
) -> CompleteResult:
    new_status = "done" if ok else "failed"
    # Only a pending generation moves: concurrent completes queue on the row lock and the
    # later ones find it no longer pending (research.md R6).
    user_id = (
        await session.execute(
            update(Generation)
            .where(Generation.id == generation_id, Generation.status == "pending")
            .values(status=new_status, updated_at=func.now())
            .returning(Generation.user_id)
        )
    ).scalar_one()
    return CompleteResult(id=generation_id, user_id=user_id, status=new_status)
