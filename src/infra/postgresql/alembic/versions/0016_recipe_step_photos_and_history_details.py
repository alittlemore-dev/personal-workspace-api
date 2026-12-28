from alembic import op
import sqlalchemy as sa


revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "recipes__recipe_action_model",
        sa.Column("changed_fields", sa.ARRAY(sa.String(length=32)), nullable=False, server_default="{}"),
    )
    op.alter_column("recipes__recipe_action_model", "changed_fields", server_default=None)
    op.add_column(
        "recipes__recipe_step_model",
        sa.Column("photo_id", sa.String(length=32), nullable=True),
    )
    op.create_unique_constraint("recipes__recipe_step_model_photo_id_key", "recipes__recipe_step_model", ["photo_id"])
    op.create_foreign_key(
        "recipes__recipe_step_model_photo_id_fkey",
        "recipes__recipe_step_model",
        "knowledge__knowledge_item_file_model",
        ["photo_id"],
        ["file_id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    steps = sa.table("recipes__recipe_step_model", sa.column("photo_id"))
    if op.get_bind().scalar(sa.select(sa.exists().where(steps.c.photo_id.is_not(None)))):
        raise RuntimeError("Cannot downgrade with saved recipe step photos")
    op.drop_constraint("recipes__recipe_step_model_photo_id_fkey", "recipes__recipe_step_model", type_="foreignkey")
    op.drop_constraint("recipes__recipe_step_model_photo_id_key", "recipes__recipe_step_model", type_="unique")
    op.drop_column("recipes__recipe_step_model", "photo_id")
    op.drop_column("recipes__recipe_action_model", "changed_fields")
