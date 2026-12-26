from datetime import datetime
from typing import Annotated, TypeAlias

from backend_sdk import Principal
from backend_sdk.integrations.litestar import AuthContext
from dishka import FromDishka
from dishka.integrations.litestar import inject
from litestar import Request
from litestar.datastructures import State
from litestar.di import NamedDependency

from core.finance.attachments.enums import FinanceOperationKind
from core.finance.attachments.schemas import (
    FinanceAttachmentSelectionParams,
    FinanceAttachmentTarget,
    UploadFinanceAttachmentParams,
)
from core.generators import HexUuidIdGenerator
from entrypoints.litestar.api.finance.attachments.schemas import FinanceAttachmentUploadRequest
from entrypoints.litestar.api.parameters import api_multipart_body, api_path_parameter

FinanceAttachmentUploadBody: TypeAlias = Annotated[  # noqa: UP040
    FinanceAttachmentUploadRequest,
    api_multipart_body(
        title="Private attachment",
        description="Original file and an idempotency UUID for this operation.",
        examples=({"file": "receipt.pdf", "requestId": "41c7694802984bbcb25d33a671861288"},),
    ),
]


def provide_attachment_target(
    request: Request[Principal, AuthContext, State],
    kind: Annotated[
        FinanceOperationKind,
        api_path_parameter(
            name="kind",
            title="Operation kind",
            description="Transaction or asset movement. Linked payouts share the same files.",
            examples=("transaction", "movement"),
        ),
    ],
    operation_id: Annotated[
        str,
        api_path_parameter(
            name="operation_id",
            title="Operation identifier",
            description="Owned transaction or movement identifier.",
            examples=("4e92d4de561f4bc7a3eed227868952db",),
        ),
    ],
) -> FinanceAttachmentTarget:
    permission = {
        "POST": "workspace.assets.create",
        "DELETE": "workspace.assets.delete",
    }.get(request.method, "workspace.assets.read")
    if kind == FinanceOperationKind.MOVEMENT:
        request.auth.require_permissions(permission)
    return FinanceAttachmentTarget(
        owner_username=request.user.username,
        kind=kind,
        operation_id=operation_id,
        can_access_assets=request.auth.allows_permissions(permission),
    )


def provide_attachment_selection(
    target: NamedDependency[FinanceAttachmentTarget],
    file_id: Annotated[
        str,
        api_path_parameter(
            name="file_id",
            title="File identifier",
            description="File identifier returned for this operation.",
            examples=("1bb209e394954b71bd78b52d572dd835",),
        ),
    ],
) -> FinanceAttachmentSelectionParams:
    return FinanceAttachmentSelectionParams(target=target, file_id=file_id)


@inject
async def provide_attachment_upload(
    target: NamedDependency[FinanceAttachmentTarget],
    data: FinanceAttachmentUploadBody,
    id_generator: FromDishka[HexUuidIdGenerator],
    current_datetime: FromDishka[datetime],
) -> UploadFinanceAttachmentParams:
    return await data.to_domain_schema(target, id_generator.get_next(), current_datetime)
