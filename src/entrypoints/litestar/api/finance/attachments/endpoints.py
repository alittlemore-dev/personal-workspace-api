from dishka import FromDishka
from litestar import Controller, delete, get, post, status_codes
from litestar.di import NamedDependency, Provide
from litestar.response import Stream

from core.files.clients import PrivateFileObjectCleaner
from core.finance.attachments.schemas import (
    FinanceAttachmentSelectionParams,
    FinanceAttachmentTarget,
    UploadFinanceAttachmentParams,
)
from core.finance.attachments.use_cases import FinanceAttachmentsUseCase
from entrypoints.litestar.api.files.post_commit import register_private_object_cleanup
from entrypoints.litestar.api.files.responses import private_download
from entrypoints.litestar.api.finance.attachments.dependencies import (
    FinanceAttachmentUploadBody,
    provide_attachment_selection,
    provide_attachment_target,
    provide_attachment_upload,
)
from entrypoints.litestar.api.finance.attachments.responses import FINANCE_CONTENT_OPENAPI_RESPONSE
from entrypoints.litestar.api.finance.attachments.schemas import (
    FinanceAttachmentResponse,
    FinanceAttachmentsResponse,
)
from infra.config.constants import constants
from infra.post_commit_actions import PostCommitActions


class FinanceAttachmentsController(Controller):
    path = "/finance/attachments/{kind:str}/{operation_id:str}"
    tags = ["finance"]
    dependencies = {
        "target": Provide(provide_attachment_target, sync_to_thread=False),
        "selection": Provide(provide_attachment_selection, sync_to_thread=False),
    }
    response_headers = {
        constants.private_response.cache_control_header_name: (
            constants.private_response.no_store_header_value
        ),
    }

    @get(
        "",
        summary="List private operation attachments",
        description=(
            f"Read up to {constants.finance.attachments.max_files} files for an owned operation "
            "in any month. Personal API token "
            "permission: workspace.finance.read. Movements and linked payouts additionally "
            "require workspace.assets.read."
        ),
        opt={"pat_permissions": ("workspace.finance.read",), "error_statuses": (400, 404)},
    )
    async def list_files(
        self,
        use_case: FromDishka[FinanceAttachmentsUseCase],
        target: NamedDependency[FinanceAttachmentTarget],
    ) -> FinanceAttachmentsResponse:
        return FinanceAttachmentsResponse.from_domain_schema(await use_case.list_files(target))

    @post(
        "",
        status_code=status_codes.HTTP_201_CREATED,
        dependencies={"params": Provide(provide_attachment_upload)},
        request_max_body_size=constants.files.attachment_request_max_body_size_bytes,
        summary="Attach a private file to a saved operation",
        description=(
            "Upload one JPEG, PNG, WebP, GIF, PDF, XLSX, ODS or UTF-8 CSV of up to 20 MiB. "
            "A repeated requestId and identical file return the same metadata. A different "
            f"file under that requestId or exceeding {constants.finance.attachments.max_files} "
            "files returns 409. Personal API token "
            "permission: workspace.finance.create. Movements and linked payouts additionally "
            "require workspace.assets.create."
        ),
        opt={
            "pat_permissions": ("workspace.finance.create",),
            "upload_media_types": tuple(
                dict.fromkeys(constants.finance.attachment_media_types.values()),
            ),
            "error_statuses": (400, 404, 409, 413),
        },
    )
    async def upload_file(
        self,
        use_case: FromDishka[FinanceAttachmentsUseCase],
        # Litestar reads the handler's body metadata before resolving dependencies.
        data: FinanceAttachmentUploadBody,  # noqa: ARG002
        params: NamedDependency[UploadFinanceAttachmentParams],
    ) -> FinanceAttachmentResponse:
        return FinanceAttachmentResponse.from_domain_schema(await use_case.upload(params))

    @get(
        "/{file_id:str}",
        summary="Download a private operation attachment",
        description=(
            "Stream an owned file from any month. Personal API token permission: "
            "workspace.finance.read. Movements and linked payouts additionally require "
            "workspace.assets.read."
        ),
        opt={
            "pat_permissions": ("workspace.finance.read",),
            "binary_response": FINANCE_CONTENT_OPENAPI_RESPONSE,
            "error_statuses": (400, 404),
        },
    )
    async def download_file(
        self,
        use_case: FromDishka[FinanceAttachmentsUseCase],
        selection: NamedDependency[FinanceAttachmentSelectionParams],
    ) -> Stream:
        result = await use_case.download(selection)
        return private_download(result.content, result.file.original_name)

    @delete(
        "/{file_id:str}",
        status_code=status_codes.HTTP_204_NO_CONTENT,
        summary="Delete a private operation attachment",
        description=(
            "Remove one file without changing the operation. Personal API token permission: "
            "workspace.finance.delete. Movements and linked payouts additionally require "
            "workspace.assets.delete."
        ),
        opt={"pat_permissions": ("workspace.finance.delete",), "error_statuses": (400, 404)},
    )
    async def delete_file(
        self,
        use_case: FromDishka[FinanceAttachmentsUseCase],
        selection: NamedDependency[FinanceAttachmentSelectionParams],
        object_cleaner: FromDishka[PrivateFileObjectCleaner],
        post_commit_actions: FromDishka[PostCommitActions],
    ) -> None:
        objects = await use_case.delete(selection)
        register_private_object_cleanup(
            object_names=objects,
            object_cleaner=object_cleaner,
            post_commit_actions=post_commit_actions,
        )
