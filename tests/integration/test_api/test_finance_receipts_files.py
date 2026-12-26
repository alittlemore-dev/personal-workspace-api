import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest_asyncio
from backend_sdk import Principal, RoleEnum
from dishka import Provider, Scope, make_async_container, provide
from httpx import Response, codes
from litestar.middleware import DefineMiddleware
from litestar.testing import AsyncTestClient
from sqlalchemy import select

from core.files.clients import PrivateFileClient
from core.finance.attachments.enums import FinanceOperationKind
from core.finance.attachments.schemas import FinanceAttachmentTarget, UploadFinanceAttachmentParams
from core.finance.attachments.use_cases import FinanceAttachmentsUseCase
from core.finance.enums import FinanceKind
from core.finance.schemas import (
    CreateFinanceTransactionParams,
    EnsureFinanceMonthParams,
    FinanceActor,
)
from core.i18n.enums import LanguageEnum
from entrypoints.litestar.initializers.main import create_litestar_app
from infra.config.constants import constants
from infra.ioc.registry import get_providers
from infra.postgresql.models import FileModel
from infra.postgresql.storages.finance import FinanceDatabaseStorage
from infra.postgresql.transactions import DatabaseTransactionState
from tests.helpers.identity import TestIdentityMiddleware
from tests.test_cases import StorageTestCase


class PrivateBucket(PrivateFileClient):
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    async def init_storage(self) -> None:
        pass

    async def upload_file(self, *, content: bytes, object_name: str, content_type: str) -> None:
        self.objects[object_name] = content

    async def stream_file(self, *, object_name: str) -> AsyncIterator[bytes]:
        yield self.objects[object_name]

    async def cleanup_objects(self, *, object_names: tuple[str, ...]) -> None:
        for name in object_names:
            del self.objects[name]


class PrivateStorageProvider(Provider):
    @provide(scope=Scope.REQUEST, override=True)
    def instant(self) -> datetime:
        return datetime(2026, 9, 15, 12, tzinfo=UTC)

    @provide(scope=Scope.APP, override=True)
    def bucket(self) -> PrivateFileClient:
        return PrivateBucket()


class TestFinanceAttachments(StorageTestCase):
    @pytest_asyncio.fixture(autouse=True)
    async def prepare(self) -> AsyncIterator[None]:
        await self.factory.db.seed_finance_templates(self.db_session)
        now = datetime(2026, 9, 15, 12, tzinfo=UTC)
        storage = FinanceDatabaseStorage(session=self.db_session)
        service = self.factory.core.finance_use_case(storage)
        await storage.save_rate_set(rate_set=self.factory.core.finance_rate_set(now.date()))
        paths = []
        for owner in ("owner", "other"):
            month = await service.ensure_month(
                EnsureFinanceMonthParams(
                    owner_username=owner,
                    time_zone=ZoneInfo("UTC"),
                    language=LanguageEnum.EN,
                    now=now,
                ),
            )
            if owner == "owner":
                self.expense = next(c.id for c in month.categories if c.kind == FinanceKind.EXPENSE)
            category = next(c for c in month.categories if c.kind == FinanceKind.INCOME)
            tx = await service.create_transaction(
                CreateFinanceTransactionParams(
                    owner_username=owner,
                    actor=FinanceActor.web(owner),
                    now=now,
                    period_start=None,
                    draft=self.factory.core.finance_transaction_draft(category_id=category.id),
                ),
            )
            paths.append(f"/api/finance/attachments/transaction/{tx.id}")
        self.path, self.foreign = paths
        await self.db_session.commit()
        container = make_async_container(*get_providers(), PrivateStorageProvider())
        app = create_litestar_app(
            lifespan=[],
            container=container,
            extra_plugins=[],
            extra_middlewares=[
                DefineMiddleware(
                    TestIdentityMiddleware,
                    user=Principal(username="owner", role=RoleEnum.USER),
                ),
            ],
        )
        bucket = await container.get(PrivateFileClient)
        assert isinstance(bucket, PrivateBucket)
        self.objects = bucket.objects
        self.container = container
        try:
            async with AsyncTestClient(app=app) as client:
                self.client = client
                yield
        finally:
            await container.close()

    async def upload(self, path: str, request_id: str, content: bytes = b"a,b\n") -> Response:
        return await self.client.post(
            path,
            data={"requestId": request_id},
            files={"file": ("Чек.csv", content, "text/csv")},
        )

    async def test_owned_download_retries_and_cleanup(self) -> None:
        key = uuid4().hex
        assert (await self.upload(self.foreign, key)).status_code == codes.NOT_FOUND
        assert not self.objects
        first, replay = await asyncio.gather(
            self.upload(self.path, key),
            self.upload(self.path, key),
        )
        assert first.status_code == replay.status_code == codes.CREATED
        assert first.json() == replay.json()
        file_id = first.json()["id"]
        assert first.json() == {
            "id": file_id,
            "requestId": key,
            "name": "Чек.csv",
            "sizeBytes": 4,
            "mimeType": "text/csv",
        }
        assert (await self.upload(self.path, key, b"b,c\n")).status_code == codes.CONFLICT
        assert len(self.objects) == 1
        listing = await self.client.get(self.path)
        assert listing.json() == {"files": [first.json()]}
        assert listing.headers["Cache-Control"] == "no-store"
        assert (await self.client.get(self.foreign)).status_code == codes.NOT_FOUND
        assert (await self.client.get(f"{self.foreign}/{file_id}")).status_code == codes.NOT_FOUND
        assert (
            await self.client.delete(f"{self.foreign}/{file_id}")
        ).status_code == codes.NOT_FOUND
        download = await self.client.get(f"{self.path}/{file_id}")
        assert download.content == b"a,b\n"
        assert download.headers["X-Content-Type-Options"] == "nosniff"
        assert download.headers["Content-Disposition"].startswith("attachment;")
        assert "filename*=UTF-8''%D0%A7" in download.headers["Content-Disposition"]
        assert (await self.client.delete(f"{self.path}/{file_id}")).status_code == codes.NO_CONTENT
        assert not self.objects
        assert await self.db_session.scalar(select(FileModel.id)) is None
        assert (await self.client.get(f"{self.path}/{file_id}")).status_code == codes.NOT_FOUND

    async def test_rollback_removes_only_the_staged_object(self) -> None:
        saved = await self.upload(self.path, uuid4().hex)
        assert saved.status_code == codes.CREATED
        committed = self.objects.copy()
        async with self.container() as request:
            files = await request.get(FinanceAttachmentsUseCase)
            state = await request.get(DatabaseTransactionState)
            await files.upload(
                UploadFinanceAttachmentParams(
                    config=constants.finance.attachments,
                    target=FinanceAttachmentTarget(
                        owner_username="owner",
                        kind=FinanceOperationKind.TRANSACTION,
                        operation_id=self.path.rsplit("/", 1)[1],
                        can_access_assets=False,
                    ),
                    request_id=uuid4(),
                    data=self.factory.core.file_upload(
                        file_id=uuid4().hex,
                        name="other.csv",
                        mime_type="text/csv",
                        content=b"x,y",
                    ),
                    now=await request.get(datetime),
                ),
            )
            assert len(self.objects) == 2
            state.rollback_required = True
        assert self.objects == committed
        assert (await self.client.get(self.path)).json()["files"] == [saved.json()]

    async def test_cap_survives_concurrent_uploads(self) -> None:
        results = await asyncio.gather(*(self.upload(self.path, uuid4().hex) for _ in range(6)))
        assert sorted(response.status_code for response in results) == [201] * 5 + [409]
        assert len(self.objects) == 5
        files = (await self.client.get(self.path)).json()["files"]
        assert len(files) == 5
        retry = await self.upload(self.path, files[0]["requestId"])
        assert retry.json() == files[0]

    async def test_receipt_http_round_trip_including_history_and_legacy_edit(self) -> None:
        path = "/api/finance/current-month/transactions"
        receipt = {
            "items": [
                {
                    "name": "Milk",
                    "barcode": "00123",
                    "unit": "l",
                    "quantity": "1.5",
                    "unitPrice": "4.00",
                    "amount": "6.00",
                    "discount": "1.00",
                    "categoryId": "",
                },
            ],
            "discount": "0.50",
        }
        body = {
            "categoryId": self.expense,
            "amount": "4.50",
            "currency": "USD",
            "description": "",
            "occurredAt": "2026-09-15T12:00:00Z",
        }
        created = await self.client.post(path, json={**body, "receipt": receipt})
        assert created.status_code == codes.CREATED
        assert created.json()["receipt"] == {**receipt, "taxes": []}
        item = f"{path}/{created.json()['id']}"
        taxes = [
            {"name": "  Local  ", "mode": "money", "value": "0.10", "included": False},
            {"name": "", "mode": "percent", "value": "7.2500", "included": False},
            {"name": "VAT", "mode": "percent", "value": "20", "included": True},
        ]
        taxed = {**receipt, "taxes": taxes}
        correction = {**body, "version": 1, "receipt": taxed}
        assert (await self.client.put(item, json=correction)).status_code == codes.BAD_REQUEST
        body["amount"] = "4.93"
        saved = await self.client.put(item, json={**body, "version": 1, "receipt": taxed})
        assert saved.status_code == codes.OK
        expected = {**receipt, "taxes": [{**taxes[0], "name": "Local"}, *taxes[1:]]}
        assert saved.json()["receipt"] == expected
        updated = await self.client.put(item, json={**body, "version": 2, "description": "Note"})
        assert updated.status_code == codes.OK
        assert updated.json()["receipt"] == expected
        history = (await self.client.get(f"{item}/revisions")).json()
        assert history["revisions"][0]["previousState"]["receipt"] == expected
        assert history["revisions"][1]["previousState"]["receipt"] == created.json()["receipt"]
        search = await self.client.get("/api/finance/products?query=00123")
        assert search.json() == {
            "products": [
                {
                    "name": "Milk",
                    "unit": "l",
                    "barcode": "00123",
                    "unitPrice": "4.00",
                    "currency": "USD",
                },
            ],
        }
        assert (await self.client.get("/api/finance/products")).status_code == codes.BAD_REQUEST
        removed = await self.client.put(item, json={**body, "version": 3, "receipt": None})
        assert removed.json()["receipt"] is None

    async def test_exact_file_limit_and_invalid_operation_kind(self) -> None:
        invalid = self.path.replace("/transaction/", "/invalid/")
        assert (await self.client.get(invalid)).status_code == codes.BAD_REQUEST
        limit = 20 * 1024 * 1024
        content = b"a,b\n" * (limit // 4)
        accepted = await self.upload(self.path, uuid4().hex, content)
        assert accepted.status_code == codes.CREATED
        assert accepted.json()["sizeBytes"] == limit
        oversized = await self.upload(self.path, uuid4().hex, content + b"x")
        assert oversized.status_code in {codes.BAD_REQUEST, codes.REQUEST_ENTITY_TOO_LARGE}
        assert len(self.objects) == 1
