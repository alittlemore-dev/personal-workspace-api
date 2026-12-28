from datetime import datetime
from typing import Annotated

from litestar.datastructures import UploadFile
from pydantic import ConfigDict, Field, ValidationError, model_validator

from core.files.exceptions import FileSizeTooLargeError
from core.knowledge.exceptions import InvalidKnowledgeDataError
from core.knowledge.recipes.enums import RecipeAction
from core.knowledge.recipes.parsers import IngredientParser
from core.knowledge.recipes.schemas import RecipeData, RecipePart, RecipePhoto
from entrypoints.litestar.api.schemas import CamelCaseSchema
from entrypoints.litestar.api.validation import KnowledgeDescriptionText, ShortText
from infra.config.constants import constants

Measurement = Annotated[int, Field(gt=0, le=2147483647, strict=True)]


class RecipePartRequest(CamelCaseSchema):
    model_config = ConfigDict(
        json_schema_extra={"required": ["parent", "name", "ingredients", "steps"]},
    )
    parent: Annotated[
        int | None,
        Field(description="Index of an earlier parent. Only the first (main) part has null."),
    ]
    name: ShortText
    ingredients: list[KnowledgeDescriptionText]
    steps: list[KnowledgeDescriptionText]
    step_photo_ids: Annotated[
        list[str | None] | None,
        Field(
            description=(
                "One entry per step. Use null for no photo, an existing step photo ID of "
                "this recipe to keep it, or upload:N for the zero-based multipart photos index. "
                "Omit for legacy edits that leave illustrated steps unchanged."
            ),
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def accept_legacy_steps(cls, value: object) -> object:
        if (
            isinstance(value, dict)
            and "stepPhotoIds" not in value
            and "step_photo_ids" not in value
        ):
            return {**value, "stepPhotoIds": None}
        return value

    def to_domain_schema(self) -> RecipePart:
        photos = self.step_photo_ids
        if photos is not None:
            if len(photos) != len(self.steps):
                raise InvalidKnowledgeDataError
            if any(
                photo is not None and not self.steps[i].strip() for i, photo in enumerate(photos)
            ):
                raise InvalidKnowledgeDataError
            photos = [photo for i, photo in enumerate(photos) if self.steps[i].strip()]
        return RecipePart(
            name=self.name.strip(),
            parent=self.parent,
            ingredients=[IngredientParser.parse(line) for line in self.ingredients if line.strip()],
            steps=[step for step in self.steps if step.strip()],
            step_photo_ids=photos,
        )


class RecipeRequest(CamelCaseSchema):
    title: ShortText
    category: ShortText
    notes: KnowledgeDescriptionText
    minutes: Measurement | None
    portions: Measurement | None
    pieces: Measurement | None
    weight_grams: Measurement | None
    parts: Annotated[list[RecipePartRequest], Field(min_length=1)]

    def to_domain_schema(self) -> RecipeData:
        return RecipeData(
            title=self.title.strip(),
            category=self.category.strip(),
            notes=self.notes,
            minutes=self.minutes,
            portions=self.portions,
            pieces=self.pieces,
            weight_grams=self.weight_grams,
            parts=[part.to_domain_schema() for part in self.parts],
        )


class RecipeUpdateRequest(RecipeRequest):
    revision: Annotated[int, Field(ge=1)]


class RecipePhotoRequest(CamelCaseSchema):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    recipe: Annotated[str, Field(description="JSON recipe, including revision for edits.")]
    photos: list[UploadFile]

    def parse_recipe[T: RecipeRequest](self, schema: type[T]) -> T:
        try:
            return schema.model_validate_json(self.recipe)
        except ValidationError as exc:
            raise InvalidKnowledgeDataError from exc

    async def read_photos(self) -> list[RecipePhoto]:
        photos = [
            RecipePhoto(
                name=file.filename,
                mime_type=file.content_type or "application/octet-stream",
                content=await file.read(constants.knowledge_files.photo_max_size_bytes + 1),
            )
            for file in self.photos
        ]
        size = sum(len(photo.content) for photo in photos)
        if size > constants.files.attachment_max_size_bytes:
            raise FileSizeTooLargeError(
                size_bytes=size,
                max_size_bytes=constants.files.attachment_max_size_bytes,
            )
        return photos


class RecipeFavoriteRequest(CamelCaseSchema):
    favorite: bool


class RecipeSummaryResponse(CamelCaseSchema):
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


class RecipeIngredientResponse(CamelCaseSchema):
    original: str
    product: str
    quantity: str
    upper_quantity: str
    unit: str
    note: str


class RecipePartResponse(CamelCaseSchema):
    parent: int | None
    name: str
    ingredients: list[RecipeIngredientResponse]
    steps: list[str]
    step_photo_ids: list[str | None]


class RecipeEventResponse(CamelCaseSchema):
    action: RecipeAction
    actor: str
    occurred_at: datetime
    revision: int
    changed_fields: list[str]


class RecipeResponse(RecipeSummaryResponse):
    notes: str
    parts: list[RecipePartResponse]
    history: list[RecipeEventResponse]


class RecipeSourceResponse(CamelCaseSchema):
    id: str
    title: str
    name: str
    position: int
    revision: int


class RecipePageResponse(CamelCaseSchema):
    items: list[RecipeSummaryResponse]
    total_count: int
    queue_count: int
    categories: list[str]
