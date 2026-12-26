from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "finance_attachments__finance_attachment_model",
        sa.Column("file_id", sa.String(length=32), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("transaction_id", sa.String(length=32), nullable=True),
        sa.Column("movement_id", sa.String(length=32), nullable=True),
        sa.CheckConstraint(
            sa.column("transaction_id").is_(None) != sa.column("movement_id").is_(None),
            name="finance_attachment_one_operation",
        ),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["files__file_model.id"],
        ),
        sa.ForeignKeyConstraint(
            ["movement_id"],
            ["finance_assets__asset_movement_model.id"],
        ),
        sa.ForeignKeyConstraint(
            ["transaction_id"],
            ["finance__finance_transaction_model.id"],
        ),
        sa.PrimaryKeyConstraint("file_id"),
        sa.UniqueConstraint(
            "movement_id", "request_id", name="finance_attachment_movement_request"
        ),
        sa.UniqueConstraint(
            "transaction_id", "request_id", name="finance_attachment_transaction_request"
        ),
    )
    op.add_column(
        "finance__finance_transaction_model",
        sa.Column("receipt", postgresql.JSONB(), nullable=True),
    )


def downgrade() -> None:
    files = sa.table("finance_attachments__finance_attachment_model", sa.column("file_id"))
    transactions = sa.table(
        "finance__finance_transaction_model", sa.column("receipt", postgresql.JSONB())
    )
    revisions = sa.table(
        "finance__finance_transaction_revision_model", sa.column("previous_state", postgresql.JSONB())
    )
    has_details = sa.or_(
        sa.select(files.c.file_id).exists(),
        sa.exists().where(sa.func.jsonb_typeof(transactions.c.receipt) == "object"),
        sa.exists().where(sa.func.jsonb_typeof(revisions.c.previous_state["receipt"]) == "object"),
    )
    if op.get_bind().scalar(sa.select(has_details)):
        raise RuntimeError("Cannot downgrade with finance receipts or attachments")
    op.drop_column("finance__finance_transaction_model", "receipt")
    op.drop_table("finance_attachments__finance_attachment_model")
