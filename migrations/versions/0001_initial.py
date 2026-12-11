"""Initial schema: users, payments, generations, ledger (see data-model.md).

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def _created_at() -> sa.Column[sa.DateTime]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("balance", sa.BigInteger(), nullable=False, server_default="0"),
        sa.CheckConstraint("balance >= 0", name="users_balance_non_negative"),
    )

    op.create_table(
        "payments",
        sa.Column("payment_id", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        _created_at(),
        sa.CheckConstraint("amount > 0", name="payments_amount_positive"),
    )

    op.create_table(
        "generations",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="pending"),
        _created_at(),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'done', 'failed')", name="generations_status_valid"
        ),
    )

    op.create_table(
        "ledger",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("payment_id", sa.Text(), sa.ForeignKey("payments.payment_id"), nullable=True),
        sa.Column("generation_id", sa.Uuid(), sa.ForeignKey("generations.id"), nullable=True),
        _created_at(),
        sa.CheckConstraint("type IN ('topup', 'charge', 'refund')", name="ledger_type_valid"),
        sa.CheckConstraint(
            "(type = 'topup' AND amount > 0"
            " AND payment_id IS NOT NULL AND generation_id IS NULL)"
            " OR (type = 'charge' AND amount < 0"
            " AND generation_id IS NOT NULL AND payment_id IS NULL)"
            " OR (type = 'refund' AND amount > 0"
            " AND generation_id IS NOT NULL AND payment_id IS NULL)",
            name="ledger_type_sign_reference",
        ),
    )
    op.create_index(
        "ledger_topup_once_per_payment",
        "ledger",
        ["payment_id"],
        unique=True,
        postgresql_where=sa.text("type = 'topup'"),
    )
    op.create_index(
        "ledger_charge_once_per_generation",
        "ledger",
        ["generation_id"],
        unique=True,
        postgresql_where=sa.text("type = 'charge'"),
    )
    op.create_index(
        "ledger_refund_once_per_generation",
        "ledger",
        ["generation_id"],
        unique=True,
        postgresql_where=sa.text("type = 'refund'"),
    )
    op.create_index("ledger_user_history", "ledger", ["user_id", sa.text("id DESC")])


def downgrade() -> None:
    op.drop_table("ledger")
    op.drop_table("generations")
    op.drop_table("payments")
    op.drop_table("users")
