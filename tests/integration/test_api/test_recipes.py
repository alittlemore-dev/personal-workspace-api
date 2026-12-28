import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
from io import BytesIO

import pytest
import pytest_asyncio
from backend_sdk import Principal, RoleEnum
from dishka import Provider, Scope, make_async_container
from httpx import codes
from litestar.middleware import DefineMiddleware
from litestar.testing import AsyncTestClient
from PIL import Image

from core.files.clients import PrivateFileClient
from core.knowledge.files.enums import KnowledgeFileKind, KnowledgeFileProcessing
from core.knowledge.files.schemas import KnowledgeFile
from core.knowledge.recipes.schemas import (
    CreateRecipeParams,
    RecipeActor,
    RecipeFilters,
    RecipeTargetParams,
    UpdateRecipeParams,
)
from core.knowledge.recipes.use_cases import RecipesUseCase
from core.telegram.enums import TelegramConnectionState
from core.telegram.exceptions import TelegramAccessError
from entrypoints.litestar.api.knowledge.recipes.schemas import RecipeRequest
from entrypoints.litestar.initializers.main import create_litestar_app
from infra.ioc.registry import get_providers
from tests.helpers.identity import TestIdentityMiddleware
from tests.helpers.private_files import PrivateBucket
from tests.test_cases import StorageTestCase

PATH = "/api/knowledge/recipes"
FILTERS = {
    "page": "1",
    "pageSize": "20",
    "queue": "false",
    "favorite": "false",
    "quick": "false",
    "category": "",
}
DRAFT: dict[str, object] = {
    "title": "",
    "notes": "",
    "minutes": None,
    "portions": None,
    "pieces": None,
    "weightGrams": None,
    "category": "",
    "parts": [{"name": "", "parent": None, "ingredients": [], "steps": []}],
}
DISH = {
    **DRAFT,
    "title": "Пирог",
    "category": "Обед",
    "minutes": 25,
    "pieces": 8,
    "weightGrams": 480,
    "parts": [
        {
            "name": "",
            "parent": None,
            "ingredients": ["Мука от 150 до 200 г"],
            "steps": ["Замесить", "Выпечь"],
        },
        {
            "name": "Соус",
            "parent": 0,
            "ingredients": ["1/2 лимона", "Соль по вкусу"],
            "steps": ["Смешать"],
        },
        {"name": "Основа", "parent": 1, "ingredients": ["Молоко 500 мл"], "steps": ["Вскипятить"]},
    ],
}


class TestRecipes(StorageTestCase):
    @pytest_asyncio.fixture(autouse=True)
    async def prepare(self) -> AsyncIterator[None]:
        provider = Provider(scope=Scope.APP)
        provider.provide(PrivateBucket, provides=PrivateFileClient, override=True)
        self.container = make_async_container(*get_providers(), provider)
        app = create_litestar_app(
            lifespan=[],
            container=self.container,
            extra_plugins=[],
            extra_middlewares=[
                DefineMiddleware(
                    TestIdentityMiddleware,
                    user=Principal(username="owner", role=RoleEnum.USER),
                ),
            ],
        )
        try:
            async with AsyncTestClient(app=app) as client:
                self.client = client
                yield
        finally:
            await self.container.close()

    async def test_review_concurrent_confirmation_and_collection(self) -> None:
        response = await self.client.post(PATH, json=DRAFT)
        assert response.status_code == codes.CREATED, response.text
        url = f"{PATH}/{response.json()['id']}"
        assert (
            await self.client.post(url + "/confirm", json={**DRAFT, "revision": 1})
        ).status_code == codes.BAD_REQUEST
        edit = {**DISH, "revision": 1}
        saved = await self.client.put(url, json=edit)
        assert saved.status_code == codes.OK, saved.text
        assert saved.json()["history"][0]["changedFields"] == [
            "title",
            "category",
            "minutes",
            "pieces",
            "weightGrams",
            "parts",
            "ingredients",
            "steps",
        ]
        assert (await self.client.put(url, json=edit)).status_code == codes.CONFLICT
        assert (await self.client.get(PATH, params=FILTERS)).json()["totalCount"] == 0
        assert (await self.client.get(PATH + "/sources")).json() == []
        assert (
            await self.client.get(PATH + "/random", params=FILTERS)
        ).status_code == codes.NOT_FOUND
        assert (await self.client.get("/api/vault/recent")).json()["items"] == []
        queue = await self.client.get(PATH, params={**FILTERS, "queue": "true"})
        assert queue.json()["items"][0]["title"] == "Пирог"
        saved_parts = (await self.client.get(url)).json()["parts"]
        assert saved_parts[0]["steps"] == ["Замесить", "Выпечь"]
        assert saved_parts[2]["parent"] == 1
        flour = saved_parts[0]["ingredients"][0]
        assert (flour["quantity"], flour["upperQuantity"], flour["unit"]) == ("150", "200", "г")
        lemon, salt = saved_parts[1]["ingredients"]
        assert lemon["original"] == "1/2 лимона"
        assert lemon["quantity"] == "1/2"
        assert salt["quantity"] == ""
        first, second = await asyncio.gather(
            *(self.client.post(url + "/confirm", json={**edit, "revision": 2}) for _ in range(2)),
        )
        assert first.status_code == second.status_code == codes.OK
        assert first.json() == second.json()
        different = {**edit, "revision": 2, "title": "Другой пирог"}
        assert (
            await self.client.post(url + "/confirm", json=different)
        ).status_code == codes.CONFLICT
        assert [e["action"] for e in first.json()["history"]] == ["confirmed", "edited", "created"]
        assert (await self.client.get("/api/vault/recent")).json()["items"][0]["kind"] == "recipe"
        assert len((await self.client.get(PATH + "/sources")).json()) == 3
        assert (await self.client.put(url + "/favorite", json={"favorite": True})).json()[
            "favorite"
        ]
        query = {
            **FILTERS,
            "searchQuery": "МОЛОКО",
            "quick": "true",
            "favorite": "true",
            "category": "Обед",
        }
        page = (await self.client.get(PATH, params=query)).json()
        assert page["totalCount"] == 1
        assert page["queueCount"] == 0
        assert (await self.client.get(PATH + "/random", params=query)).json()["id"] == first.json()[
            "id"
        ]
        assert (await self.client.get(PATH, params={**query, "category": "Ужин"})).json()[
            "items"
        ] == []
        assert (await self.client.delete(url)).status_code == codes.NO_CONTENT
        assert (await self.client.get(url)).status_code == codes.NOT_FOUND

    async def test_only_normalized_images_appear_as_recipe_photos(self) -> None:
        draft = (await self.client.post(PATH, json=DISH)).json()
        url = f"{PATH}/{draft['id']}"
        now = datetime.now(UTC)
        photo = KnowledgeFile(
            id=self.factory.core.hex_id(1),
            item_id=draft["id"],
            author_username="owner",
            kind=KnowledgeFileKind.ATTACHMENT,
            processing=KnowledgeFileProcessing.NORMALIZED_RASTER_IMAGE,
            relative_path="attachments/1.webp",
            mime_type="image/webp",
            size_bytes=100,
            name="Pie",
            original_name="pie.webp",
            original_sha256="1" * 64,
            created_at=now,
            updated_at=now,
        )
        async with self.container() as request:
            service = await request.get(RecipesUseCase)
            await service.file_storage.create_file(file=photo)
            await service.file_storage.create_file(
                file=replace(
                    photo,
                    id=self.factory.core.hex_id(2),
                    relative_path="attachments/2.webp",
                    processing=KnowledgeFileProcessing.RAW,
                ),
            )
        try:
            queue = (await self.client.get(PATH, params={**FILTERS, "queue": "true"})).json()
            assert queue["items"][0]["photoId"] == photo.id
            assert (await self.client.get(url)).json()["photoId"] == photo.id
            confirmed = await self.client.post(url + "/confirm", json={**DISH, "revision": 1})
            assert confirmed.json()["photoId"] == photo.id
            page = (await self.client.get(PATH, params=FILTERS)).json()
            assert page["totalCount"] == 1
            assert page["items"][0]["photoId"] == photo.id
        finally:
            async with self.container() as request:
                service = await request.get(RecipesUseCase)
                await service.delete_recipe(
                    RecipeTargetParams(actor=RecipeActor.owner("owner"), recipe_id=draft["id"]),
                )

    async def test_shared_review_and_foreign_ids(self) -> None:
        now = datetime.now(UTC)
        data = RecipeRequest.model_validate(DISH).to_domain_schema()
        connection = self.factory.core.telegram_connection()
        sender = RecipeActor.participant(connection)
        viewer = RecipeActor.participant(replace(connection, id="b" * 32))
        with pytest.raises(TelegramAccessError):
            RecipeActor.participant(replace(connection, state=TelegramConnectionState.REVOKED))
        async with self.container() as request:
            service = await request.get(RecipesUseCase)
            draft = await service.create_draft(
                CreateRecipeParams(actor=sender, data=data, now=now, photos=[]),
            )
            foreign = await service.create_draft(
                CreateRecipeParams(actor=RecipeActor.owner("other"), data=data, now=now, photos=[]),
            )
            visible = await service.list_recipes(
                RecipeFilters(actor=viewer, page=1, page_size=20, queue=True),
            )
            assert [row.id for row in visible.items] == [draft.id]
            assert (
                await service.get_recipe(RecipeTargetParams(actor=viewer, recipe_id=draft.id))
            ).history[0].actor == sender.name
            change = UpdateRecipeParams(
                confirm=True,
                actor=viewer,
                recipe_id=draft.id,
                data=data,
                revision=1,
                now=now,
                photos=[],
            )
            with pytest.raises(TelegramAccessError):
                await service.update_recipe(change)
            confirmed = await service.update_recipe(replace(change, actor=sender))
            assert confirmed.recipe.confirmed
            other = await service.create_draft(
                CreateRecipeParams(actor=sender, data=data, now=now, photos=[]),
            )
        url = f"{PATH}/{foreign.id}"
        assert (await self.client.get(url)).status_code == codes.NOT_FOUND
        assert (
            await self.client.put(url, json={**DISH, "revision": 1})
        ).status_code == codes.NOT_FOUND
        assert (
            await self.client.post(url + "/confirm", json={**DISH, "revision": 1})
        ).status_code == codes.NOT_FOUND
        assert (await self.client.delete(url)).status_code == codes.NOT_FOUND
        owner = await self.client.post(f"{PATH}/{other.id}/confirm", json={**DISH, "revision": 1})
        assert owner.json()["history"][0]["actor"] == "owner"
        assert owner.json()["sender"] == sender.name
        async with self.container() as request:
            service = await request.get(RecipesUseCase)
            for recipe in (draft, other, foreign):
                actor = sender if recipe != foreign else RecipeActor.owner("other")
                await service.delete_recipe(RecipeTargetParams(actor=actor, recipe_id=recipe.id))

    @pytest_asyncio.fixture
    async def illustrated_draft(self) -> AsyncIterator[tuple[str, str, str]]:
        bucket = await self.container.get(PrivateFileClient)
        assert isinstance(bucket, PrivateBucket)
        image = BytesIO()
        Image.new("RGB", (8, 8), color="red").save(image, format="PNG")
        self.mix = ("photos", ("mix.png", image.getvalue(), "image/png"))
        baked = BytesIO()
        Image.new("RGB", (16, 8), color="yellow").save(baked, format="PNG")
        self.baked = ("photos", ("pie.png", baked.getvalue(), "image/png"))
        self.part = {
            "name": "",
            "parent": None,
            "ingredients": ["Мука 200 г"],
            "steps": ["Замесить", "Выпечь"],
        }
        dish = {**DISH, "parts": [{**self.part, "stepPhotoIds": ["upload:1", "upload:0"]}]}
        response = await self.client.post(
            PATH + "/with-photos",
            data={"recipe": json.dumps(dish)},
            files=[self.baked, self.mix],
        )
        assert response.status_code == codes.CREATED, response.text
        draft = response.json()
        url = f"{PATH}/{draft['id']}"
        first, second = draft["parts"][0]["stepPhotoIds"]
        assert (await self.client.get(url)).json() == draft
        assert draft["photoId"] is None
        assert len(bucket.objects) == 2
        yield url, first, second
        assert (await self.client.delete(url)).status_code == codes.NO_CONTENT
        assert not bucket.objects

    async def test_step_photo_order_access_and_legacy_edits(
        self,
        illustrated_draft: tuple[str, str, str],
    ) -> None:
        url, first, second = illustrated_draft
        part = self.part
        assert first
        assert second
        assert first != second
        content = f"/api/knowledge/files/{first}/content"
        photo = await self.client.get(content)
        assert photo.status_code == codes.OK
        with Image.open(BytesIO(photo.content)) as result:
            assert result.format == "WEBP"
            assert result.size == (8, 8)

        legacy = {**DISH, "revision": 1, "minutes": 40, "parts": [part]}
        saved = await self.client.put(url, json=legacy)
        assert saved.json()["parts"][0]["stepPhotoIds"] == [first, second]
        assert saved.json()["history"][0]["changedFields"] == ["minutes"]
        assert saved.json()["history"][0]["revision"] == 2
        old_client = {**legacy, "revision": 2, "parts": [{**part, "steps": ["Другое"]}]}
        assert (await self.client.put(url, json=old_client)).status_code == codes.CONFLICT
        with_foreign_ids = {**DISH, "parts": [{**part, "stepPhotoIds": [first, second]}]}
        assert (
            await self.client.post(PATH, json=with_foreign_ids)
        ).status_code == codes.BAD_REQUEST
        for ids in ([first, first], [None], ["upload:0", None]):
            invalid = {**legacy, "revision": 2, "parts": [{**part, "stepPhotoIds": ids}]}
            assert (await self.client.put(url, json=invalid)).status_code == codes.BAD_REQUEST

    async def test_step_photos_survive_edits_and_cleanup(
        self,
        illustrated_draft: tuple[str, str, str],
    ) -> None:
        url, first, second = illustrated_draft
        bucket = await self.container.get(PrivateFileClient)
        assert isinstance(bucket, PrivateBucket)
        part = self.part
        content = f"/api/knowledge/files/{first}/content"
        replacing = {
            **DISH,
            "revision": 1,
            "parts": [{**part, "stepPhotoIds": ["upload:0", second]}],
        }
        replaced = await self.client.put(
            url + "/with-photos",
            data={"recipe": json.dumps(replacing)},
            files=[self.mix],
        )
        assert replaced.status_code == codes.OK, replaced.text
        assert replaced.json()["history"][0]["changedFields"] == ["stepPhotos"]
        assert len(bucket.objects) == 2
        assert (await self.client.get(content)).status_code == codes.NOT_FOUND
        stale = {**DISH, "revision": 1, "parts": [{**part, "stepPhotoIds": [first, second]}]}
        assert (await self.client.put(url, json=stale)).status_code == codes.CONFLICT
        review = {"recipe": json.dumps({**replacing, "revision": 2})}
        confirmed = await self.client.post(
            url + "/confirm-with-photos",
            data=review,
            files=[self.mix],
        )
        assert confirmed.status_code == codes.OK, confirmed.text
        retry = await self.client.post(url + "/confirm-with-photos", data=review, files=[self.mix])
        assert retry.json() == confirmed.json()
        conflict = await self.client.post(
            url + "/confirm-with-photos",
            data=review,
            files=[self.baked],
        )
        assert conflict.status_code == codes.CONFLICT
        assert len(bucket.objects) == 2
        remove = {**DISH, "revision": 3, "parts": [{**part, "stepPhotoIds": [None, second]}]}
        assert (await self.client.put(url, json=remove)).status_code == codes.OK
        assert len(bucket.objects) == 1

    async def test_invalid_second_photo_rolls_back_recipe_and_first_upload(self) -> None:
        bucket = await self.container.get(PrivateFileClient)
        assert isinstance(bucket, PrivateBucket)
        image = BytesIO()
        Image.new("RGB", (8, 8), color="red").save(image, format="PNG")
        part = {
            "name": "",
            "parent": None,
            "ingredients": [],
            "steps": ["1", "2"],
            "stepPhotoIds": ["upload:0", "upload:1"],
        }
        response = await self.client.post(
            PATH + "/with-photos",
            data={"recipe": json.dumps({**DRAFT, "parts": [part]})},
            files=[
                ("photos", ("mix.png", image.getvalue(), "image/png")),
                ("photos", ("failed.png", b"broken", "image/png")),
            ],
        )
        assert response.status_code == codes.BAD_REQUEST, response.text
        assert not bucket.objects
        assert (await self.client.get(PATH, params=FILTERS)).json()["queueCount"] == 0
