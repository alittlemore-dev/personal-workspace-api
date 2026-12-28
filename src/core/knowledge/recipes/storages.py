from abc import ABC, abstractmethod

from core.knowledge.recipes.schemas import (
    CreateRecipeParams,
    Recipe,
    RecipeChange,
    RecipeData,
    RecipeFilters,
    RecipePage,
    RecipeSource,
    RecipeSummary,
    RecipeTargetParams,
)


class RecipesStorage(ABC):
    @abstractmethod
    async def get(self, target: RecipeTargetParams, *, lock: bool) -> Recipe: ...

    @abstractmethod
    async def list_recipes(self, filters: RecipeFilters) -> RecipePage: ...

    @abstractmethod
    async def random_recipe(self, filters: RecipeFilters) -> RecipeSummary: ...

    @abstractmethod
    async def list_sources(self, author_username: str) -> list[RecipeSource]: ...

    @abstractmethod
    async def create(self, item_id: str, params: CreateRecipeParams) -> None: ...

    @abstractmethod
    async def replace(self, change: RecipeChange, data: RecipeData, *, confirmed: bool) -> None: ...

    @abstractmethod
    async def set_favorite(self, change: RecipeChange, *, favorite: bool) -> None: ...
