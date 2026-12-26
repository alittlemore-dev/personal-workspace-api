from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import array

from core.finance.enums import (
    FinanceCurrency,
    FinanceEventKind,
    FinanceKind,
    FinanceProductUnit,
    FinanceStatisticsCurrency,
    FinanceStatisticsPeriod,
    FinanceTaxMode,
)
from core.finance.exceptions import (
    FinanceConflictError,
    FinanceNotFoundError,
    InvalidFinanceDataError,
)
from core.finance.schemas import (
    Amount,
    CreateFinanceCategoryParams,
    CreateFinanceTransactionParams,
    DeleteFinanceCategoryParams,
    EnsureFinanceMonthParams,
    FinanceActor,
    FinanceCategoryName,
    FinanceProductSearchTerm,
    FinanceReceipt,
    FinanceReceiptItem,
    FinanceStatisticsParams,
    SearchFinanceProductsParams,
    SetFinanceTransactionDeletedParams,
    UpdateFinanceTransactionParams,
)
from core.i18n.enums import LanguageEnum
from infra.postgresql.models.finance import FinanceTransactionModel, FinanceTransactionRevisionModel
from infra.postgresql.models.finance_notifications import FinanceEventModel
from infra.postgresql.storages.finance import FinanceDatabaseStorage
from tests.test_cases import StorageTestCase


class TestFinanceReceipts(StorageTestCase):
    now = datetime(2026, 9, 15, 12, tzinfo=UTC)

    @pytest_asyncio.fixture(autouse=True)
    async def prepare(self) -> None:
        await self.factory.db.seed_finance_templates(self.db_session)
        self.storage = FinanceDatabaseStorage(session=self.db_session)
        self.service = self.factory.core.finance_use_case(self.storage)
        self.ensure = EnsureFinanceMonthParams(
            owner_username="owner",
            language=LanguageEnum.RU,
            time_zone=ZoneInfo("UTC"),
            now=self.now,
        )
        initial = await self.service.ensure_month(self.ensure)
        self.food = next(c for c in initial.categories if c.kind == FinanceKind.EXPENSE)
        self.income = next(c for c in initial.categories if c.kind == FinanceKind.INCOME)
        self.extra = await self.service.create_category(
            CreateFinanceCategoryParams(
                owner_username="owner",
                kind=FinanceKind.EXPENSE,
                name=FinanceCategoryName("Cleaning"),
                planned_amount=Amount(399),
                now=self.now,
            ),
        )
        self.cleaning = next(c for c in self.extra.categories if c.name == "Cleaning")
        await self.storage.save_rate_set(
            rate_set=self.factory.core.finance_rate_set(self.now.date()),
        )
        self.milk = self.factory.core.finance_receipt_item()
        self.soap = FinanceReceiptItem(
            name="Soap",
            barcode="001234",
            unit=FinanceProductUnit.UNSPECIFIED,
            quantity="",
            unit_price="",
            amount="5",
            discount="0",
            category_id=self.cleaning.id,
        )
        self.receipt = FinanceReceipt(items=[self.milk, self.soap], discount="0.01", taxes=[])
        self.draft = replace(
            self.factory.core.finance_transaction_draft(category_id=self.food.id, amount="9.99"),
            receipt=self.receipt,
        )
        self.create = CreateFinanceTransactionParams(
            owner_username="owner",
            actor=FinanceActor.web("owner"),
            now=self.now,
            period_start=None,
            draft=self.draft,
        )
        self.stats = FinanceStatisticsParams(
            owner_username="owner",
            now=self.now,
            period=FinanceStatisticsPeriod.THIS_MONTH,
            currency=FinanceStatisticsCurrency.USD,
        )

    async def test_saved_rate_split_limit_reports_and_history_after_deletion(self) -> None:
        tx = await self.service.create_transaction(self.create)
        assert tx.receipt == self.receipt
        month = await self.service.get_month(self.ensure)
        assert month.actual_expense == -month.closing_balance == Amount("799.20")
        assert month.get_category(self.food.id).actual_amount == Amount("399.20")
        assert month.get_category(self.cleaning.id).actual_amount == Amount(400)
        event = (
            await self.db_session.scalars(
                select(FinanceEventModel.payload).where(
                    FinanceEventModel.kind == FinanceEventKind.LIMIT,
                ),
            )
        ).one()
        assert event.root.model_dump()["category_id"] == self.cleaning.id
        report = (await self.service.statistics(self.stats)).reports[0]
        assert report.expense.actual == Amount("9.99")
        assert {c.id: c.amount for c in report.expense.categories} == {
            self.food.stable_id: Amount("4.99"),
            self.cleaning.stable_id: Amount(5),
        }
        assert report.history.expense.total_amounts[-1] == report.expense.actual
        assert {c.id: c.amounts[-1] for c in report.history.expense.categories} == {
            self.food.stable_id: Amount("4.99"),
            self.cleaning.stable_id: Amount(5),
        }

        await self.service.delete_category(
            DeleteFinanceCategoryParams(
                owner_username="owner",
                now=self.now,
                category_id=self.cleaning.id,
            ),
        )
        after = (await self.service.statistics(self.stats)).reports[0]
        assert after.expense.actual == report.expense.actual
        assert after.uncategorized_expense == Amount(5)
        deletion = SetFinanceTransactionDeletedParams(
            owner_username="owner",
            now=self.now,
            period_start=None,
            transaction_id=tx.id,
            version=tx.version,
            deleted=True,
        )
        deleted = await self.service.set_transaction_deleted(deletion)
        assert (await self.service.get_month(self.ensure)).actual_expense == 0
        assert (
            await self.service.products(
                SearchFinanceProductsParams(
                    owner_username="owner",
                    query=FinanceProductSearchTerm("milk"),
                    limit=20,
                ),
            )
            == []
        )
        restored = await self.service.set_transaction_deleted(
            replace(deletion, deleted=False, version=deleted.version),
        )
        assert restored.receipt == self.receipt
        assert (await self.service.get_month(self.ensure)).actual_expense == month.actual_expense

    async def test_post_discount_tax_allocation_in_budget_reports_and_closed_edits(self) -> None:
        tax = self.factory.core.finance_receipt_tax
        rates = [tax("10", FinanceTaxMode.PERCENT)] * 2
        receipt = replace(self.receipt, taxes=[tax("0.01"), *rates])
        draft = replace(self.draft, receipt=receipt, amount=Amount(12))
        tx = await self.service.create_transaction(replace(self.create, draft=draft))
        # The first line wins the discount tie. The second then has the larger tax remainder.
        month = await self.service.get_month(self.ensure)
        assert month.actual_expense == Amount(960)
        assert month.get_category(self.food.id).actual_amount == Amount("479.20")
        assert month.get_category(self.cleaning.id).actual_amount == Amount("480.80")
        report = (await self.service.statistics(self.stats)).reports[0]
        assert {c.id: c.amount for c in report.expense.categories} == {
            self.food.stable_id: Amount("5.99"),
            self.cleaning.stable_id: Amount("6.01"),
        }
        now = self.now.replace(month=10)
        await self.service.ensure_month(replace(self.ensure, now=now))
        split_evenly = replace(receipt, discount="0", taxes=rates)
        update_params = UpdateFinanceTransactionParams(
            owner_username="owner",
            now=now,
            period_start=month.period_start,
            transaction_id=tx.id,
            version=tx.version,
            draft=replace(draft, receipt=split_evenly),
        )
        with pytest.raises(FinanceConflictError):
            await self.service.update_transaction(update_params)
        details = replace(receipt, taxes=[*receipt.taxes, tax("1", included=True)])
        saved = await self.service.update_transaction(
            replace(update_params, draft=replace(draft, receipt=details)),
        )
        assert saved == replace(tx, receipt=details, version=2)

    async def test_loads_receipts_and_history_saved_before_taxes(self) -> None:
        tx = await self.service.create_transaction(self.create)
        edited = await self.service.update_transaction(
            UpdateFinanceTransactionParams(
                owner_username="owner",
                now=self.now,
                period_start=None,
                transaction_id=tx.id,
                version=tx.version,
                draft=replace(self.draft, description="Note"),
            ),
        )
        current = FinanceTransactionModel
        history = FinanceTransactionRevisionModel
        for model, column, path in (
            (current, current.receipt, ["taxes"]),
            (history, history.previous_state, ["receipt", "taxes"]),
        ):
            await self.db_session.execute(
                update(model)
                .values({column: column.op("#-")(array(path))})
                .execution_options(synchronize_session=False),
            )
        loaded = await self.storage.get_transaction(
            owner_username="owner",
            now=self.now,
            transaction_id=tx.id,
        )
        assert loaded == edited
        revisions = await self.storage.revisions_for_period(
            owner_username="owner",
            period_start=self.extra.period_start,
            transaction_id=tx.id,
        )
        assert revisions[0].previous_state["receipt"] == self.receipt
        await self.db_session.execute(
            update(history)
            .where(history.transaction_id == tx.id)
            .values(previous_state=history.previous_state.op("#-")(array(["receipt"])))
            .execution_options(synchronize_session=False),
        )
        legacy = await self.storage.revisions_for_period(
            owner_username="owner",
            period_start=self.extra.period_start,
            transaction_id=tx.id,
        )
        assert legacy[0].previous_state == {**revisions[0].previous_state, "receipt": None}

    async def test_product_history_exact_barcode_first_and_latest_price_owned_only(self) -> None:
        await self.service.create_transaction(self.create)
        newer = replace(self.milk, name="Milk new", quantity="1", unit_price="6")
        second = replace(
            self.draft,
            occurred_at=self.now.replace(hour=13),
            receipt=replace(self.receipt, items=[newer, self.soap]),
        )
        await self.service.create_transaction(replace(self.create, draft=second))
        search = SearchFinanceProductsParams(
            owner_username="owner",
            query=FinanceProductSearchTerm("00123"),
            limit=20,
        )
        products = await self.service.products(search)
        assert [item.name for item in products] == ["Milk new", "Soap"]
        assert await self.service.products(replace(search, limit=1)) == products[:1]
        assert products[0].unit_price == "6"
        assert products[0].currency == FinanceCurrency.USD
        assert await self.service.products(
            replace(search, query=FinanceProductSearchTerm("iLk")),
        ) == [products[0]]
        assert (
            await self.service.products(replace(search, query=FinanceProductSearchTerm("%"))) == []
        )
        assert await self.service.products(replace(search, owner_username="other")) == []

    async def test_closed_details_preserve_pricing_totals_timestamp_and_notification_count(
        self,
    ) -> None:
        tx = await self.service.create_transaction(self.create)
        now = self.now.replace(month=10)
        await self.service.ensure_month(replace(self.ensure, now=now))
        changed = replace(self.receipt, items=[replace(self.milk, name="Milk new"), self.soap])
        update = UpdateFinanceTransactionParams(
            owner_username="owner",
            now=now,
            period_start=self.extra.period_start,
            transaction_id=tx.id,
            version=tx.version,
            draft=replace(self.draft, receipt=changed),
        )
        count = select(func.count()).select_from(FinanceEventModel)
        before = await self.db_session.scalar(count)
        with pytest.raises(FinanceConflictError):
            await self.service.update_transaction(
                replace(update, draft=replace(update.draft, receipt=None)),
            )
        with pytest.raises(FinanceConflictError):
            await self.service.update_transaction(
                replace(update, draft=replace(update.draft, description="changed")),
            )
        saved = await self.service.update_transaction(update)
        assert saved == replace(tx, receipt=changed, version=2)
        assert await self.db_session.scalar(count) == before
        revisions = await self.storage.revisions_for_period(
            owner_username="owner",
            period_start=self.extra.period_start,
            transaction_id=tx.id,
        )
        assert revisions[0].previous_state["receipt"] == self.receipt
        with pytest.raises(FinanceConflictError):
            await self.service.update_transaction(update)

    async def test_deleted_parent_allows_closed_itemization_and_legacy_update_keeps_details(
        self,
    ) -> None:
        draft = replace(self.draft, receipt=None, amount=Amount(5))
        tx = await self.service.create_transaction(replace(self.create, draft=draft))
        update = UpdateFinanceTransactionParams(
            owner_username="owner",
            now=self.now,
            period_start=None,
            transaction_id=tx.id,
            version=tx.version,
            draft=replace(draft, receipt=FinanceReceipt(items=[self.milk], discount="0", taxes=[])),
        )
        saved = await self.service.update_transaction(update)
        legacy = replace(
            update,
            version=saved.version,
            draft=replace(draft, keep_receipt=True, description="note"),
        )
        kept = await self.service.update_transaction(legacy)
        assert kept.receipt == saved.receipt
        await self.service.delete_category(
            DeleteFinanceCategoryParams(
                owner_username="owner",
                now=self.now,
                category_id=self.food.id,
            ),
        )
        later = self.now.replace(month=12)
        await self.service.ensure_month(replace(self.ensure, now=later))
        details = FinanceReceipt(
            items=[replace(self.milk, name="Whole milk")],
            discount="0",
            taxes=[],
        )
        changed = await self.service.update_transaction(
            replace(
                legacy,
                version=kept.version,
                period_start=self.extra.period_start,
                now=later,
                draft=replace(legacy.draft, receipt=details, keep_receipt=False, category_id=""),
            ),
        )
        assert changed.category_id is None
        assert changed.receipt == details
        with pytest.raises(FinanceConflictError):
            await self.service.update_transaction(
                replace(
                    legacy,
                    version=changed.version,
                    period_start=self.extra.period_start,
                    now=later,
                    draft=replace(legacy.draft, category_id="", keep_receipt=False),
                ),
            )

    async def test_receipts_reject_income_and_cross_owner_categories(self) -> None:
        other = await self.service.ensure_month(replace(self.ensure, owner_username="other"))
        with pytest.raises(InvalidFinanceDataError):
            await self.service.create_transaction(
                replace(self.create, draft=replace(self.draft, category_id=self.income.id)),
            )
        for category, error in [
            (self.income.id, InvalidFinanceDataError),
            (other.categories[0].id, FinanceNotFoundError),
        ]:
            receipt = replace(
                self.receipt,
                items=[self.milk, replace(self.soap, category_id=category)],
            )
            with pytest.raises(error):
                await self.service.create_transaction(
                    replace(self.create, draft=replace(self.draft, receipt=receipt)),
                )

    async def test_reordering_closed_receipt_preserves_converted_category_totals(self) -> None:
        now = self.now.replace(day=16)
        ensure = replace(self.ensure, owner_username="usd", language=LanguageEnum.EN, now=now)
        initial = await self.service.ensure_month(ensure)
        food = next(c for c in initial.categories if c.kind == FinanceKind.EXPENSE)
        rates = self.factory.core.finance_rate_set(now.date())
        await self.storage.save_rate_set(
            rate_set=replace(rates, rates={**rates.rates, FinanceCurrency.USD: Decimal(96)}),
        )
        equal = []
        for name in ("A", "B"):
            month = await self.service.create_category(
                CreateFinanceCategoryParams(
                    owner_username="usd",
                    kind=FinanceKind.EXPENSE,
                    name=FinanceCategoryName(name),
                    planned_amount=Amount("0.47"),
                    now=now,
                ),
            )
            category = next(c for c in month.categories if c.name == name)
            equal.append(replace(self.soap, amount="45.60", category_id=category.id))
        last = replace(self.soap, amount="35.03", category_id="")
        receipt = FinanceReceipt(items=[*equal, last], discount="0", taxes=[])
        draft = replace(
            self.draft,
            category_id=food.id,
            amount=Amount("126.23"),
            currency=FinanceCurrency.RUB,
            occurred_at=now,
            receipt=receipt,
        )
        tx = await self.service.create_transaction(
            replace(
                self.create,
                owner_username="usd",
                actor=FinanceActor.web("usd"),
                now=now,
                draft=draft,
            ),
        )
        before = await self.service.get_month(ensure)
        later = now.replace(month=10)
        await self.service.ensure_month(replace(ensure, now=later))
        await self.service.update_transaction(
            UpdateFinanceTransactionParams(
                owner_username="usd",
                now=later,
                period_start=before.period_start,
                transaction_id=tx.id,
                version=tx.version,
                draft=replace(draft, receipt=replace(receipt, items=[*reversed(equal), last])),
            ),
        )
        after = await self.storage.get_month_for_period(
            owner_username="usd",
            period_start=before.period_start,
        )
        assert (
            [before.get_category(i.category_id).actual_amount for i in equal]
            == [after.get_category(i.category_id).actual_amount for i in equal]
            == [Amount("0.48"), Amount("0.48")]
        )
        report = (
            await self.service.statistics(
                replace(
                    self.stats,
                    owner_username="usd",
                    now=later,
                    period_start=before.period_start,
                ),
            )
        ).reports[0]
        assert (
            report.expense.actual == before.actual_expense == after.actual_expense == Amount("1.31")
        )
        assert {c.id: c.amount for c in report.expense.categories} == {
            food.stable_id: Amount("0.36"),
            **{before.get_category(i.category_id).stable_id: Amount("0.48") for i in equal},
        }
        assert (
            await self.db_session.scalar(
                select(func.count())
                .select_from(FinanceEventModel)
                .where(
                    FinanceEventModel.owner_username == "usd",
                    FinanceEventModel.kind == FinanceEventKind.LIMIT,
                ),
            )
            == 2
        )

    async def test_statistics_keeps_saved_categories_across_month_boundary_zone_change(
        self,
    ) -> None:
        zone = ZoneInfo("Asia/Yerevan")
        when = datetime(2026, 10, 1, 0, 30, tzinfo=zone)
        october = await self.service.ensure_month(replace(self.ensure, now=when, time_zone=zone))
        categories = {c.stable_id: c.id for c in october.categories}
        await self.storage.save_rate_set(rate_set=self.factory.core.finance_rate_set(when.date()))
        draft = replace(
            self.draft,
            occurred_at=when,
            category_id=categories[self.food.stable_id],
            amount=Amount(5),
            receipt=None,
        )
        await self.service.create_transaction(replace(self.create, now=when, draft=draft))
        receipt = FinanceReceipt(
            items=[replace(self.soap, category_id=categories[self.cleaning.stable_id])],
            discount="0",
            taxes=[],
        )
        await self.service.create_transaction(
            replace(self.create, now=when, draft=replace(draft, receipt=receipt)),
        )
        later = when.replace(hour=10)
        await self.service.ensure_month(replace(self.ensure, now=later))
        report = (
            await self.service.statistics(
                replace(self.stats, now=later, period_start=self.extra.period_start),
            )
        ).reports[0]
        assert report.expense.actual == Amount(10)
        assert {c.id: c.amount for c in report.expense.categories} == {
            self.food.stable_id: Amount(5),
            self.cleaning.stable_id: Amount(5),
        }
        assert report.uncategorized_expense == 0
