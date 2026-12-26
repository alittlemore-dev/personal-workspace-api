from typing import cast
from unittest.mock import Mock

from backend_sdk.auth.testing import bearer_headers
from dishka import AsyncContainer
from httpx import codes

from core.finance.attachments.use_cases import FinanceAttachmentsUseCase
from tests.unit.test_api.test_pat_authentication import pat_client
from tests.unit.test_api.test_sdk_authentication import build_sdk_auth_app


async def test_finance_pat_cannot_read_asset_files_without_asset_permission(
    container: AsyncContainer,
) -> None:
    service = cast("Mock", await container.get(FinanceAttachmentsUseCase))
    service.list_files.return_value = []
    with build_sdk_auth_app(
        container=container,
        auth_client=pat_client("workspace.finance.read"),
    ) as client:
        response = client.get(
            "/api/finance/attachments/movement/operation",
            headers=bearer_headers(token="alm_pat_test"),  # noqa: S106
        )
        assert response.status_code == codes.FORBIDDEN
        service.list_files.assert_not_awaited()
