from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine

from infra.postgresql.utils import downgrade, migrate


async def test_existing_recipe_steps_and_events_survive_photo_migration(
    engine: AsyncEngine,
) -> None:
    migrate(revision="0015")
    item_name = "knowledge__knowledge_item_model"
    step_name = "recipes__recipe_step_model"
    event_name = "recipes__recipe_action_model"
    owner = "cook"
    item_id = "1" * 32
    target = {"author_username": owner, "item_id": item_id}
    before = sa.MetaData()
    try:
        async with engine.begin() as conn:
            await conn.run_sync(before.reflect)
            await conn.execute(
                before.tables[item_name]
                .insert()
                .values(
                    id=item_id,
                    author_username=owner,
                    kind="RECIPE",
                    display_name="Tea",
                    description="",
                ),
            )
            await conn.execute(
                before.tables["recipes__recipe_model"]
                .insert()
                .values(
                    **target,
                    sender=owner,
                    confirmed=False,
                    favorite=False,
                    revision=1,
                    category="Drinks",
                ),
            )
            await conn.execute(
                before.tables["recipes__recipe_part_model"]
                .insert()
                .values(
                    **target,
                    position=0,
                    name="Tea",
                ),
            )
            await conn.execute(
                before.tables[step_name]
                .insert()
                .values(
                    **target,
                    part=0,
                    position=0,
                    original="Brew",
                ),
            )
            await conn.execute(
                before.tables[event_name]
                .insert()
                .values(
                    **target,
                    revision=1,
                    actor=owner,
                    action="CREATED",
                    occurred_at=datetime.now(UTC),
                ),
            )
        migrate(revision="0016")
        current = sa.MetaData()
        async with engine.begin() as conn:
            await conn.run_sync(current.reflect)
            step = current.tables[step_name].c
            event = current.tables[event_name].c
            assert (await conn.execute(sa.select(step.original, step.photo_id))).one() == (
                "Brew",
                None,
            )
            assert (await conn.execute(sa.select(event.action, event.changed_fields))).one() == (
                "CREATED",
                [],
            )
        downgrade(revision="0015")
        after = sa.MetaData()
        async with engine.begin() as conn:
            await conn.run_sync(after.reflect)
            assert "photo_id" not in after.tables[step_name].c
            assert "changed_fields" not in after.tables[event_name].c
            assert await conn.scalar(sa.select(after.tables[step_name].c.original)) == "Brew"
            assert await conn.scalar(sa.select(after.tables[event_name].c.actor)) == owner
    finally:
        async with engine.begin() as conn:
            items = before.tables[item_name]
            await conn.execute(items.delete().where(items.c.id == item_id))
        downgrade(revision="base")
