from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from uuid import UUID

from core.files.enums import FilePurpose
from core.files.exceptions import InvalidFileDataError
from core.files.schemas import FileUploadParams, StoredFile
from core.files.types import Namespace
from core.finance.assets.exceptions import AssetPermissionError
from core.finance.attachments.enums import FinanceOperationKind
from core.finance.exceptions import FinanceConflictError, FinanceNotFoundError


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceAttachmentConfig:
    namespace: Namespace
    folder: str
    max_size_bytes: int
    max_name_length: int
    max_files: int


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceOperation:
    kind: FinanceOperationKind
    operation_id: str

    @classmethod
    def from_transaction(
        cls,
        *,
        transaction_id: str,
        managed_by_assets: bool,
        movement_id: str | None,
    ) -> FinanceOperation:
        if movement_id is not None:
            return cls(kind=FinanceOperationKind.MOVEMENT, operation_id=movement_id)
        if managed_by_assets:
            raise FinanceNotFoundError
        return cls(kind=FinanceOperationKind.TRANSACTION, operation_id=transaction_id)


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceAttachmentTarget:
    owner_username: str
    kind: FinanceOperationKind
    operation_id: str
    can_access_assets: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceAttachmentSelectionParams:
    target: FinanceAttachmentTarget
    file_id: str


@dataclass(frozen=True, slots=True, kw_only=True)
class UploadFinanceAttachmentParams:
    target: FinanceAttachmentTarget
    request_id: UUID
    data: FileUploadParams
    config: FinanceAttachmentConfig
    now: datetime

    def validate(self) -> None:
        self.data.validate_size(self.config.max_size_bytes)
        self.data.validate_name()
        name = self.data.original_name
        if (
            not self.data.content
            or not name.isprintable()
            or "/" in name
            or "\\" in name
            or len(name) > self.config.max_name_length
        ):
            raise InvalidFileDataError

    @property
    def content_hash(self) -> str:
        return sha256(self.data.content).hexdigest()

    def metadata(self, path: str, mime_type: str) -> StoredFile:
        return StoredFile(
            id=self.data.id,
            purpose=FilePurpose.ATTACHMENT,
            namespace=self.config.namespace,
            relative_path=path,
            name=self.data.name,
            original_name=self.data.original_name,
            original_sha256=self.content_hash,
            mime_type=mime_type,
            size_bytes=self.data.size_bytes,
            orphaned_at=None,
            created_at=self.now,
            updated_at=self.now,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceAttachment:
    request_id: UUID
    file: StoredFile


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceAttachments:
    operation: FinanceOperation
    files: dict[UUID, StoredFile]

    def listing(self) -> list[FinanceAttachment]:
        return [FinanceAttachment(request_id=key, file=file) for key, file in self.files.items()]

    def check_access(self, target: FinanceAttachmentTarget) -> None:
        if self.operation.kind == FinanceOperationKind.MOVEMENT and not target.can_access_assets:
            raise AssetPermissionError

    def previous(self, upload: UploadFinanceAttachmentParams) -> StoredFile | None:
        file = self.files.get(upload.request_id)
        if file is not None:
            if (
                file.original_name != upload.data.original_name
                or file.original_sha256 != upload.content_hash
            ):
                raise FinanceConflictError
            return file
        if len(self.files) >= upload.config.max_files:
            raise FinanceConflictError
        return None

    def get(self, file_id: str) -> StoredFile:
        for file in self.files.values():
            if file.id == file_id:
                return file
        raise FinanceNotFoundError


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceAttachmentContent:
    file: StoredFile
    content: AsyncIterator[bytes]
