from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import case, column, delete, func, literal, or_, select, true, type_coerce, update
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.finance.assets.enums import AssetMovementKind
from core.finance.enums import (
    FinanceCurrency,
    FinanceKind,
    FinanceProductUnit,
    FinanceRevisionAction,
)
from core.finance.exceptions import (
    FinanceConflictError,
    FinanceNotFoundError,
    InvalidFinanceDataError,
)
from core.finance.schemas import (
    Amount,
    FinanceActuals,
    FinanceCategoryArchival,
    FinanceCategoryCreation,
    FinanceCategoryDeletion,
    FinanceCategoryLabel,
    FinanceCategoryName,
    FinanceCategorySnapshot,
    FinanceCategoryUpdate,
    FinanceCurrencyChange,
    FinanceMonth,
    FinanceMonthRollover,
    FinanceMonthSnapshot,
    FinanceOpeningBalanceUpdate,
    FinanceOpeningProjection,
    FinanceProduct,
    FinanceRateSet,
    FinanceStatisticsData,
    FinanceTemplateCategory,
    FinanceTracker,
    FinanceTransaction,
    FinanceTransactionCreation,
    FinanceTransactionDeletionChange,
    FinanceTransactionRevision,
    FinanceTransactionTotals,
    FinanceTransactionUpdate,
    FinanceTransfers,
)
from core.finance.storages import FinanceStorage
from core.i18n.enums import LanguageEnum
from infra.postgresql.models.finance import (
    CURRENCY,
    MONEY,
    RATE,
    FinanceCategoryModel,
    FinanceMonthCategoryModel,
    FinanceMonthCurrencyChangeModel,
    FinanceMonthModel,
    FinanceRateModel,
    FinanceRateSetModel,
    FinanceTemplateCategoryModel,
    FinanceTrackerModel,
    FinanceTransactionModel,
    FinanceTransactionRevisionModel,
)
from infra.postgresql.models.finance_assets import AssetMovementModel
from infra.postgresql.models.finance_attachments import FinanceAttachmentModel
from infra.postgresql.schemas.finance import (
    FinanceMonthCurrencySnapshotSchema,
    FinanceReceiptSchema,
    FinanceTransactionSnapshotSchema,
)


@dataclass(kw_only=True)
class FinanceDatabaseStorage(FinanceStorage):
    session: AsyncSession

    async def _tracker(self, owner_username: str) -> FinanceTrackerModel:
        tracker = await self.session.scalar(
            select(FinanceTrackerModel)
            .where(FinanceTrackerModel.owner_username == owner_username)
            .execution_options(populate_existing=True),
        )
        if tracker is None:
            raise FinanceNotFoundError
        return tracker

    async def _month(
        self,
        owner_username: str,
        now: datetime,
    ) -> tuple[FinanceTrackerModel, FinanceMonthModel]:
        tracker = await self._tracker(owner_username)
        local = now.astimezone(tracker.time_zone)
        period = date(local.year, local.month, 1)
        month = await self.session.scalar(
            select(FinanceMonthModel)
            .where(
                FinanceMonthModel.tracker_id == tracker.id,
                FinanceMonthModel.period_start == period,
            )
            .execution_options(populate_existing=True),
        )
        if month is None:
            raise FinanceNotFoundError
        return tracker, month

    async def _actuals(
        self,
        month: FinanceMonthModel | FinanceMonth,
        exclude_transaction_id: str | None,
    ) -> FinanceTransactionTotals:
        query = (
            select(FinanceTransactionModel, FinanceRateModel.rub_per_unit)
            .join(
                FinanceRateModel,
                (FinanceRateModel.rate_set_id == FinanceTransactionModel.rate_set_id)
                & (FinanceRateModel.currency == month.currency),
            )
            .where(
                FinanceTransactionModel.month_id == month.id,
                FinanceTransactionModel.deleted_at.is_(None),
            )
            .execution_options(populate_existing=True)
        )
        if exclude_transaction_id is not None:
            query = query.where(FinanceTransactionModel.id != exclude_transaction_id)
        rows = await self.session.execute(query)
        return FinanceTransactionTotals.from_postings(
            transaction.to_posting(month.period_start, month.currency, rate)
            for transaction, rate in rows
        )

    async def _asset_transfers(
        self,
        month_id: str,
        projection: FinanceOpeningProjection | None,
    ) -> dict[FinanceCurrency, FinanceTransfers]:
        model = AssetMovementModel
        rates = FinanceRateModel
        postings = (
            select(
                model.kind,
                rates.currency,
                (model.budget_amount_rub / rates.rub_per_unit).label("amount"),
            )
            .join(rates, rates.rate_set_id == model.rate_set_id)
            .where(
                model.month_id == month_id,
                model.deleted.is_(False),
                model.kind.in_(
                    (
                        AssetMovementKind.CONTRIBUTION,
                        AssetMovementKind.WITHDRAWAL,
                        AssetMovementKind.BUY_FROM_BUDGET,
                        AssetMovementKind.OPENING_BUDGET,
                    ),
                ),
            )
        )
        if projection is not None:
            if projection.movement_id is not None:
                postings = postings.where(model.id != projection.movement_id)
            proposed = select(
                literal(AssetMovementKind.OPENING_BUDGET, type_=model.kind.type),
                literal(projection.currency, type_=CURRENCY),
                (
                    literal(projection.amount_rub).cast(MONEY)
                    / literal(projection.month_rate).cast(RATE)
                ),
            )
            entries = postings.union_all(proposed).subquery()
        else:
            entries = postings.subquery()
        rows = await self.session.execute(
            select(entries.c.kind, entries.c.currency, func.sum(entries.c.amount)).group_by(
                entries.c.kind,
                entries.c.currency,
            ),
        )
        grouped: dict[FinanceCurrency, dict[AssetMovementKind, Decimal]] = {}
        for kind, currency, amount in rows:
            if amount is not None:
                grouped.setdefault(currency, {})[kind] = amount
        return {
            currency: FinanceTransfers(
                contributions=Amount(
                    values.get(AssetMovementKind.CONTRIBUTION, Decimal(0))
                    + values.get(AssetMovementKind.BUY_FROM_BUDGET, Decimal(0)),
                ).rounded(currency),
                withdrawals=Amount(values.get(AssetMovementKind.WITHDRAWAL, Decimal(0))).rounded(
                    currency,
                ),
                opening_allocation=Amount(
                    values.get(AssetMovementKind.OPENING_BUDGET, Decimal(0)),
                ).rounded(currency),
            )
            for currency, values in grouped.items()
        }

    async def project_opening_balance(
        self,
        *,
        month: FinanceMonth,
        projection: FinanceOpeningProjection,
    ) -> Amount:
        actuals = await self._month_actuals(month, projection)
        return actuals.closing_balance(month.opening_balance, month.currency)

    async def _month_actuals(
        self,
        month: FinanceMonthModel | FinanceMonth,
        projection: FinanceOpeningProjection | None,
    ) -> FinanceActuals:
        totals = await self._actuals(
            month,
            projection.transaction_id if projection else None,
        )
        pending = await self._pending_carry(month)
        return FinanceActuals(
            income=totals.income,
            expense=totals.expense,
            by_category=totals.by_category,
            transfers=await self._asset_transfers(month.id, projection),
            carry_correction=pending[1] if pending else None,
        )

    async def _pending_carry(
        self,
        month: FinanceMonthModel | FinanceMonth,
    ) -> tuple[Amount, Amount] | None:
        model = (
            month
            if isinstance(month, FinanceMonthModel)
            else await self.session.get(FinanceMonthModel, month.id)
        )
        if model is None or model.previous_month_id is None:
            return None
        previous = await self.session.get(FinanceMonthModel, model.previous_month_id)
        if previous is None:
            return None
        totals = await self._actuals(previous, None)
        transfers = await self._asset_transfers(previous.id, None)
        effect = transfers.get(previous.currency, FinanceTransfers.empty()).effect
        target = Amount(previous.opening_balance + totals.income - totals.expense + effect).rounded(
            previous.currency,
        )
        accepted = (
            model.accepted_transferred_balance
            if model.accepted_transferred_balance is not None
            else model.transferred_balance
        )
        if accepted is None or target == accepted:
            return None
        previous_close = target
        basis = Amount(accepted)
        changes = await self.session.scalars(
            select(FinanceMonthCurrencyChangeModel)
            .where(FinanceMonthCurrencyChangeModel.month_id == month.id)
            .order_by(
                FinanceMonthCurrencyChangeModel.changed_at,
                FinanceMonthCurrencyChangeModel.id,
            ),
        )
        for change in changes:
            rates = await self.get_rate_set(rate_set_id=change.rate_set_id)
            factor = rates.conversion_factor(change.previous_currency, change.new_currency)
            target = target.converted(change.new_currency, factor)
            basis = basis.converted(change.new_currency, factor)
        return (previous_close, Amount(target - basis)) if target != basis else None

    async def _locked_month(
        self,
        owner_username: str,
        now: datetime,
    ) -> tuple[FinanceTrackerModel, FinanceMonthModel]:
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtext(owner_username))),
        )
        return await self._month(owner_username, now)

    async def _view(
        self,
        tracker: FinanceTrackerModel | FinanceTracker,
        month: FinanceMonthModel | FinanceMonth,
    ) -> FinanceMonth:
        categories = list(
            await self.session.scalars(
                select(FinanceMonthCategoryModel)
                .where(FinanceMonthCategoryModel.month_id == month.id)
                .order_by(
                    FinanceMonthCategoryModel.kind,
                    FinanceMonthCategoryModel.position,
                    FinanceMonthCategoryModel.id,
                )
                .execution_options(populate_existing=True),
            ),
        )

        return FinanceMonth.compose(
            FinanceMonthSnapshot(
                id=month.id,
                tracker_id=month.tracker_id,
                period_start=month.period_start,
                time_zone=tracker.time_zone,
                currency=month.currency,
                opening_balance=Amount(month.opening_balance),
                categories=[
                    FinanceCategorySnapshot(
                        id=category.id,
                        stable_id=category.category_id,
                        kind=category.kind,
                        name=FinanceCategoryName(category.name),
                        planned_amount=Amount(category.planned_amount)
                        if category.planned_amount is not None
                        else None,
                        position=category.position,
                        archived=not category.accepting_transactions,
                    )
                    for category in categories
                ],
            ),
            await self._month_actuals(month, None),
        )

    async def lock_tracker(self, *, owner_username: str) -> FinanceTracker | None:
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtext(owner_username))),
        )
        model = await self.session.scalar(
            select(FinanceTrackerModel)
            .where(FinanceTrackerModel.owner_username == owner_username)
            .execution_options(populate_existing=True),
        )
        return FinanceTracker(id=model.id, time_zone=model.time_zone) if model is not None else None

    async def create_tracker(
        self,
        *,
        owner_username: str,
        time_zone: ZoneInfo,
        now: datetime,
    ) -> FinanceTracker:
        model = FinanceTrackerModel(
            owner_username=owner_username,
            time_zone=time_zone,
            created_at=now,
        )
        self.session.add(model)
        await self.session.flush()
        return FinanceTracker(id=model.id, time_zone=model.time_zone)

    async def update_tracker_time_zone(self, *, tracker: FinanceTracker) -> FinanceTracker:
        await self.session.execute(
            update(FinanceTrackerModel)
            .where(FinanceTrackerModel.id == tracker.id)
            .values(time_zone=tracker.time_zone),
        )
        await self.session.flush()
        return tracker

    async def latest_month(self, *, tracker: FinanceTracker) -> FinanceMonth | None:
        model = await self.session.scalar(
            select(FinanceMonthModel)
            .where(FinanceMonthModel.tracker_id == tracker.id)
            .order_by(FinanceMonthModel.period_start.desc())
            .limit(1)
            .execution_options(populate_existing=True),
        )
        return await self._view(tracker, model) if model is not None else None

    async def archived_category_ids(self, *, tracker: FinanceTracker) -> set[str]:
        return set(
            await self.session.scalars(
                select(FinanceCategoryModel.id).where(
                    FinanceCategoryModel.tracker_id == tracker.id,
                    FinanceCategoryModel.archived_at.is_not(None),
                ),
            ),
        )

    async def templates(self, *, language: LanguageEnum) -> list[FinanceTemplateCategory]:
        rows = await self.session.scalars(
            select(FinanceTemplateCategoryModel).order_by(
                FinanceTemplateCategoryModel.kind,
                FinanceTemplateCategoryModel.position,
            ),
        )
        return [
            FinanceTemplateCategory(
                kind=row.kind,
                name=FinanceCategoryName(
                    row.name_ru if language == LanguageEnum.RU else row.name_en,
                ),
                position=row.position,
            )
            for row in rows
        ]

    async def create_initial_month(
        self,
        *,
        tracker: FinanceTracker,
        period_start: date,
        currency: FinanceCurrency,
        templates: list[FinanceTemplateCategory],
        now: datetime,
    ) -> FinanceMonth:
        month = FinanceMonthModel(
            tracker_id=tracker.id,
            period_start=period_start,
            currency=currency,
            opening_balance=Amount(0),
            previous_month_id=None,
            transferred_balance=None,
            version=1,
            created_at=now,
        )
        self.session.add(month)
        await self.session.flush()
        for template in templates:
            stable = FinanceCategoryModel(
                tracker_id=tracker.id,
                kind=template.kind,
                archived_at=None,
                created_at=now,
            )
            self.session.add(stable)
            await self.session.flush()
            self.session.add(
                FinanceMonthCategoryModel(
                    month_id=month.id,
                    category_id=stable.id,
                    kind=template.kind,
                    name=template.name,
                    normalized_name=template.name.normalized,
                    planned_amount=None,
                    position=template.position,
                    accepting_transactions=True,
                    source_month_category_id=None,
                ),
            )
        await self.session.flush()
        return await self._view(tracker, month)

    async def create_preceding_month(
        self,
        *,
        tracker: FinanceTracker,
        following: FinanceMonth,
        period_start: date,
        currency: FinanceCurrency,
        now: datetime,
    ) -> FinanceMonth:
        month = FinanceMonthModel(
            tracker_id=tracker.id,
            period_start=period_start,
            currency=currency,
            opening_balance=Amount(0),
            previous_month_id=None,
            transferred_balance=None,
            version=1,
            created_at=now,
        )
        self.session.add(month)
        await self.session.flush()
        self.session.add_all(
            FinanceMonthCategoryModel(
                month_id=month.id,
                category_id=category.stable_id,
                kind=category.kind,
                name=category.name,
                normalized_name=category.name.normalized,
                planned_amount=None,
                position=category.position,
                accepting_transactions=not category.archived,
                source_month_category_id=None,
            )
            for category in following.categories
        )
        await self.session.flush()
        return await self._view(tracker, month)

    async def create_rollover_month(
        self,
        *,
        tracker: FinanceTracker,
        rollover: FinanceMonthRollover,
        now: datetime,
    ) -> FinanceMonth:
        month = FinanceMonthModel(
            tracker_id=tracker.id,
            period_start=rollover.period_start,
            currency=rollover.currency,
            opening_balance=rollover.opening_balance,
            previous_month_id=rollover.previous_month_id,
            transferred_balance=rollover.opening_balance,
            version=1,
            created_at=now,
        )
        self.session.add(month)
        await self.session.flush()
        self.session.add_all(
            FinanceMonthCategoryModel(
                month_id=month.id,
                category_id=category.stable_id,
                kind=category.kind,
                name=category.name,
                normalized_name=category.name.normalized,
                planned_amount=category.planned_amount,
                position=category.position,
                accepting_transactions=True,
                source_month_category_id=category.id,
            )
            for category in rollover.categories
        )
        await self.session.flush()
        return await self._view(tracker, month)

    async def get_month(self, *, owner_username: str, now: datetime) -> FinanceMonth:
        tracker, month = await self._month(owner_username, now)
        return await self._view(tracker, month)

    async def lock_month(self, *, owner_username: str, now: datetime) -> FinanceMonth:
        tracker, month = await self._locked_month(owner_username, now)
        return await self._view(tracker, month)

    async def update_opening_balance(
        self,
        *,
        write: FinanceOpeningBalanceUpdate,
    ) -> FinanceMonth:
        values = {"opening_balance": write.params.amount}
        correction = write.month.carry_correction
        if (
            correction is not None
            and write.params.amount == write.month.opening_balance + correction
        ):
            pending = await self._pending_carry(write.month)
            if pending:
                values["accepted_transferred_balance"] = pending[0]
        month = await self.session.scalar(
            update(FinanceMonthModel)
            .where(FinanceMonthModel.id == write.month.id)
            .values(
                **values,
                version=FinanceMonthModel.version + 1,
            )
            .returning(FinanceMonthModel)
            .execution_options(populate_existing=True),
        )
        if month is None:
            raise FinanceNotFoundError
        return await self._view(
            FinanceTracker(id=write.month.tracker_id, time_zone=write.month.time_zone),
            month,
        )

    async def apply_currency_change(self, *, change: FinanceCurrencyChange) -> FinanceMonth:
        month = await self.session.scalar(
            update(FinanceMonthModel)
            .where(FinanceMonthModel.id == change.month_id)
            .values(
                currency=change.new_currency,
                opening_balance=change.after.opening_balance,
                version=FinanceMonthModel.version + 1,
            )
            .returning(FinanceMonthModel)
            .execution_options(populate_existing=True),
        )
        if month is None:
            raise FinanceNotFoundError
        for category_id, amount in change.after.plans.items():
            await self.session.execute(
                update(FinanceMonthCategoryModel)
                .where(
                    FinanceMonthCategoryModel.id == category_id,
                    FinanceMonthCategoryModel.month_id == change.month_id,
                )
                .values(planned_amount=amount),
            )
        self.session.add(
            FinanceMonthCurrencyChangeModel(
                month_id=change.month_id,
                previous_currency=change.previous_currency,
                new_currency=change.new_currency,
                rate_set_id=change.rate_set_id,
                before_state=FinanceMonthCurrencySnapshotSchema(
                    opening_balance=str(change.before.opening_balance),
                    plans={
                        category_id: str(amount)
                        for category_id, amount in change.before.plans.items()
                    },
                ),
                after_state=FinanceMonthCurrencySnapshotSchema(
                    opening_balance=str(change.after.opening_balance),
                    plans={
                        category_id: str(amount)
                        for category_id, amount in change.after.plans.items()
                    },
                ),
                actor_username=change.actor_username,
                changed_at=change.now,
            ),
        )
        await self.session.flush()
        return await self._view(
            FinanceTracker(id=month.tracker_id, time_zone=change.time_zone),
            month,
        )

    async def create_category(
        self,
        *,
        write: FinanceCategoryCreation,
    ) -> FinanceMonth:
        stable = FinanceCategoryModel(
            tracker_id=write.month.tracker_id,
            kind=write.params.kind,
            archived_at=None,
            created_at=write.params.now,
        )
        self.session.add(stable)
        await self.session.flush()
        self.session.add(
            FinanceMonthCategoryModel(
                month_id=write.month.id,
                category_id=stable.id,
                kind=write.params.kind,
                name=write.params.name,
                normalized_name=write.params.name.normalized,
                planned_amount=write.params.planned_amount,
                position=write.position,
                accepting_transactions=True,
                source_month_category_id=None,
            ),
        )
        await self.session.flush()
        return await self._view(
            FinanceTracker(id=write.month.tracker_id, time_zone=write.month.time_zone),
            write.month,
        )

    async def update_category(
        self,
        *,
        write: FinanceCategoryUpdate,
    ) -> FinanceMonth:
        category_id = await self.session.scalar(
            update(FinanceMonthCategoryModel)
            .where(
                FinanceMonthCategoryModel.id == write.category.id,
                FinanceMonthCategoryModel.month_id == write.month.id,
            )
            .values(
                name=write.params.name,
                normalized_name=write.params.name.normalized,
                planned_amount=write.params.planned_amount,
                position=write.params.position,
            )
            .returning(FinanceMonthCategoryModel.id),
        )
        if category_id is None:
            raise FinanceNotFoundError
        return await self._view(
            FinanceTracker(id=write.month.tracker_id, time_zone=write.month.time_zone),
            write.month,
        )

    async def set_category_archived(
        self,
        *,
        write: FinanceCategoryArchival,
    ) -> FinanceMonth:
        category_id = await self.session.scalar(
            update(FinanceMonthCategoryModel)
            .where(
                FinanceMonthCategoryModel.id == write.category.id,
                FinanceMonthCategoryModel.month_id == write.month.id,
            )
            .values(accepting_transactions=not write.params.archived)
            .returning(FinanceMonthCategoryModel.id),
        )
        if category_id is None:
            raise FinanceNotFoundError
        await self.session.execute(
            update(FinanceCategoryModel)
            .where(
                FinanceCategoryModel.id == write.category.stable_id,
                FinanceCategoryModel.tracker_id == write.month.tracker_id,
            )
            .values(archived_at=write.params.now if write.params.archived else None),
        )
        return await self._view(
            FinanceTracker(id=write.month.tracker_id, time_zone=write.month.time_zone),
            write.month,
        )

    async def delete_category(
        self,
        *,
        write: FinanceCategoryDeletion,
    ) -> FinanceMonth:
        snapshots = (
            select(FinanceMonthCategoryModel.id)
            .join(FinanceMonthModel)
            .where(
                FinanceMonthCategoryModel.category_id == write.category.stable_id,
                FinanceMonthModel.tracker_id == write.month.tracker_id,
            )
        )
        await self.session.execute(
            update(FinanceTransactionModel)
            .where(FinanceTransactionModel.month_category_id.in_(snapshots))
            .values(month_category_id=None, former_category_id=write.category.stable_id)
            .execution_options(synchronize_session="fetch"),
        )
        await self.session.execute(
            update(FinanceMonthCategoryModel)
            .where(FinanceMonthCategoryModel.source_month_category_id.in_(snapshots))
            .values(source_month_category_id=None)
            .execution_options(synchronize_session="fetch"),
        )
        await self.session.execute(
            delete(FinanceMonthCategoryModel)
            .where(FinanceMonthCategoryModel.id.in_(snapshots))
            .execution_options(synchronize_session="fetch"),
        )
        stable_id = await self.session.scalar(
            delete(FinanceCategoryModel)
            .where(
                FinanceCategoryModel.id == write.category.stable_id,
                FinanceCategoryModel.tracker_id == write.month.tracker_id,
            )
            .returning(FinanceCategoryModel.id),
        )
        if stable_id is None:
            raise FinanceNotFoundError
        return await self._view(
            FinanceTracker(id=write.month.tracker_id, time_zone=write.month.time_zone),
            write.month,
        )

    async def rate_for_date(self, *, on_date: date) -> tuple[str, FinanceRateSet] | None:
        model = await self.session.scalar(
            select(FinanceRateSetModel)
            .where(FinanceRateSetModel.effective_on == on_date)
            .order_by(
                FinanceRateSetModel.effective_on.desc(),
                FinanceRateSetModel.fetched_at.desc(),
            )
            .limit(1),
        )
        if model is None:
            return None
        return await self._rate_set_view(model)

    async def latest_rate_before_date(self, *, on_date: date) -> tuple[str, FinanceRateSet] | None:
        model = await self.session.scalar(
            select(FinanceRateSetModel)
            .where(FinanceRateSetModel.effective_on <= on_date)
            .order_by(
                FinanceRateSetModel.effective_on.desc(),
                FinanceRateSetModel.fetched_at.desc(),
            )
            .limit(1),
        )
        if model is None:
            return None
        return await self._rate_set_view(model)

    async def get_rate_set(self, *, rate_set_id: str) -> FinanceRateSet:
        model = await self.session.get(FinanceRateSetModel, rate_set_id)
        if model is None:
            raise FinanceNotFoundError
        result = await self._rate_set_view(model)
        if result is None:
            raise InvalidFinanceDataError
        return result[1]

    async def _rate_set_view(self, model: FinanceRateSetModel) -> tuple[str, FinanceRateSet] | None:
        rows = list(
            await self.session.scalars(
                select(FinanceRateModel).where(FinanceRateModel.rate_set_id == model.id),
            ),
        )
        rates = {rate.currency: rate.rub_per_unit for rate in rows}
        if set(rates) != set(FinanceCurrency):
            return None
        return model.id, FinanceRateSet(
            effective_on=model.effective_on,
            fetched_at=model.fetched_at,
            rates=rates,
            nominals={rate.currency: rate.nominal for rate in rows},
            payload_hash=model.payload_hash,
        )

    async def save_rate_set(self, *, rate_set: FinanceRateSet) -> str:
        statement = (
            insert(FinanceRateSetModel)
            .values(
                provider="cbr",
                effective_on=rate_set.effective_on,
                fetched_at=rate_set.fetched_at,
                payload_hash=rate_set.payload_hash,
            )
            .on_conflict_do_nothing(
                index_elements=[
                    FinanceRateSetModel.provider,
                    FinanceRateSetModel.effective_on,
                    FinanceRateSetModel.payload_hash,
                ],
            )
        )
        await self.session.execute(statement)
        model = await self.session.scalar(
            select(FinanceRateSetModel).where(
                FinanceRateSetModel.provider == "cbr",
                FinanceRateSetModel.effective_on == rate_set.effective_on,
                FinanceRateSetModel.payload_hash == rate_set.payload_hash,
            ),
        )
        if model is None:
            raise FinanceConflictError
        for currency, value in rate_set.rates.items():
            await self.session.execute(
                insert(FinanceRateModel)
                .values(
                    rate_set_id=model.id,
                    currency=currency,
                    nominal=rate_set.nominals[currency],
                    rub_per_unit=value,
                )
                .on_conflict_do_nothing(
                    index_elements=[FinanceRateModel.rate_set_id, FinanceRateModel.currency],
                ),
            )
        await self.session.flush()
        return model.id

    async def _transactions(
        self,
        month: FinanceMonthModel | FinanceMonth,
        *,
        include_deleted: bool,
        transaction_id: str | None,
    ) -> list[FinanceTransaction]:
        attachments = FinanceAttachmentModel
        count = (
            select(func.count(attachments.file_id))
            .where(
                or_(
                    attachments.transaction_id == FinanceTransactionModel.id,
                    attachments.movement_id == AssetMovementModel.id,
                ),
            )
            .correlate(FinanceTransactionModel, AssetMovementModel)
            .scalar_subquery()
        )
        query = (
            select(
                FinanceTransactionModel,
                FinanceMonthCategoryModel,
                FinanceRateSetModel,
                FinanceRateModel,
                count,
            )
            .outerjoin(
                AssetMovementModel,
                AssetMovementModel.transaction_id == FinanceTransactionModel.id,
            )
            .outerjoin(
                FinanceMonthCategoryModel,
                FinanceMonthCategoryModel.id == FinanceTransactionModel.month_category_id,
            )
            .join(
                FinanceRateSetModel,
                FinanceRateSetModel.id == FinanceTransactionModel.rate_set_id,
            )
            .join(
                FinanceRateModel,
                (FinanceRateModel.rate_set_id == FinanceRateSetModel.id)
                & (FinanceRateModel.currency == month.currency),
            )
            .where(FinanceTransactionModel.month_id == month.id)
            .order_by(FinanceTransactionModel.occurred_at.desc(), FinanceTransactionModel.id.desc())
            .execution_options(populate_existing=True)
        )
        if transaction_id is not None:
            query = query.where(FinanceTransactionModel.id == transaction_id)
        if not include_deleted:
            query = query.where(FinanceTransactionModel.deleted_at.is_(None))
        rows = await self.session.execute(query)
        return [
            transaction.to_domain_schema(category, rate_set, rate, attachment_count)
            for transaction, category, rate_set, rate, attachment_count in rows
        ]

    async def list_transactions(
        self,
        *,
        owner_username: str,
        include_deleted: bool,
        now: datetime,
    ) -> list[FinanceTransaction]:
        _, month = await self._month(owner_username, now)
        return await self._transactions(
            month,
            include_deleted=include_deleted,
            transaction_id=None,
        )

    async def get_transaction(
        self,
        *,
        owner_username: str,
        transaction_id: str,
        now: datetime,
    ) -> FinanceTransaction:
        _, month = await self._month(owner_username, now)
        return await self._transaction_view_by_id(month, transaction_id)

    async def _transaction_view_by_id(
        self,
        month: FinanceMonthModel | FinanceMonth,
        transaction_id: str,
    ) -> FinanceTransaction:
        rows = await self._transactions(
            month,
            include_deleted=True,
            transaction_id=transaction_id,
        )
        if not rows:
            raise FinanceNotFoundError
        return rows[0]

    async def confirmed_operation(
        self,
        *,
        owner_username: str,
        author_id: str,
        operation_id: str,
    ) -> FinanceTransaction | None:
        month = await self.session.scalar(
            select(FinanceMonthModel)
            .join(FinanceTrackerModel)
            .join(FinanceTransactionModel)
            .where(
                FinanceTrackerModel.owner_username == owner_username,
                FinanceTransactionModel.author_id == author_id,
                FinanceTransactionModel.operation_id == operation_id,
            )
            .execution_options(populate_existing=True),
        )
        if month is None:
            return None
        transaction_id = await self.session.scalar(
            select(FinanceTransactionModel.id).where(
                FinanceTransactionModel.month_id == month.id,
                FinanceTransactionModel.operation_id == operation_id,
                FinanceTransactionModel.author_id == author_id,
            ),
        )
        if transaction_id is None:
            return None
        return await self._transaction_view_by_id(month, transaction_id)

    async def create_transaction(
        self,
        *,
        write: FinanceTransactionCreation,
    ) -> FinanceTransaction:
        model = FinanceTransactionModel(
            receipt=FinanceReceiptSchema(write.params.draft.receipt)
            if write.params.draft.receipt
            else None,
            month_id=write.month.id,
            month_category_id=write.category.id,
            kind=write.category.kind,
            original_amount=write.params.draft.amount,
            original_currency=write.params.draft.currency,
            amount_rub=write.pricing.amount_rub,
            rate_set_id=write.pricing.rate_set_id,
            occurred_at=write.params.draft.occurred_at,
            description=write.params.draft.description,
            author_username=write.params.owner_username,
            source=write.params.actor.source,
            author_id=write.params.actor.identifier,
            author_label=write.params.actor.label,
            operation_id=write.params.actor.operation_id,
            version=1,
            deleted_at=None,
            created_at=write.params.now,
            updated_at=write.params.now,
        )
        self.session.add(model)
        await self.session.flush()
        return await self._transaction_view_by_id(write.month, model.id)

    async def _owned_transaction(
        self,
        month: FinanceMonthModel,
        transaction_id: str,
    ) -> FinanceTransactionModel:
        model = await self.session.scalar(
            select(FinanceTransactionModel)
            .where(
                FinanceTransactionModel.id == transaction_id,
                FinanceTransactionModel.month_id == month.id,
            )
            .with_for_update()
            .execution_options(populate_existing=True),
        )
        if model is None:
            raise FinanceNotFoundError
        return model

    def _revision(
        self,
        transaction: FinanceTransaction,
        action: FinanceRevisionAction,
        owner_username: str,
        now: datetime,
    ) -> FinanceTransactionRevisionModel:
        return FinanceTransactionRevisionModel(
            transaction_id=transaction.id,
            number=transaction.version,
            action=action,
            previous_state=FinanceTransactionSnapshotSchema.from_domain_schema(
                transaction.snapshot(),
            ),
            actor_username=owner_username,
            changed_at=now,
        )

    async def update_transaction(
        self,
        *,
        write: FinanceTransactionUpdate,
    ) -> FinanceTransaction:
        pricing = write.effective_pricing
        transaction_id = await self.session.scalar(
            update(FinanceTransactionModel)
            .where(
                FinanceTransactionModel.id == write.transaction.id,
                FinanceTransactionModel.month_id == write.month.id,
                FinanceTransactionModel.version == write.params.version,
                FinanceTransactionModel.deleted_at.is_(None),
            )
            .values(
                receipt=FinanceReceiptSchema(write.params.draft.receipt)
                if write.params.draft.receipt
                else None,
                month_category_id=write.category_id,
                former_category_id=None
                if write.category
                else FinanceTransactionModel.former_category_id,
                kind=write.kind,
                original_amount=write.params.draft.amount,
                original_currency=write.params.draft.currency,
                amount_rub=pricing.amount_rub,
                rate_set_id=pricing.rate_set_id,
                occurred_at=write.params.draft.occurred_at,
                description=write.params.draft.description,
                version=FinanceTransactionModel.version + 1,
                updated_at=write.params.now,
            )
            .returning(FinanceTransactionModel.id),
        )
        if transaction_id is None:
            raise FinanceConflictError
        self.session.add(
            self._revision(
                write.transaction,
                FinanceRevisionAction.UPDATE,
                write.params.owner_username,
                write.params.now,
            ),
        )
        await self.session.flush()
        return await self._transaction_view_by_id(write.month, transaction_id)

    async def set_transaction_deleted(
        self,
        *,
        write: FinanceTransactionDeletionChange,
    ) -> FinanceTransaction:
        transaction_id = await self.session.scalar(
            update(FinanceTransactionModel)
            .where(
                FinanceTransactionModel.id == write.transaction.id,
                FinanceTransactionModel.month_id == write.month.id,
                FinanceTransactionModel.version == write.params.version,
            )
            .values(
                deleted_at=write.params.now if write.params.deleted else None,
                version=FinanceTransactionModel.version + 1,
                updated_at=write.params.now,
            )
            .returning(FinanceTransactionModel.id),
        )
        if transaction_id is None:
            raise FinanceConflictError
        self.session.add(
            self._revision(
                write.transaction,
                write.action,
                write.params.owner_username,
                write.params.now,
            ),
        )
        await self.session.flush()
        return await self._transaction_view_by_id(write.month, transaction_id)

    async def revisions(
        self,
        *,
        owner_username: str,
        transaction_id: str,
        now: datetime,
    ) -> list[FinanceTransactionRevision]:
        _, month = await self._month(owner_username, now)
        await self._owned_transaction(month, transaction_id)
        return await self._revisions(transaction_id)

    async def _revisions(self, transaction_id: str) -> list[FinanceTransactionRevision]:
        rows = await self.session.scalars(
            select(FinanceTransactionRevisionModel)
            .where(FinanceTransactionRevisionModel.transaction_id == transaction_id)
            .order_by(FinanceTransactionRevisionModel.number.desc()),
        )
        return [
            FinanceTransactionRevision(
                number=row.number,
                action=row.action,
                previous_state=row.previous_state.to_domain_schema(),
                actor_username=row.actor_username,
                changed_at=row.changed_at,
            )
            for row in rows
        ]

    async def _period_month(
        self,
        owner_username: str,
        period_start: date,
    ) -> tuple[FinanceTrackerModel, FinanceMonthModel]:
        tracker = await self._tracker(owner_username)
        month = await self.session.scalar(
            select(FinanceMonthModel).where(
                FinanceMonthModel.tracker_id == tracker.id,
                FinanceMonthModel.period_start == period_start,
            ),
        )
        if month is None:
            raise FinanceNotFoundError
        return tracker, month

    async def get_month_for_period(
        self,
        *,
        owner_username: str,
        period_start: date,
    ) -> FinanceMonth:
        tracker, month = await self._period_month(owner_username, period_start)
        return await self._view(tracker, month)

    async def transactions_for_period(
        self,
        *,
        owner_username: str,
        period_start: date,
        include_deleted: bool,
    ) -> list[FinanceTransaction]:
        _, month = await self._period_month(owner_username, period_start)
        return await self._transactions(
            month,
            include_deleted=include_deleted,
            transaction_id=None,
        )

    async def revisions_for_period(
        self,
        *,
        owner_username: str,
        period_start: date,
        transaction_id: str,
    ) -> list[FinanceTransactionRevision]:
        _, month = await self._period_month(owner_username, period_start)
        await self._owned_transaction(month, transaction_id)
        return await self._revisions(transaction_id)

    async def products(
        self,
        *,
        owner_username: str,
        query: str,
        limit: int,
    ) -> list[FinanceProduct]:
        tx = FinanceTransactionModel
        lines = func.jsonb_array_elements(
            type_coerce(tx.receipt, JSONB)["items"],
        ).table_valued(column("value", JSONB), with_ordinality="ordinality")
        name = lines.c.value["name"].astext
        barcode = lines.c.value["barcode"].astext
        matches = (
            select(
                name.label("name"),
                barcode.label("barcode"),
                lines.c.value["unit"].astext.label("unit"),
                lines.c.value["unit_price"].astext.label("unit_price"),
                tx.original_currency.label("currency"),
                tx.occurred_at,
                tx.created_at,
                func.row_number()
                .over(
                    partition_by=(barcode, case((barcode == "", func.lower(name)), else_="")),
                    order_by=(
                        tx.occurred_at.desc(),
                        tx.created_at.desc(),
                        tx.id,
                        lines.c.ordinality,
                    ),
                )
                .label("purchase"),
            )
            .select_from(tx)
            .join(FinanceMonthModel, FinanceMonthModel.id == tx.month_id)
            .join(FinanceTrackerModel, FinanceTrackerModel.id == FinanceMonthModel.tracker_id)
            .join(lines, true())
            .where(
                FinanceTrackerModel.owner_username == owner_username,
                tx.deleted_at.is_(None),
                tx.kind == FinanceKind.EXPENSE,
                or_(
                    name.icontains(query, autoescape=True),
                    barcode.icontains(query, autoescape=True),
                ),
            )
            .subquery()
        )
        results = await self.session.execute(
            select(matches)
            .where(matches.c.purchase == 1)
            .order_by(
                (matches.c.barcode == query).desc(),
                matches.c.occurred_at.desc(),
                matches.c.created_at.desc(),
                matches.c.name,
                matches.c.barcode,
            )
            .limit(limit),
        )
        return [
            FinanceProduct(
                name=row.name,
                barcode=row.barcode,
                unit=FinanceProductUnit(row.unit),
                unit_price=row.unit_price,
                currency=row.currency,
            )
            for row in results
        ]

    async def statistics_data(
        self,
        *,
        owner_username: str,
        start: datetime,
        end: datetime,
        currency: FinanceCurrency | None,
    ) -> FinanceStatisticsData:
        tracker = await self._tracker(owner_username)
        available_since = await self.session.scalar(
            select(func.min(FinanceMonthModel.period_start)).where(
                FinanceMonthModel.tracker_id == tracker.id,
            ),
        )
        if available_since is None:
            raise FinanceNotFoundError
        rows = await self.session.execute(
            select(
                FinanceTransactionModel,
                FinanceMonthModel.period_start,
                FinanceRateModel.rub_per_unit,
                FinanceMonthModel.currency,
            )
            .join(FinanceMonthModel, FinanceMonthModel.id == FinanceTransactionModel.month_id)
            .outerjoin(
                FinanceRateModel,
                (FinanceRateModel.rate_set_id == FinanceTransactionModel.rate_set_id)
                & (
                    FinanceRateModel.currency
                    == (currency if currency is not None else FinanceMonthModel.currency)
                ),
            )
            .where(
                FinanceMonthModel.tracker_id == tracker.id,
                FinanceTransactionModel.deleted_at.is_(None),
                FinanceTransactionModel.occurred_at >= start,
                FinanceTransactionModel.occurred_at < end,
            ),
        )
        transactions = rows.all()
        end_date = end.astimezone(tracker.time_zone).date()
        # A zone change can shift an operation into a report before its saved month.
        shifted = {tx.month_id for tx, period, _, _ in transactions if period >= end_date}
        snapshots = await self.session.execute(
            select(FinanceMonthCategoryModel, FinanceMonthModel.period_start)
            .join(FinanceMonthModel, FinanceMonthModel.id == FinanceMonthCategoryModel.month_id)
            .where(
                FinanceMonthModel.tracker_id == tracker.id,
                or_(FinanceMonthModel.period_start < end_date, FinanceMonthModel.id.in_(shifted)),
            )
            .order_by(FinanceMonthModel.period_start),
        )
        month_currencies = None
        if currency is None:
            months = await self.session.execute(
                select(FinanceMonthModel.period_start, FinanceMonthModel.currency).where(
                    FinanceMonthModel.tracker_id == tracker.id,
                    FinanceMonthModel.period_start
                    >= start.astimezone(tracker.time_zone).date().replace(day=1),
                    FinanceMonthModel.period_start < end_date,
                ),
            )
            month_currencies = {month.period_start: month.currency for month in months}
        return FinanceStatisticsData(
            available_since=available_since,
            time_zone=tracker.time_zone,
            postings=[
                tx.to_posting(period, currency if currency is not None else month_currency, rate)
                for tx, period, rate, month_currency in transactions
            ],
            labels=[
                FinanceCategoryLabel(
                    snapshot_id=row.id,
                    stable_id=row.category_id,
                    period=period,
                    name=row.name,
                )
                for row, period in snapshots
            ],
            month_currencies=month_currencies,
        )

    async def lock_month_for_period(
        self,
        *,
        owner_username: str,
        period_start: date,
    ) -> FinanceMonth:
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtext(owner_username))),
        )
        tracker, month = await self._period_month(owner_username, period_start)
        return await self._view(tracker, month)

    async def transaction_for_period(
        self,
        *,
        owner_username: str,
        period_start: date,
        transaction_id: str,
    ) -> FinanceTransaction:
        _, month = await self._period_month(owner_username, period_start)
        return await self._transaction_view_by_id(month, transaction_id)
