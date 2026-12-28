import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine

from infra.postgresql.utils import downgrade, migrate


async def test_recipes_preserve_existing_knowledge(engine: AsyncEngine) -> None:
    migrate(revision="0014")
    try:
        table_name = "knowledge__knowledge_item_model"
        before = sa.MetaData()
        async with engine.begin() as conn:
            await conn.run_sync(before.reflect)
            table = before.tables[table_name]
            await conn.execute(
                table.insert().values(
                    kind="PERSON",
                    display_name="Name",
                    author_username="owner",
                    description="",
                ),
            )
        migrate(revision="0015")
        current = sa.MetaData()
        async with engine.begin() as conn:
            await conn.run_sync(current.reflect)
            assert "recipes__recipe_part_model" in current.tables
            table = current.tables[table_name]
            assert isinstance(table.c.kind.type, sa.Enum)
            assert "RECIPE" in table.c.kind.type.enums
            assert await conn.scalar(sa.select(table.c.display_name)) == "Name"
        downgrade(revision="0014")
        after = sa.MetaData()
        async with engine.begin() as conn:
            await conn.run_sync(after.reflect)
            assert "recipes__recipe_model" not in after.tables
            kind = after.tables[table_name].c.kind.type
            assert isinstance(kind, sa.Enum)
            assert "RECIPE" not in kind.enums
            assert await conn.scalar(sa.select(after.tables[table_name].c.kind)) == "PERSON"
    finally:
        downgrade(revision="base")
