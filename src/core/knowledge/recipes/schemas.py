from dataclasses import dataclass, replace
from datetime import datetime
from typing import Self

from core.knowledge.exceptions import InvalidKnowledgeDataError, KnowledgeConflictError
from core.knowledge.recipes.enums import RecipeAction
from core.telegram.enums import TelegramConnectionState
from core.telegram.exceptions import TelegramAccessError
from core.telegram.schemas import TelegramConnection


@dataclass(frozen=True, slots=True, kw_only=True)
class RecipeActor:
    author_username: str
    connection_id: str | None
    name: str

    @classmethod
    def owner(cls, username: str) -> Self:
        return cls(author_username=username, connection_id=None, name=username)

    @classmethod
    def participant(cls, connection: TelegramConnection) -> Self:
        if connection.state != TelegramConnectionState.ACTIVE:
            raise TelegramAccessError
        return cls(
            author_username=connection.owner_username,
            connection_id=connection.id,
            name=connection.label or connection.first_name,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class RecipeIngredient:
    original: str
    product: str
    quantity: str
    upper_quantity: str
    unit: str
    note: str


@dataclass(frozen=True, slots=True, kw_only=True)
class RecipePart:
    name: str
    parent: int | None
    ingredients: list[RecipeIngredient]
    steps: list[str]
    step_photo_ids: list[str | None] | None

    def with_photos(self, previous: Self | None) -> Self:
        if self.step_photo_ids is not None:
            if len(self.step_photo_ids) != len(self.steps):
                raise InvalidKnowledgeDataError
            return self
        if previous and previous.step_photo_ids and any(previous.step_photo_ids):
            if self.steps != previous.steps:
                raise KnowledgeConflictError
            return replace(self, step_photo_ids=previous.step_photo_ids)
        return replace(self, step_photo_ids=[None] * len(self.steps))


@dataclass(frozen=True, slots=True, kw_only=True)
class RecipePhoto:
    name: str
    mime_type: str
    content: bytes


@dataclass(frozen=True, slots=True, kw_only=True)
class RecipeData:
    title: str
    category: str
    notes: str
    minutes: int | None
    portions: int | None
    pieces: int | None
    weight_grams: int | None
    parts: list[RecipePart]

    @property
    def photo_ids(self) -> list[str]:
        return [
            photo for part in self.parts for photo in part.step_photo_ids or [] if photo is not None
        ]

    def prepare_photos(self, previous: Self | None, upload_count: int) -> Self:
        old = previous.parts if previous else []
        data = replace(
            self,
            parts=[
                part.with_photos(old[i] if i < len(old) else None)
                for i, part in enumerate(self.parts)
            ],
        )
        ids = data.photo_ids
        current = set(previous.photo_ids) if previous else set()
        uploads = {f"upload:{index}" for index in range(upload_count)}
        if len(ids) != len(set(ids)) or set(ids) - current != uploads:
            raise InvalidKnowledgeDataError
        if current - set(ids) and all(part.step_photo_ids is None for part in self.parts):
            raise KnowledgeConflictError
        return data

    def resolve_photos(self, uploaded: dict[str, str]) -> Self:
        return replace(
            self,
            parts=[
                replace(
                    part,
                    step_photo_ids=[
                        uploaded.get(photo, photo) if photo is not None else None
                        for photo in part.step_photo_ids or []
                    ],
                )
                for part in self.parts
            ],
        )

    def changes_since(self, previous: Self) -> list[str]:
        changed = {
            "title": self.title != previous.title,
            "category": self.category != previous.category,
            "minutes": self.minutes != previous.minutes,
            "portions": self.portions != previous.portions,
            "pieces": self.pieces != previous.pieces,
            "weightGrams": self.weight_grams != previous.weight_grams,
            "notes": self.notes != previous.notes,
            "parts": [(p.name, p.parent) for p in self.parts]
            != [(p.name, p.parent) for p in previous.parts],
            "ingredients": self.ingredient_rows != previous.ingredient_rows,
            "steps": self.step_rows != previous.step_rows,
            "stepPhotos": self.photo_positions != previous.photo_positions,
        }
        return [name for name, different in changed.items() if different]

    @property
    def ingredient_rows(self) -> list[tuple[int, str]]:
        return [(i, row.original) for i, p in enumerate(self.parts) for row in p.ingredients]

    @property
    def step_rows(self) -> list[tuple[int, str]]:
        return [(i, step) for i, p in enumerate(self.parts) for step in p.steps]

    @property
    def photo_positions(self) -> dict[tuple[int, int], str]:
        return {
            (i, j): photo
            for i, part in enumerate(self.parts)
            for j, photo in enumerate(part.step_photo_ids or [])
            if photo is not None
        }

    def validate(self, *, confirmed: bool) -> None:
        if not self.parts or self.parts[0].parent is not None:
            raise InvalidKnowledgeDataError
        for position, part in enumerate(self.parts[1:], start=1):
            if part.parent is None or not 0 <= part.parent < position:
                raise InvalidKnowledgeDataError
        if confirmed and not (
            self.title.strip()
            and any(row.original.strip() for part in self.parts for row in part.ingredients)
            and any(step.strip() for part in self.parts for step in part.steps)
        ):
            raise InvalidKnowledgeDataError


@dataclass(frozen=True, slots=True, kw_only=True)
class RecipeEvent:
    action: RecipeAction
    actor: str
    occurred_at: datetime
    revision: int
    changed_fields: list[str]


@dataclass(frozen=True, slots=True, kw_only=True)
class RecipeSummary:
    id: str
    photo_id: str | None
    title: str
    category: str
    minutes: int | None
    portions: int | None
    pieces: int | None
    weight_grams: int | None
    sender: str
    confirmed: bool
    favorite: bool
    revision: int
    updated_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class Recipe(RecipeSummary):
    sender_id: str | None
    notes: str
    parts: list[RecipePart]
    history: list[RecipeEvent]

    def data(self) -> RecipeData:
        return RecipeData(
            title=self.title,
            category=self.category,
            notes=self.notes,
            minutes=self.minutes,
            portions=self.portions,
            pieces=self.pieces,
            weight_grams=self.weight_grams,
            parts=self.parts,
        )

    def require_editor(self, actor: RecipeActor) -> None:
        if actor.connection_id is not None and actor.connection_id != self.sender_id:
            raise TelegramAccessError

    def check_revision(self, revision: int) -> None:
        if self.revision != revision:
            raise KnowledgeConflictError


@dataclass(frozen=True, slots=True, kw_only=True)
class RecipeFilters:
    actor: RecipeActor
    page: int
    page_size: int
    queue: bool = False
    search_query: str = ""
    category: str = ""
    favorite: bool = False
    quick: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class RecipePage:
    items: list[RecipeSummary]
    total_count: int
    queue_count: int
    categories: list[str]


@dataclass(frozen=True, slots=True, kw_only=True)
class RecipeSource:
    id: str
    title: str
    position: int
    name: str
    revision: int


@dataclass(frozen=True, slots=True, kw_only=True)
class RecipeTargetParams:
    actor: RecipeActor
    recipe_id: str


@dataclass(frozen=True, slots=True, kw_only=True)
class CreateRecipeParams:
    actor: RecipeActor
    data: RecipeData
    now: datetime
    photos: list[RecipePhoto]


@dataclass(frozen=True, slots=True, kw_only=True)
class UpdateRecipeParams(RecipeTargetParams):
    confirm: bool
    data: RecipeData
    now: datetime
    revision: int
    photos: list[RecipePhoto]


@dataclass(frozen=True, slots=True, kw_only=True)
class FavoriteRecipeParams(RecipeTargetParams):
    favorite: bool
    now: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class RecipeChange:
    target: RecipeTargetParams
    revision: int
    action: RecipeAction
    now: datetime
    changed_fields: list[str]


@dataclass(frozen=True, slots=True, kw_only=True)
class RecipeUpdateResult:
    recipe: Recipe
    object_names_to_delete: tuple[str, ...]
