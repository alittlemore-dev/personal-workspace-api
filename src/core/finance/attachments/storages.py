from abc import ABC, abstractmethod
from uuid import UUID

from core.finance.attachments.schemas import (
    FinanceAttachments,
    FinanceAttachmentTarget,
    FinanceOperation,
)


class FinanceAttachmentStorage(ABC):
    @abstractmethod
    async def get_attachments(
        self,
        target: FinanceAttachmentTarget,
    ) -> FinanceAttachments: ...

    @abstractmethod
    async def attach(
        self,
        operation: FinanceOperation,
        request_id: UUID,
        file_id: str,
    ) -> None: ...

    @abstractmethod
    async def detach(self, operation: FinanceOperation, file_id: str) -> None: ...
