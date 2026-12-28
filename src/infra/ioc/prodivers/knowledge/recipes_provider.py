from dishka import Provider, Scope, provide

from core.knowledge.recipes.services import RecipePhotosService
from core.knowledge.recipes.storages import RecipesStorage
from core.knowledge.recipes.use_cases import RecipesUseCase
from infra.postgresql.storages.knowledge.recipes import RecipesDatabaseStorage


class KnowledgeRecipesProvider(Provider):
    scope = Scope.REQUEST
    storage = provide(RecipesDatabaseStorage, provides=RecipesStorage)
    photos = provide(RecipePhotosService)
    use_case = provide(RecipesUseCase)
