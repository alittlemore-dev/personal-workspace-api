from dataclasses import dataclass

from core.files.clients import PrivateFileClient, PrivateFileRollbackRegistrar
from core.files.file_name_generators import FileNameGenerator
from core.files.processors import FileContentProcessor
from core.files.storages import FileStorage
from core.finance.attachments.schemas import (
    FinanceAttachment,
    FinanceAttachmentContent,
    FinanceAttachmentSelectionParams,
    FinanceAttachmentTarget,
    UploadFinanceAttachmentParams,
)
from core.finance.attachments.storages import FinanceAttachmentStorage
from core.finance.storages import FinanceStorage


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceAttachmentsUseCase:
    storage: FinanceAttachmentStorage
    files: FileStorage
    client: PrivateFileClient
    processor: FileContentProcessor
    rollback: PrivateFileRollbackRegistrar
    names: FileNameGenerator
    finance: FinanceStorage

    async def list_files(self, target: FinanceAttachmentTarget) -> list[FinanceAttachment]:
        attachments = await self.storage.get_attachments(target)
        attachments.check_access(target)
        return attachments.listing()

    async def upload(self, params: UploadFinanceAttachmentParams) -> FinanceAttachment:
        params.validate()
        await self.finance.lock_tracker(owner_username=params.target.owner_username)
        attachments = await self.storage.get_attachments(params.target)
        attachments.check_access(params.target)
        previous = attachments.previous(params)
        if previous is not None:
            return FinanceAttachment(request_id=params.request_id, file=previous)
        data = self.processor.process(params=params.data)
        path = self.names(folder=params.config.folder, file_extension=data.file_extension)
        file = await self.files.create_file(
            namespace=params.config.namespace,
            file=params.metadata(path, data.mime_type),
        )
        await self.storage.attach(attachments.operation, params.request_id, file.id)
        await self.client.upload_file(
            content=data.content,
            object_name=file.relative_path,
            content_type=file.mime_type,
        )
        self.rollback.register_new_object(object_name=file.relative_path)
        return FinanceAttachment(request_id=params.request_id, file=file)

    async def download(self, params: FinanceAttachmentSelectionParams) -> FinanceAttachmentContent:
        attachments = await self.storage.get_attachments(params.target)
        attachments.check_access(params.target)
        file = attachments.get(params.file_id)
        return FinanceAttachmentContent(
            file=file,
            content=self.client.stream_file(object_name=file.relative_path),
        )

    async def delete(self, params: FinanceAttachmentSelectionParams) -> tuple[str, ...]:
        await self.finance.lock_tracker(owner_username=params.target.owner_username)
        attachments = await self.storage.get_attachments(params.target)
        attachments.check_access(params.target)
        file = attachments.get(params.file_id)
        await self.files.lock_files(namespace=file.namespace, file_ids=frozenset({file.id}))
        await self.storage.detach(attachments.operation, file.id)
        if await self.files.file_has_usages(namespace=file.namespace, file_id=file.id):
            return ()
        await self.files.delete_file(namespace=file.namespace, file_id=file.id)
        return (file.relative_path,)
