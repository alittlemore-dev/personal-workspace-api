from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import and_, delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.files.types import Namespace
from core.finance.attachments.enums import FinanceOperationKind
from core.finance.attachments.schemas import (
    FinanceAttachments,
    FinanceAttachmentTarget,
    FinanceOperation,
)
from core.finance.attachments.storages import FinanceAttachmentStorage
from core.finance.exceptions import FinanceNotFoundError
from infra.postgresql.models.files import FileModel
from infra.postgresql.models.finance import (
    FinanceMonthModel,
    FinanceTrackerModel,
    FinanceTransactionModel,
)
from infra.postgresql.models.finance_assets import AssetMovementModel
from infra.postgresql.models.finance_attachments import FinanceAttachmentModel


@dataclass(kw_only=True)
class FinanceAttachmentsDatabaseStorage(FinanceAttachmentStorage):
    session: AsyncSession
    namespace: Namespace

    async def get_attachments(
        self,
        target: FinanceAttachmentTarget,
    ) -> FinanceAttachments:
        if target.kind == FinanceOperationKind.MOVEMENT:
            movement_id = await self.session.scalar(
                select(AssetMovementModel.id)
                .join(FinanceTrackerModel)
                .where(
                    FinanceTrackerModel.owner_username == target.owner_username,
                    AssetMovementModel.id == target.operation_id,
                ),
            )
            if movement_id is None:
                raise FinanceNotFoundError
            operation = FinanceOperation(kind=target.kind, operation_id=movement_id)
        else:
            tx = FinanceTransactionModel
            movement = AssetMovementModel
            result = await self.session.execute(
                select(tx.id, tx.managed_by_assets, movement.id)
                .select_from(tx)
                .join(FinanceMonthModel, FinanceMonthModel.id == tx.month_id)
                .join(FinanceTrackerModel, FinanceTrackerModel.id == FinanceMonthModel.tracker_id)
                .outerjoin(
                    movement,
                    and_(
                        movement.transaction_id == tx.id,
                        movement.tracker_id == FinanceTrackerModel.id,
                    ),
                )
                .where(
                    FinanceTrackerModel.owner_username == target.owner_username,
                    tx.id == target.operation_id,
                ),
            )
            row = result.one_or_none()
            if row is None:
                raise FinanceNotFoundError
            transaction_id, managed_by_assets, movement_id = row
            operation = FinanceOperation.from_transaction(
                transaction_id=transaction_id,
                managed_by_assets=managed_by_assets,
                movement_id=movement_id,
            )
        link = FinanceAttachmentModel
        files = await self.session.execute(
            select(link.request_id, FileModel)
            .join(FileModel, FileModel.id == link.file_id)
            .where(
                link.belongs_to(operation),
                FileModel.namespace == self.namespace,
            )
            .order_by(FileModel.created_at, FileModel.id),
        )
        return FinanceAttachments(
            operation=operation,
            files={request_id: file.to_domain_schema() for request_id, file in files},
        )

    async def attach(
        self,
        operation: FinanceOperation,
        request_id: UUID,
        file_id: str,
    ) -> None:
        self.session.add(
            FinanceAttachmentModel(
                transaction_id=operation.operation_id
                if operation.kind == FinanceOperationKind.TRANSACTION
                else None,
                movement_id=operation.operation_id
                if operation.kind == FinanceOperationKind.MOVEMENT
                else None,
                request_id=request_id,
                file_id=file_id,
            ),
        )
        await self.session.flush()

    async def detach(self, operation: FinanceOperation, file_id: str) -> None:
        link = FinanceAttachmentModel
        deleted = await self.session.scalar(
            delete(link)
            .where(
                link.file_id == file_id,
                link.belongs_to(operation),
            )
            .returning(link.file_id),
        )
        if deleted is None:
            raise FinanceNotFoundError
