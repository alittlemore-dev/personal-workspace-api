from collections.abc import Generator

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine

from infra.postgresql.utils import downgrade, migrate
from tests.helpers.factories.migrations import MigrationFactoryHelper

TRANSACTIONS = "finance__finance_transaction_model"
ATTACHMENTS = "finance_attachments__finance_attachment_model"


@pytest.fixture
def old_journal() -> Generator[None]:
    migrate(revision="0006")
    yield
    downgrade(revision="base")


async def test_finance_receipts_upgrade_preserves_ordinary_transactions_and_guards_downgrade(
    engine: AsyncEngine,
    old_journal: None,
) -> None:
    _ = old_journal
    async with engine.begin() as conn:
        await MigrationFactoryHelper.finance_rows(conn, False)
    migrate(revision="0013")
    before = sa.MetaData()
    async with engine.begin() as conn:
        await conn.run_sync(before.reflect)
        old = (await conn.execute(sa.select(before.tables[TRANSACTIONS]))).mappings().one()

    migrate(revision="0014")
    current = sa.MetaData()
    async with engine.begin() as conn:
        await conn.run_sync(current.reflect)
        table = current.tables[TRANSACTIONS]
        assert (await conn.execute(sa.select(table))).mappings().one() == {**old, "receipt": None}
        assert (
            await conn.scalar(sa.select(sa.func.count()).select_from(current.tables[ATTACHMENTS]))
            == 0
        )
        await conn.execute(
            table.update().values(receipt={"discount": "0", "items": [{"amount": "10"}]}),
        )
    try:
        with pytest.raises(RuntimeError, match="downgrade"):
            downgrade(revision="0013")
    finally:
        async with engine.begin() as conn:
            await conn.execute(table.update().values(receipt=sa.null()))
    downgrade(revision="0013")
    after = sa.MetaData()
    async with engine.begin() as conn:
        await conn.run_sync(after.reflect)
        assert ATTACHMENTS not in after.tables
        assert (await conn.execute(sa.select(after.tables[TRANSACTIONS]))).mappings().one() == old
