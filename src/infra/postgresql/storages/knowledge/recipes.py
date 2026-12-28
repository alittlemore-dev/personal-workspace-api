from dataclasses import asdict, dataclass

from sqlalchemy import Select, delete, exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.knowledge.exceptions import KnowledgeItemNotFoundError
from core.knowledge.files.enums import KnowledgeFileKind, KnowledgeFileProcessing
from core.knowledge.items.enums import KnowledgeItemKind
from core.knowledge.recipes.enums import RecipeAction
from core.knowledge.recipes.schemas import (
    CreateRecipeParams,
    Recipe,
    RecipeChange,
    RecipeData,
    RecipeEvent,
    RecipeFilters,
    RecipeIngredient,
    RecipePage,
    RecipePart,
    RecipeSource,
    RecipeSummary,
    RecipeTargetParams,
)
from core.knowledge.recipes.storages import RecipesStorage
from infra.postgresql.models.files import FileModel
from infra.postgresql.models.knowledge.files import KnowledgeItemFileModel
from infra.postgresql.models.knowledge.items import KnowledgeItemModel
from infra.postgresql.models.knowledge.recipes import (
    RecipeActionModel,
    RecipeIngredientModel,
    RecipeModel,
    RecipePartModel,
    RecipeStepModel,
)

QUICK_RECIPE_MINUTES = 30


@dataclass(kw_only=True)
class RecipesDatabaseStorage(RecipesStorage):
    session: AsyncSession

    @staticmethod
    def query(author: str) -> Select[RecipeModel, KnowledgeItemModel, str]:
        photo_id = (
            select(KnowledgeItemFileModel.file_id)
            .join(FileModel)
            .where(
                KnowledgeItemFileModel.item_id == RecipeModel.item_id,
                KnowledgeItemFileModel.author_username == author,
                KnowledgeItemFileModel.kind == KnowledgeFileKind.ATTACHMENT,
                KnowledgeItemFileModel.processing
                == KnowledgeFileProcessing.NORMALIZED_RASTER_IMAGE,
                ~exists().where(
                    RecipeStepModel.author_username == author,
                    RecipeStepModel.item_id == KnowledgeItemFileModel.item_id,
                    RecipeStepModel.photo_id == KnowledgeItemFileModel.file_id,
                ),
            )
            .order_by(FileModel.created_at.desc(), FileModel.id.desc())
            .limit(1)
            .scalar_subquery()
        )
        return (
            select(RecipeModel, KnowledgeItemModel, photo_id)
            .join(KnowledgeItemModel)
            .where(
                RecipeModel.author_username == author,
                KnowledgeItemModel.author_username == author,
                KnowledgeItemModel.kind == KnowledgeItemKind.RECIPE,
            )
        )

    @classmethod
    def filtered(cls, filters: RecipeFilters) -> Select[RecipeModel, KnowledgeItemModel, str]:
        author = filters.actor.author_username
        query = cls.query(author).where(RecipeModel.confirmed.is_(not filters.queue))
        if filters.search_query:
            term = filters.search_query.casefold()
            query = query.where(
                func.lower(KnowledgeItemModel.display_name).contains(term, autoescape=True)
                | exists().where(
                    RecipeIngredientModel.item_id == RecipeModel.item_id,
                    RecipeIngredientModel.author_username == author,
                    func.lower(RecipeIngredientModel.product).contains(term, autoescape=True),
                ),
            )
        if filters.category:
            query = query.where(RecipeModel.category == filters.category)
        if filters.favorite:
            query = query.where(RecipeModel.favorite)
        if filters.quick:
            query = query.where(RecipeModel.minutes <= QUICK_RECIPE_MINUTES)
        return query

    @staticmethod
    def summary(row: RecipeModel, item: KnowledgeItemModel, photo_id: str | None) -> RecipeSummary:
        return RecipeSummary(
            id=item.id,
            photo_id=photo_id,
            title=item.display_name,
            updated_at=item.updated_at,
            category=row.category,
            minutes=row.minutes,
            portions=row.portions,
            pieces=row.pieces,
            weight_grams=row.weight_grams,
            sender=row.sender,
            revision=row.revision,
            confirmed=row.confirmed,
            favorite=row.favorite,
        )

    async def list_recipes(self, filters: RecipeFilters) -> RecipePage:
        query = self.filtered(filters)
        total = await self.session.scalar(select(func.count()).select_from(query.subquery()))
        owned = RecipeModel.author_username == filters.actor.author_username
        queue = await self.session.scalar(
            select(func.count()).select_from(RecipeModel).where(owned, ~RecipeModel.confirmed),
        )
        categories = await self.session.scalars(
            select(RecipeModel.category)
            .where(owned, RecipeModel.confirmed, RecipeModel.category != "")
            .distinct()
            .order_by(RecipeModel.category),
        )
        rows = await self.session.execute(
            query.order_by(KnowledgeItemModel.updated_at.desc(), RecipeModel.item_id)
            .limit(filters.page_size)
            .offset((filters.page - 1) * filters.page_size),
        )
        return RecipePage(
            items=[self.summary(row, item, photo_id) for row, item, photo_id in rows],
            total_count=total or 0,
            queue_count=queue or 0,
            categories=list(categories),
        )

    async def random_recipe(self, filters: RecipeFilters) -> RecipeSummary:
        query = self.filtered(filters).where(RecipeModel.confirmed).order_by(func.random()).limit(1)
        result = (await self.session.execute(query)).one_or_none()
        if result is None:
            raise KnowledgeItemNotFoundError
        return self.summary(result[0], result[1], result[2])

    async def list_sources(self, author_username: str) -> list[RecipeSource]:
        query = (
            select(RecipePartModel, KnowledgeItemModel.display_name, RecipeModel.revision)
            .select_from(RecipePartModel)
            .join(RecipeModel)
            .join(KnowledgeItemModel)
            .where(
                RecipeModel.author_username == author_username,
                RecipeModel.confirmed,
                KnowledgeItemModel.author_username == author_username,
                RecipePartModel.author_username == author_username,
            )
            .order_by(
                KnowledgeItemModel.display_name,
                RecipeModel.item_id,
                RecipePartModel.position,
            )
        )
        return [
            RecipeSource(
                id=row.item_id,
                title=title,
                name=row.name,
                position=row.position,
                revision=revision,
            )
            for row, title, revision in await self.session.execute(query)
        ]

    async def get(self, target: RecipeTargetParams, *, lock: bool) -> Recipe:
        author = target.actor.author_username
        query = (
            self.query(author)
            .where(RecipeModel.item_id == target.recipe_id)
            .with_for_update(read=not lock)
        )
        result = (
            await self.session.execute(query.execution_options(populate_existing=True))
        ).one_or_none()
        if result is None:
            raise KnowledgeItemNotFoundError
        row, item, photo_id = result
        parts = [
            RecipePart(name=p.name, parent=p.parent, steps=[], ingredients=[], step_photo_ids=[])
            for p in await self.session.scalars(
                select(RecipePartModel)
                .where(
                    RecipePartModel.author_username == author,
                    RecipePartModel.item_id == item.id,
                )
                .order_by(RecipePartModel.position),
            )
        ]
        for ingredient in await self.session.scalars(
            select(RecipeIngredientModel)
            .where(
                RecipeIngredientModel.author_username == author,
                RecipeIngredientModel.item_id == item.id,
            )
            .order_by(RecipeIngredientModel.part, RecipeIngredientModel.position),
        ):
            parts[ingredient.part].ingredients.append(
                RecipeIngredient(
                    original=ingredient.original,
                    product=ingredient.product,
                    quantity=ingredient.quantity,
                    upper_quantity=ingredient.upper_quantity,
                    unit=ingredient.unit,
                    note=ingredient.note,
                ),
            )
        for step in await self.session.scalars(
            select(RecipeStepModel)
            .where(RecipeStepModel.author_username == author, RecipeStepModel.item_id == item.id)
            .order_by(RecipeStepModel.part, RecipeStepModel.position),
        ):
            part = parts[step.part]
            part.steps.append(step.original)
            if part.step_photo_ids is not None:
                part.step_photo_ids.append(step.photo_id)
        history = [
            RecipeEvent(
                action=e.action,
                actor=e.actor,
                occurred_at=e.occurred_at,
                revision=e.revision,
                changed_fields=e.changed_fields,
            )
            for e in await self.session.scalars(
                select(RecipeActionModel)
                .where(
                    RecipeActionModel.author_username == author,
                    RecipeActionModel.item_id == item.id,
                )
                .order_by(RecipeActionModel.revision.desc()),
            )
        ]
        return Recipe(
            **asdict(self.summary(row, item, photo_id)),
            notes=item.description,
            sender_id=row.sender_id,
            parts=parts,
            history=history,
        )

    async def create(self, item_id: str, params: CreateRecipeParams) -> None:
        data = params.data
        self.session.add(
            RecipeModel(
                item_id=item_id,
                author_username=params.actor.author_username,
                sender_id=params.actor.connection_id,
                sender=params.actor.name,
                revision=1,
                confirmed=False,
                favorite=False,
                category=data.category,
                minutes=data.minutes,
                portions=data.portions,
                pieces=data.pieces,
                weight_grams=data.weight_grams,
            ),
        )
        await self.session.flush()
        change = RecipeChange(
            target=RecipeTargetParams(actor=params.actor, recipe_id=item_id),
            revision=1,
            action=RecipeAction.CREATED,
            changed_fields=[],
            now=params.now,
        )
        await self.write_parts(change.target, data.parts)
        await self.record(change)

    async def replace(self, change: RecipeChange, data: RecipeData, *, confirmed: bool) -> None:
        author = change.target.actor.author_username
        item_id = change.target.recipe_id
        await self.session.execute(
            update(RecipeModel)
            .where(RecipeModel.author_username == author, RecipeModel.item_id == item_id)
            .values(
                category=data.category,
                minutes=data.minutes,
                portions=data.portions,
                pieces=data.pieces,
                weight_grams=data.weight_grams,
                confirmed=confirmed,
                revision=change.revision,
            ),
        )
        await self.session.execute(
            delete(RecipePartModel).where(
                RecipePartModel.item_id == item_id,
                RecipePartModel.author_username == author,
            ),
        )
        await self.write_parts(change.target, data.parts)
        await self.record(change)

    async def write_parts(self, target: RecipeTargetParams, parts: list[RecipePart]) -> None:
        author = target.actor.author_username
        item_id = target.recipe_id
        self.session.add_all(
            RecipePartModel(
                item_id=item_id,
                author_username=author,
                name=part.name,
                parent=part.parent,
                position=i,
            )
            for i, part in enumerate(parts)
        )
        await self.session.flush()
        for i, part in enumerate(parts):
            self.session.add_all(
                RecipeIngredientModel(
                    item_id=item_id,
                    author_username=author,
                    part=i,
                    position=j,
                    **asdict(line),
                )
                for j, line in enumerate(part.ingredients)
            )
            self.session.add_all(
                RecipeStepModel(
                    item_id=item_id,
                    author_username=author,
                    part=i,
                    position=j,
                    original=step,
                    photo_id=part.step_photo_ids[j] if part.step_photo_ids is not None else None,
                )
                for j, step in enumerate(part.steps)
            )

    async def set_favorite(self, change: RecipeChange, *, favorite: bool) -> None:
        await self.session.execute(
            update(RecipeModel)
            .where(
                RecipeModel.author_username == change.target.actor.author_username,
                RecipeModel.item_id == change.target.recipe_id,
            )
            .values(favorite=favorite, revision=change.revision),
        )
        await self.record(change)

    async def record(self, change: RecipeChange) -> None:
        actor = change.target.actor
        self.session.add(
            RecipeActionModel(
                item_id=change.target.recipe_id,
                author_username=actor.author_username,
                actor=actor.name,
                actor_id=actor.connection_id,
                action=change.action,
                revision=change.revision,
                occurred_at=change.now,
                changed_fields=change.changed_fields,
            ),
        )
        await self.session.flush()
