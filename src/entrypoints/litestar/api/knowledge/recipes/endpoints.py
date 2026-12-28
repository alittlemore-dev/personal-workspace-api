from dataclasses import replace

from dishka import FromDishka
from litestar import Controller, delete, get, post, put
from litestar.di import NamedDependency, Provide

from core.knowledge.recipes.schemas import (
    CreateRecipeParams,
    FavoriteRecipeParams,
    RecipeActor,
    RecipeFilters,
    RecipeTargetParams,
    UpdateRecipeParams,
)
from core.knowledge.recipes.use_cases import RecipesUseCase
from entrypoints.litestar.api.knowledge.recipes.dependencies import (
    CreateRecipePhotoBody,
    ScheduleCleanup,
    UpdateRecipePhotoBody,
    provide_actor,
    provide_cleanup,
    provide_create,
    provide_favorite,
    provide_filters,
    provide_photo_create,
    provide_photo_update,
    provide_target,
    provide_update,
)
from entrypoints.litestar.api.knowledge.recipes.schemas import (
    RecipePageResponse,
    RecipeResponse,
    RecipeSourceResponse,
    RecipeSummaryResponse,
)
from infra.config.constants import constants
from infra.postgresql.transactions import DatabaseTransactionState


class RecipesApiController(Controller):
    path = "/knowledge/recipes"
    tags = ["knowledge recipes"]
    response_headers = {
        constants.private_response.cache_control_header_name: (
            constants.private_response.no_store_header_value
        ),
    }
    dependencies = {
        "cleanup": Provide(provide_cleanup),
        "actor": Provide(provide_actor, sync_to_thread=False),
        "target": Provide(provide_target, sync_to_thread=False),
    }

    @get(
        "",
        name="knowledge-recipes-list-recipes-api-handler",
        summary="List a private collection page or its review queue",
        description=(
            "List a private collection page or its review queue.\n\nPersonal API "
            "token permissions: workspace.knowledge.read."
        ),
        status_code=200,
        opt={"pat_permissions": ("workspace.knowledge.read",), "error_statuses": (400,)},
        dependencies={"params": Provide(provide_filters, sync_to_thread=False)},
    )
    async def list_recipes(
        self,
        use_case: FromDishka[RecipesUseCase],
        params: NamedDependency[RecipeFilters],
    ) -> RecipePageResponse:
        return RecipePageResponse.model_validate(await use_case.list_recipes(params))

    @get(
        "/random",
        name="knowledge-recipes-random-recipe-api-handler",
        summary="Pick one confirmed recipe from all matching pages",
        description=(
            "Pick one confirmed recipe from all matching pages. An empty selection "
            "returns 404.\n\nPersonal API token permissions: "
            "workspace.knowledge.read."
        ),
        status_code=200,
        opt={"pat_permissions": ("workspace.knowledge.read",), "error_statuses": (400, 404)},
        dependencies={"params": Provide(provide_filters, sync_to_thread=False)},
    )
    async def random_recipe(
        self,
        use_case: FromDishka[RecipesUseCase],
        params: NamedDependency[RecipeFilters],
    ) -> RecipeSummaryResponse:
        return RecipeSummaryResponse.model_validate(await use_case.random_recipe(params))

    @get(
        "/sources",
        name="knowledge-recipes-list-sources-api-handler",
        summary="List confirmed recipes and parts available for independent copying",
        description=(
            "List confirmed recipes and parts available for independent "
            "copying.\n\nPersonal API token permissions: workspace.knowledge.read."
        ),
        status_code=200,
        opt={"pat_permissions": ("workspace.knowledge.read",), "error_statuses": ()},
    )
    async def list_sources(
        self,
        use_case: FromDishka[RecipesUseCase],
        actor: NamedDependency[RecipeActor],
    ) -> list[RecipeSourceResponse]:
        return [
            RecipeSourceResponse.model_validate(source)
            for source in await use_case.list_sources(actor)
        ]

    @get(
        "/{recipe_id:str}",
        name="knowledge-recipes-get-recipe-api-handler",
        summary="Read one private recipe or pending draft and its action history",
        description=(
            "Read one private recipe or pending draft and its action "
            "history.\n\nPersonal API token permissions: workspace.knowledge.read."
        ),
        status_code=200,
        opt={"pat_permissions": ("workspace.knowledge.read",), "error_statuses": (404,)},
    )
    async def get_recipe(
        self,
        use_case: FromDishka[RecipesUseCase],
        target: NamedDependency[RecipeTargetParams],
    ) -> RecipeResponse:
        return RecipeResponse.model_validate(await use_case.get_recipe(target))

    @post(
        "",
        name="knowledge-recipes-create-draft-api-handler",
        summary="Save a manual draft in the review queue",
        description=(
            "Save a manual draft in the review queue.\n\nPersonal API token "
            "permissions: workspace.knowledge.create."
        ),
        status_code=201,
        opt={"pat_permissions": ("workspace.knowledge.create",), "error_statuses": (400,)},
        dependencies={"params": Provide(provide_create)},
    )
    async def create_draft(
        self,
        use_case: FromDishka[RecipesUseCase],
        params: NamedDependency[CreateRecipeParams],
    ) -> RecipeResponse:
        return RecipeResponse.model_validate(await use_case.create_draft(params))

    @post(
        "/with-photos",
        name="knowledge-recipes-create-draft-with-photos-api-handler",
        summary="Save a new draft and its step photos together",
        description=(
            "Save a new draft and its step photos together.\n\n"
            "Personal API token permissions: workspace.knowledge.create."
        ),
        status_code=201,
        request_max_body_size=constants.files.attachment_request_max_body_size_bytes,
        opt={
            "pat_permissions": ("workspace.knowledge.create",),
            "error_statuses": (400, 413),
            "upload_field": "photos",
            "upload_media_types": ("image/jpeg", "image/png", "image/webp"),
        },
        dependencies={"params": Provide(provide_photo_create)},
    )
    async def create_draft_with_photos(
        self,
        data: CreateRecipePhotoBody,  # noqa: ARG002
        use_case: FromDishka[RecipesUseCase],
        params: NamedDependency[CreateRecipeParams],
        transaction: FromDishka[DatabaseTransactionState],
    ) -> RecipeResponse:
        with transaction.rollback_on_error():
            return RecipeResponse.model_validate(await use_case.create_draft(params))

    @put(
        "/{recipe_id:str}",
        name="knowledge-recipes-update-recipe-api-handler",
        summary="Save edits without changing review status",
        description=(
            "Save edits without changing review status. A stale revision returns "
            "409.\n\nPersonal API token permissions: workspace.knowledge.update."
        ),
        status_code=200,
        opt={"pat_permissions": ("workspace.knowledge.update",), "error_statuses": (400, 404, 409)},
        dependencies={"params": Provide(provide_update)},
    )
    async def update_recipe(
        self,
        use_case: FromDishka[RecipesUseCase],
        params: NamedDependency[UpdateRecipeParams],
        cleanup: NamedDependency[ScheduleCleanup],
        transaction: FromDishka[DatabaseTransactionState],
    ) -> RecipeResponse:
        with transaction.rollback_on_error():
            result = await use_case.update_recipe(params)
            cleanup(result.object_names_to_delete)
            return RecipeResponse.model_validate(result.recipe)

    @put(
        "/{recipe_id:str}/with-photos",
        name="knowledge-recipes-update-recipe-with-photos-api-handler",
        summary="Save edits and new step photos together",
        description=(
            "Save edits and new step photos together.\n\n"
            "Personal API token permissions: workspace.knowledge.update."
        ),
        status_code=200,
        request_max_body_size=constants.files.attachment_request_max_body_size_bytes,
        opt={
            "pat_permissions": ("workspace.knowledge.update",),
            "error_statuses": (400, 404, 409, 413),
            "upload_field": "photos",
            "upload_media_types": ("image/jpeg", "image/png", "image/webp"),
        },
        dependencies={"params": Provide(provide_photo_update)},
    )
    async def update_recipe_with_photos(
        self,
        data: UpdateRecipePhotoBody,  # noqa: ARG002
        use_case: FromDishka[RecipesUseCase],
        params: NamedDependency[UpdateRecipeParams],
        cleanup: NamedDependency[ScheduleCleanup],
        transaction: FromDishka[DatabaseTransactionState],
    ) -> RecipeResponse:
        with transaction.rollback_on_error():
            result = await use_case.update_recipe(params)
            cleanup(result.object_names_to_delete)
            return RecipeResponse.model_validate(result.recipe)

    @post(
        "/{recipe_id:str}/confirm",
        name="knowledge-recipes-confirm-recipe-api-handler",
        summary="Confirm the reviewed revision once as sender or owner",
        description=(
            "Confirm the reviewed revision once as sender or owner. A stale draft "
            "returns 409.\n\nPersonal API token permissions: "
            "workspace.knowledge.update."
        ),
        status_code=200,
        opt={"pat_permissions": ("workspace.knowledge.update",), "error_statuses": (400, 404, 409)},
        dependencies={"params": Provide(provide_update)},
    )
    async def confirm_recipe(
        self,
        use_case: FromDishka[RecipesUseCase],
        params: NamedDependency[UpdateRecipeParams],
        cleanup: NamedDependency[ScheduleCleanup],
        transaction: FromDishka[DatabaseTransactionState],
    ) -> RecipeResponse:
        with transaction.rollback_on_error():
            result = await use_case.update_recipe(replace(params, confirm=True))
            cleanup(result.object_names_to_delete)
            return RecipeResponse.model_validate(result.recipe)

    @post(
        "/{recipe_id:str}/confirm-with-photos",
        name="knowledge-recipes-confirm-recipe-with-photos-api-handler",
        summary="Confirm a reviewed recipe with new step photos",
        description=(
            "Confirm a reviewed recipe with new step photos.\n\n"
            "Personal API token permissions: workspace.knowledge.update."
        ),
        status_code=200,
        request_max_body_size=constants.files.attachment_request_max_body_size_bytes,
        opt={
            "pat_permissions": ("workspace.knowledge.update",),
            "error_statuses": (400, 404, 409, 413),
            "upload_field": "photos",
            "upload_media_types": ("image/jpeg", "image/png", "image/webp"),
        },
        dependencies={"params": Provide(provide_photo_update)},
    )
    async def confirm_recipe_with_photos(
        self,
        data: UpdateRecipePhotoBody,  # noqa: ARG002
        use_case: FromDishka[RecipesUseCase],
        params: NamedDependency[UpdateRecipeParams],
        cleanup: NamedDependency[ScheduleCleanup],
        transaction: FromDishka[DatabaseTransactionState],
    ) -> RecipeResponse:
        with transaction.rollback_on_error():
            result = await use_case.update_recipe(replace(params, confirm=True))
            cleanup(result.object_names_to_delete)
            return RecipeResponse.model_validate(result.recipe)

    @put(
        "/{recipe_id:str}/favorite",
        name="knowledge-recipes-set-favorite-api-handler",
        summary="Change favorite state in the shared collection",
        description=(
            "Change favorite state in the shared collection.\n\nPersonal API token "
            "permissions: workspace.knowledge.update."
        ),
        status_code=200,
        opt={"pat_permissions": ("workspace.knowledge.update",), "error_statuses": (400, 404)},
        dependencies={"params": Provide(provide_favorite)},
    )
    async def set_favorite(
        self,
        use_case: FromDishka[RecipesUseCase],
        params: NamedDependency[FavoriteRecipeParams],
    ) -> RecipeResponse:
        return RecipeResponse.model_validate(await use_case.set_favorite(params))

    @delete(
        "/{recipe_id:str}",
        name="knowledge-recipes-delete-recipe-api-handler",
        summary="Permanently delete a recipe or draft and its nested content",
        description=(
            "Permanently delete a recipe or draft and its nested content.\n\nPersonal "
            "API token permissions: workspace.knowledge.delete."
        ),
        status_code=204,
        opt={"pat_permissions": ("workspace.knowledge.delete",), "error_statuses": (404,)},
    )
    async def delete_recipe(
        self,
        use_case: FromDishka[RecipesUseCase],
        target: NamedDependency[RecipeTargetParams],
        cleanup: NamedDependency[ScheduleCleanup],
        transaction: FromDishka[DatabaseTransactionState],
    ) -> None:
        with transaction.rollback_on_error():
            cleanup(await use_case.delete_recipe(target))
