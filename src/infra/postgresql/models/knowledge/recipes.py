from datetime import datetime

from sqlalchemy import (
    ARRAY,
    CheckConstraint,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    and_,
    or_,
)
from sqlalchemy.orm import Mapped, declared_attr, mapped_column
from sqlalchemy_dev_utils.types.datetime import UTCDateTime

from core.knowledge.recipes.enums import RecipeAction
from infra.postgresql.models.base import BaseModel, TableArgs
from infra.postgresql.models.knowledge.files import KnowledgeItemFileModel
from infra.postgresql.models.knowledge.items import KnowledgeItemModel


class RecipeModel(BaseModel):
    item_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    author_username: Mapped[str] = mapped_column(String(255))
    sender_id: Mapped[str | None] = mapped_column(String(32))
    sender: Mapped[str] = mapped_column(Text)
    confirmed: Mapped[bool] = mapped_column()
    favorite: Mapped[bool]
    revision: Mapped[int]
    category: Mapped[str] = mapped_column(String(255))
    minutes: Mapped[int | None]
    portions: Mapped[int | None]
    pieces: Mapped[int | None]
    weight_grams: Mapped[int | None]

    @declared_attr.directive
    @classmethod
    def __table_args__(cls) -> TableArgs:
        return (
            UniqueConstraint(cls.item_id, cls.author_username),
            ForeignKeyConstraint(
                [cls.item_id, cls.author_username],
                [KnowledgeItemModel.id, KnowledgeItemModel.author_username],
                ondelete="CASCADE",
            ),
            Index("recipe_author_status_idx", cls.author_username, cls.confirmed, cls.item_id),
        )


class RecipeChild:
    item_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    author_username: Mapped[str] = mapped_column(String(255))

    @classmethod
    def recipe_constraint(cls) -> ForeignKeyConstraint:
        return ForeignKeyConstraint(
            [cls.item_id, cls.author_username],
            [RecipeModel.item_id, RecipeModel.author_username],
            ondelete="CASCADE",
        )


class RecipeActionModel(RecipeChild, BaseModel):
    revision: Mapped[int] = mapped_column(primary_key=True)
    action: Mapped[RecipeAction] = mapped_column(
        Enum(RecipeAction, name="recipe_action_enum", native_enum=True),
    )
    actor: Mapped[str] = mapped_column(Text)
    actor_id: Mapped[str | None] = mapped_column(String(32))
    occurred_at: Mapped[datetime] = mapped_column(UTCDateTime)
    changed_fields: Mapped[list[str]] = mapped_column(ARRAY(String(32)))

    @declared_attr.directive
    @classmethod
    def __table_args__(cls) -> TableArgs:
        return (cls.recipe_constraint(),)


class RecipePartModel(RecipeChild, BaseModel):
    position: Mapped[int] = mapped_column(primary_key=True)
    parent: Mapped[int | None] = mapped_column()
    name: Mapped[str] = mapped_column(String(255))

    @declared_attr.directive
    @classmethod
    def __table_args__(cls) -> TableArgs:
        return (
            cls.recipe_constraint(),
            UniqueConstraint(cls.item_id, cls.author_username, cls.position),
            ForeignKeyConstraint(
                [cls.item_id, cls.author_username, cls.parent],
                [cls.item_id, cls.author_username, cls.position],
                ondelete="CASCADE",
            ),
            CheckConstraint(
                or_(
                    and_(cls.position == 0, cls.parent.is_(None)),
                    and_(cls.position > 0, cls.parent.is_not(None), cls.parent < cls.position),
                ),
                name="recipe_part_order",
            ),
        )


class RecipeLine:
    item_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    author_username: Mapped[str] = mapped_column(String(255))
    part: Mapped[int] = mapped_column(primary_key=True)
    position: Mapped[int] = mapped_column(primary_key=True)
    original: Mapped[str] = mapped_column(Text)

    @declared_attr.directive
    @classmethod
    def __table_args__(cls) -> TableArgs:
        return (
            ForeignKeyConstraint(
                [cls.item_id, cls.author_username, cls.part],
                [
                    RecipePartModel.item_id,
                    RecipePartModel.author_username,
                    RecipePartModel.position,
                ],
                ondelete="CASCADE",
            ),
        )


class RecipeIngredientModel(RecipeLine, BaseModel):
    product: Mapped[str] = mapped_column(Text)
    quantity: Mapped[str] = mapped_column(Text)
    upper_quantity: Mapped[str] = mapped_column(Text)
    unit: Mapped[str] = mapped_column(Text)
    note: Mapped[str] = mapped_column(Text)


class RecipeStepModel(RecipeLine, BaseModel):
    photo_id: Mapped[str | None] = mapped_column(
        ForeignKey(KnowledgeItemFileModel.file_id, ondelete="SET NULL"),
        unique=True,
    )
