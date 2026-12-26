from uuid import UUID

from sqlalchemy import CheckConstraint, ColumnElement, ForeignKey, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, declared_attr, mapped_column

from core.finance.attachments.enums import FinanceOperationKind
from core.finance.attachments.schemas import FinanceOperation
from infra.postgresql.models.base import BaseModel, TableArgs
from infra.postgresql.models.files import FileModel
from infra.postgresql.models.finance import FinanceTransactionModel
from infra.postgresql.models.finance_assets import AssetMovementModel


class FinanceAttachmentModel(BaseModel):
    file_id: Mapped[str] = mapped_column(ForeignKey(FileModel.id), primary_key=True)
    request_id: Mapped[UUID] = mapped_column(Uuid)
    transaction_id: Mapped[str | None] = mapped_column(ForeignKey(FinanceTransactionModel.id))
    movement_id: Mapped[str | None] = mapped_column(ForeignKey(AssetMovementModel.id))

    @classmethod
    def belongs_to(cls, operation: FinanceOperation) -> ColumnElement[bool]:
        column = (
            cls.movement_id
            if operation.kind == FinanceOperationKind.MOVEMENT
            else cls.transaction_id
        )
        return column == operation.operation_id

    @declared_attr.directive
    @classmethod
    def __table_args__(cls) -> TableArgs:
        return (
            CheckConstraint(
                cls.transaction_id.is_(None) != cls.movement_id.is_(None),
                name="finance_attachment_one_operation",
            ),
            UniqueConstraint(
                cls.transaction_id,
                cls.request_id,
                name="finance_attachment_transaction_request",
            ),
            UniqueConstraint(
                cls.movement_id,
                cls.request_id,
                name="finance_attachment_movement_request",
            ),
        )
