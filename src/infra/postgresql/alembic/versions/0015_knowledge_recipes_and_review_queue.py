from alembic import op
import sqlalchemy as sa
from sqlalchemy_dev_utils.types.datetime import UTCDateTime


revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # PostgreSQL enum labels cannot be added through Alembic's column operations.
    op.execute(sa.text("ALTER TYPE knowledge_item_kind_enum ADD VALUE 'RECIPE'"))
    op.create_table(
        "recipes__recipe_model",
        sa.Column("item_id", sa.String(length=32), nullable=False),
        sa.Column("author_username", sa.String(length=255), nullable=False),
        sa.Column("sender_id", sa.String(length=32), nullable=True),
        sa.Column("sender", sa.Text(), nullable=False),
        sa.Column("confirmed", sa.Boolean(), nullable=False),
        sa.Column("favorite", sa.Boolean(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("category", sa.String(length=255), nullable=False),
        sa.Column("minutes", sa.Integer(), nullable=True),
        sa.Column("portions", sa.Integer(), nullable=True),
        sa.Column("pieces", sa.Integer(), nullable=True),
        sa.Column("weight_grams", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["item_id", "author_username"],
            [
                "knowledge__knowledge_item_model.id",
                "knowledge__knowledge_item_model.author_username",
            ],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("item_id"),
        sa.UniqueConstraint("item_id", "author_username"),
    )
    op.create_index(
        "recipe_author_status_idx",
        "recipes__recipe_model",
        ["author_username", "confirmed", "item_id"],
        unique=False,
    )
    op.create_table(
        "recipes__recipe_action_model",
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column(
            "action",
            sa.Enum(
                "CREATED",
                "EDITED",
                "CONFIRMED",
                "FAVORITED",
                "UNFAVORITED",
                name="recipe_action_enum",
            ),
            nullable=False,
        ),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("actor_id", sa.String(length=32), nullable=True),
        sa.Column(
            "occurred_at",
            UTCDateTime(),
            nullable=False,
        ),
        sa.Column("item_id", sa.String(length=32), nullable=False),
        sa.Column("author_username", sa.String(length=255), nullable=False),
        sa.ForeignKeyConstraint(
            ["item_id", "author_username"],
            ["recipes__recipe_model.item_id", "recipes__recipe_model.author_username"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("revision", "item_id"),
    )
    op.create_table(
        "recipes__recipe_part_model",
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("parent", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("item_id", sa.String(length=32), nullable=False),
        sa.Column("author_username", sa.String(length=255), nullable=False),
        sa.CheckConstraint(
            sa.or_(
                sa.and_(sa.column("position") == 0,sa.column("parent").is_(None)),
                sa.and_(sa.column("position") > 0,sa.column("parent").is_not(None),sa.column("parent") < sa.column("position")),
            ),
            name="recipe_part_order",
        ),
        sa.ForeignKeyConstraint(
            ["item_id", "author_username", "parent"],
            [
                "recipes__recipe_part_model.item_id",
                "recipes__recipe_part_model.author_username",
                "recipes__recipe_part_model.position",
            ],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["item_id", "author_username"],
            ["recipes__recipe_model.item_id", "recipes__recipe_model.author_username"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("position", "item_id"),
        sa.UniqueConstraint("item_id", "author_username", "position"),
    )
    op.create_table(
        "recipes__recipe_ingredient_model",
        sa.Column("product", sa.Text(), nullable=False),
        sa.Column("quantity", sa.Text(), nullable=False),
        sa.Column("upper_quantity", sa.Text(), nullable=False),
        sa.Column("unit", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("item_id", sa.String(length=32), nullable=False),
        sa.Column("author_username", sa.String(length=255), nullable=False),
        sa.Column("part", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("original", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["item_id", "author_username", "part"],
            [
                "recipes__recipe_part_model.item_id",
                "recipes__recipe_part_model.author_username",
                "recipes__recipe_part_model.position",
            ],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("item_id", "part", "position"),
    )
    op.create_table(
        "recipes__recipe_step_model",
        sa.Column("item_id", sa.String(length=32), nullable=False),
        sa.Column("author_username", sa.String(length=255), nullable=False),
        sa.Column("part", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("original", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["item_id", "author_username", "part"],
            [
                "recipes__recipe_part_model.item_id",
                "recipes__recipe_part_model.author_username",
                "recipes__recipe_part_model.position",
            ],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("item_id", "part", "position"),
    )


def downgrade() -> None:
    items = sa.table("knowledge__knowledge_item_model", sa.column("kind"))
    if op.get_bind().scalar(sa.select(sa.exists().where(sa.cast(items.c.kind, sa.Text) == "RECIPE"))):
        raise RuntimeError("Cannot downgrade with saved recipes or drafts")
    op.drop_table("recipes__recipe_step_model")
    op.drop_table("recipes__recipe_ingredient_model")
    op.drop_table("recipes__recipe_part_model")
    op.drop_table("recipes__recipe_action_model")
    op.drop_index("recipe_author_status_idx", table_name="recipes__recipe_model")
    op.drop_table("recipes__recipe_model")
    sa.Enum(name="recipe_action_enum").drop(op.get_bind())
    previous = sa.Enum("DATE", "PERSON", name="knowledge_item_kind_previous")
    previous.create(op.get_bind())
    op.alter_column(
        "knowledge__knowledge_item_model",
        "kind",
        type_=previous,
        postgresql_using="kind::text::knowledge_item_kind_previous",
    )
    sa.Enum(name="knowledge_item_kind_enum").drop(op.get_bind())
    # Alembic has no operation for renaming a PostgreSQL enum type.
    op.execute(sa.text("ALTER TYPE knowledge_item_kind_previous RENAME TO knowledge_item_kind_enum"))
