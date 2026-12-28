from dataclasses import dataclass, replace

from core.knowledge.exceptions import InvalidKnowledgeDataError
from core.knowledge.files.services import KnowledgeFileCrudService
from core.knowledge.files.storages import KnowledgeFilesStorage
from core.knowledge.items.enums import KnowledgeItemKind
from core.knowledge.items.schemas import KnowledgeItemCreateParams, KnowledgeItemUpdateParams
from core.knowledge.items.services import KnowledgeItemCrudService
from core.knowledge.items.storages import KnowledgeItemsStorage
from core.knowledge.recipes.enums import RecipeAction
from core.knowledge.recipes.schemas import (
    CreateRecipeParams,
    FavoriteRecipeParams,
    Recipe,
    RecipeActor,
    RecipeChange,
    RecipeFilters,
    RecipePage,
    RecipeSource,
    RecipeSummary,
    RecipeTargetParams,
    RecipeUpdateResult,
    UpdateRecipeParams,
)
from core.knowledge.recipes.services import RecipePhotosService
from core.knowledge.recipes.storages import RecipesStorage


@dataclass(kw_only=True, slots=True, frozen=True)
class RecipesUseCase:
    recipes: RecipesStorage
    items: KnowledgeItemCrudService
    item_storage: KnowledgeItemsStorage
    file_storage: KnowledgeFilesStorage
    file_service: KnowledgeFileCrudService
    photos: RecipePhotosService

    async def list_recipes(self, filters: RecipeFilters) -> RecipePage:
        return await self.recipes.list_recipes(filters)

    async def random_recipe(self, filters: RecipeFilters) -> RecipeSummary:
        if filters.queue:
            raise InvalidKnowledgeDataError
        return await self.recipes.random_recipe(filters)

    async def list_sources(self, actor: RecipeActor) -> list[RecipeSource]:
        return await self.recipes.list_sources(actor.author_username)

    async def get_recipe(self, params: RecipeTargetParams) -> Recipe:
        return await self.recipes.get(params, lock=False)

    async def create_draft(self, params: CreateRecipeParams) -> Recipe:
        params.data.validate(confirmed=False)
        data = params.data.prepare_photos(None, len(params.photos))
        item = await self.items.create_item(
            params=KnowledgeItemCreateParams(
                author_username=params.actor.author_username,
                kind=KnowledgeItemKind.RECIPE,
                display_name=params.data.title,
                description=params.data.notes,
            ),
        )
        data = await self.photos.upload(item.id, params, data)
        await self.recipes.create(item.id, replace(params, data=data))
        return await self.recipes.get(
            RecipeTargetParams(actor=params.actor, recipe_id=item.id),
            lock=False,
        )

    async def update_recipe(self, params: UpdateRecipeParams) -> RecipeUpdateResult:
        current = await self.recipes.get(params, lock=True)
        current.require_editor(params.actor)
        retry = params.confirm and current.confirmed
        if not retry:
            current.check_revision(params.revision)
        previous = current.data()
        data = params.data.prepare_photos(previous, len(params.photos))
        if retry:
            await self.photos.verify_retry(params, data, previous)
            return RecipeUpdateResult(recipe=current, object_names_to_delete=())
        confirmed = current.confirmed or params.confirm
        params.data.validate(confirmed=confirmed)
        data = await self.photos.upload(current.id, params, data)
        item = await self.items.get_item(
            item_id=current.id,
            author_username=params.actor.author_username,
            kind=KnowledgeItemKind.RECIPE,
        )
        await self.item_storage.update_item(
            item=item,
            params=KnowledgeItemUpdateParams(
                display_name=params.data.title,
                description=params.data.notes,
            ),
            updated_at=params.now,
        )
        await self.recipes.replace(
            RecipeChange(
                target=params,
                revision=current.revision + 1,
                action=RecipeAction.CONFIRMED if params.confirm else RecipeAction.EDITED,
                changed_fields=data.changes_since(previous),
                now=params.now,
            ),
            data,
            confirmed=confirmed,
        )
        objects = await self.photos.remove_replaced(params, data, previous)
        return RecipeUpdateResult(
            recipe=await self.recipes.get(params, lock=False),
            object_names_to_delete=objects,
        )

    async def set_favorite(self, params: FavoriteRecipeParams) -> Recipe:
        current = await self.recipes.get(params, lock=True)
        if not current.confirmed:
            raise InvalidKnowledgeDataError
        if current.favorite != params.favorite:
            await self.recipes.set_favorite(
                RecipeChange(
                    target=params,
                    revision=current.revision + 1,
                    action=RecipeAction.FAVORITED if params.favorite else RecipeAction.UNFAVORITED,
                    changed_fields=[],
                    now=params.now,
                ),
                favorite=params.favorite,
            )
        return await self.recipes.get(params, lock=False)

    async def delete_recipe(self, params: RecipeTargetParams) -> tuple[str, ...]:
        current = await self.recipes.get(params, lock=True)
        current.require_editor(params.actor)
        files = await self.file_storage.list_item_files(
            item_id=current.id,
            author_username=params.actor.author_username,
        )
        objects = await self.file_service.delete_files(files=files)
        await self.items.delete_item(
            item_id=current.id,
            author_username=params.actor.author_username,
            kind=KnowledgeItemKind.RECIPE,
        )
        return objects
