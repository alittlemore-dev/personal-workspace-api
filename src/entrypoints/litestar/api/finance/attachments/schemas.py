from datetime import datetime
from uuid import UUID

from litestar.datastructures.upload_file import UploadFile
from pydantic import ConfigDict, Field

from core.files.enums import FilePurpose
from core.files.schemas import FileUploadParams
from core.finance.attachments.schemas import (
    FinanceAttachment,
    FinanceAttachmentTarget,
    UploadFinanceAttachmentParams,
)
from entrypoints.litestar.api.schemas import CamelCaseSchema
from infra.config.constants import constants


class FinanceAttachmentResponse(CamelCaseSchema):
    request_id: str = Field(
        description="Original upload request UUID in compact hexadecimal form.",
        examples=["41c7694802984bbcb25d33a671861288"],
    )
    id: str = Field(
        description="Private file identifier.",
        examples=["4e92d4de561f4bc7a3eed227868952db"],
    )
    name: str = Field(description="Original filename.", examples=["receipt.pdf"])
    mime_type: str = Field(description="Stored MIME type.", examples=["application/pdf"])
    size_bytes: int = Field(description="File size in bytes.", examples=[4096])

    @classmethod
    def from_domain_schema(cls, attachment: FinanceAttachment) -> FinanceAttachmentResponse:
        return cls(
            request_id=attachment.request_id.hex,
            id=attachment.file.id,
            name=attachment.file.name,
            mime_type=attachment.file.mime_type,
            size_bytes=attachment.file.size_bytes,
        )


class FinanceAttachmentsResponse(CamelCaseSchema):
    files: list[FinanceAttachmentResponse] = Field(description="Files in upload order.")

    @classmethod
    def from_domain_schema(cls, files: list[FinanceAttachment]) -> FinanceAttachmentsResponse:
        return cls(files=[FinanceAttachmentResponse.from_domain_schema(file) for file in files])


class FinanceAttachmentUploadRequest(CamelCaseSchema):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    request_id: UUID = Field(
        description="Keep this UUID when retrying this upload to the same operation.",
        examples=["41c7694802984bbcb25d33a671861288"],
    )
    file: UploadFile = Field(
        description="A private image, PDF, XLSX, ODS or UTF-8 CSV, up to 20 MiB.",
    )

    async def to_domain_schema(
        self,
        target: FinanceAttachmentTarget,
        file_id: str,
        now: datetime,
    ) -> UploadFinanceAttachmentParams:
        return UploadFinanceAttachmentParams(
            target=target,
            config=constants.finance.attachments,
            request_id=self.request_id,
            now=now,
            data=FileUploadParams(
                id=file_id,
                purpose=FilePurpose.ATTACHMENT,
                name=self.file.filename,
                original_name=self.file.filename,
                mime_type=self.file.content_type or "application/octet-stream",
                content=await self.file.read(
                    constants.files.attachment_max_size_bytes + 1,
                ),
            ),
        )
