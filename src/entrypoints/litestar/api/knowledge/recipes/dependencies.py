import json
from collections.abc import Callable
from datetime import datetime
from typing import Annotated

from backend_sdk import Principal
from backend_sdk.integrations.litestar import AuthContext
from dishka import FromDishka
from dishka.integrations.litestar import inject
from litestar import Request
from litestar.datastructures import State
from litestar.di import NamedDependency

from core.files.clients import PrivateFileObjectCleaner
from core.knowledge.recipes.schemas import (
    CreateRecipeParams,
    FavoriteRecipeParams,
    RecipeActor,
    RecipeFilters,
    RecipeTargetParams,
    UpdateRecipeParams,
)
from entrypoints.litestar.api.files.post_commit import register_private_object_cleanup
from entrypoints.litestar.api.knowledge.recipes.schemas import (
    RecipeFavoriteRequest,
    RecipePhotoRequest,
    RecipeRequest,
    RecipeUpdateRequest,
)
from entrypoints.litestar.api.parameters import (
    PageQuery,
    PageSizeQuery,
    SearchQueryFilter,
    api_json_body,
    api_multipart_body,
    api_path_parameter,
    api_query_parameter,
)
from infra.post_commit_actions import PostCommitActions

ScheduleCleanup = Callable[[tuple[str, ...]], None]

RECIPE_EXAMPLE = {
    "title": "Tea",
    "category": "Drinks",
    "minutes": 5,
    "portions": 1,
    "pieces": None,
    "weightGrams": None,
    "notes": "",
    "parts": [
        {
            "parent": None,
            "name": "",
            "ingredients": ["Water 250 ml", "Tea 1 tsp"],
            "steps": ["Brew for five minutes."],
            "stepPhotoIds": [None],
        },
    ],
}

PHOTO_EXAMPLE = {
    **RECIPE_EXAMPLE,
    "parts": [
        {
            "parent": None,
            "name": "",
            "ingredients": ["Tea 1 tsp", "Water 250 ml"],
            "steps": ["Brew for five minutes."],
            "stepPhotoIds": ["upload:0"],
        },
    ],
}
PHOTO_DESCRIPTION = (
    "Send recipe as JSON text and repeat photos for JPEG, PNG or WebP files "
    "(5 MiB each, 20 MiB combined). Each upload:N must occur once in stepPhotoIds, "
    "where N is the zero-based file index."
)
CreateRecipePhotoBody = Annotated[
    RecipePhotoRequest,
    api_multipart_body(
        title="Draft with illustrated steps",
        description=PHOTO_DESCRIPTION,
        examples=({"recipe": json.dumps(PHOTO_EXAMPLE), "photos": ["tea.jpg"]},),
    ),
]
UpdateRecipePhotoBody = Annotated[
    RecipePhotoRequest,
    api_multipart_body(
        title="Edit with illustrated steps",
        description=PHOTO_DESCRIPTION + " Include the current revision.",
        examples=({"recipe": json.dumps({**PHOTO_EXAMPLE, "revision": 1}), "photos": ["tea.jpg"]},),
    ),
]


def provide_actor(request: Request[Principal, AuthContext, State]) -> RecipeActor:
    return RecipeActor.owner(request.user.username)


@inject
async def provide_cleanup(
    object_cleaner: FromDishka[PrivateFileObjectCleaner],
    post_commit_actions: FromDishka[PostCommitActions],
) -> ScheduleCleanup:
    def schedule_cleanup(objects: tuple[str, ...]) -> None:
        register_private_object_cleanup(
            object_names=objects,
            object_cleaner=object_cleaner,
            post_commit_actions=post_commit_actions,
        )

    return schedule_cleanup


def provide_target(
    actor: NamedDependency[RecipeActor],
    recipe_id: Annotated[
        str,
        api_path_parameter(
            name="recipe_id",
            title="Recipe ID",
            description="Private recipe or draft identifier.",
            examples=("00000000000000000000000000000001",),
        ),
    ],
) -> RecipeTargetParams:
    return RecipeTargetParams(actor=actor, recipe_id=recipe_id)


def provide_filters(  # noqa: PLR0913
    actor: NamedDependency[RecipeActor],
    page: PageQuery,
    page_size: PageSizeQuery,
    queue: Annotated[
        bool,
        api_query_parameter(
            name="queue",
            title="queue",
            description="List drafts instead of confirmed recipes.",
            examples=(False,),
            ge=None,
            le=None,
            min_items=None,
            max_items=None,
        ),
    ],
    category: Annotated[
        str,
        api_query_parameter(
            name="category",
            title="category",
            description="Exact category or empty for all.",
            examples=("Dinner",),
            ge=None,
            le=None,
            min_items=None,
            max_items=None,
        ),
    ],
    favorite: Annotated[
        bool,
        api_query_parameter(
            name="favorite",
            title="favorite",
            description="Only favorite recipes.",
            examples=(True,),
            ge=None,
            le=None,
            min_items=None,
            max_items=None,
        ),
    ],
    quick: Annotated[
        bool,
        api_query_parameter(
            name="quick",
            title="quick",
            description="Only recipes taking up to 30 minutes.",
            examples=(True,),
            ge=None,
            le=None,
            min_items=None,
            max_items=None,
        ),
    ],
    search_query: SearchQueryFilter = None,
) -> RecipeFilters:
    return RecipeFilters(
        actor=actor,
        page=page,
        page_size=page_size,
        queue=queue,
        category=category,
        favorite=favorite,
        quick=quick,
        search_query=(search_query or "").strip(),
    )


@inject
async def provide_create(
    actor: NamedDependency[RecipeActor],
    current_datetime: FromDishka[datetime],
    data: Annotated[
        RecipeRequest,
        api_json_body(
            title="New draft",
            description=(
                "All fields required. Use blank text, empty lists and null for unknown "
                "measurements."
            ),
            examples=(RECIPE_EXAMPLE,),
        ),
    ],
) -> CreateRecipeParams:
    return CreateRecipeParams(
        actor=actor,
        data=data.to_domain_schema(),
        now=current_datetime,
        photos=[],
    )


@inject
async def provide_photo_create(
    actor: NamedDependency[RecipeActor],
    current_datetime: FromDishka[datetime],
    data: CreateRecipePhotoBody,
) -> CreateRecipeParams:
    return CreateRecipeParams(
        actor=actor,
        data=data.parse_recipe(RecipeRequest).to_domain_schema(),
        now=current_datetime,
        photos=await data.read_photos(),
    )


@inject
async def provide_update(
    target: NamedDependency[RecipeTargetParams],
    current_datetime: FromDishka[datetime],
    data: Annotated[
        RecipeUpdateRequest,
        api_json_body(
            title="Recipe edit",
            description=(
                "Complete recipe and current revision. Confirmed recipes require title, "
                "ingredient and step."
            ),
            examples=({**RECIPE_EXAMPLE, "revision": 1},),
        ),
    ],
) -> UpdateRecipeParams:
    return UpdateRecipeParams(
        actor=target.actor,
        recipe_id=target.recipe_id,
        data=data.to_domain_schema(),
        confirm=False,
        revision=data.revision,
        now=current_datetime,
        photos=[],
    )


@inject
async def provide_photo_update(
    target: NamedDependency[RecipeTargetParams],
    current_datetime: FromDishka[datetime],
    data: UpdateRecipePhotoBody,
) -> UpdateRecipeParams:
    recipe = data.parse_recipe(RecipeUpdateRequest)
    return UpdateRecipeParams(
        actor=target.actor,
        recipe_id=target.recipe_id,
        data=recipe.to_domain_schema(),
        confirm=False,
        revision=recipe.revision,
        now=current_datetime,
        photos=await data.read_photos(),
    )


@inject
async def provide_favorite(
    target: NamedDependency[RecipeTargetParams],
    current_datetime: FromDishka[datetime],
    data: Annotated[
        RecipeFavoriteRequest,
        api_json_body(
            title="Favorite",
            description="Desired favorite state for a confirmed recipe.",
            examples=({"favorite": True},),
        ),
    ],
) -> FavoriteRecipeParams:
    return FavoriteRecipeParams(
        actor=target.actor,
        recipe_id=target.recipe_id,
        favorite=data.favorite,
        now=current_datetime,
    )
