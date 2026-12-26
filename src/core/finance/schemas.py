import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext
from typing import Self, TypedDict
from zoneinfo import ZoneInfo

from core.finance.enums import (
    FinanceCurrency,
    FinanceEventKind,
    FinanceKind,
    FinanceLimitScope,
    FinanceProductUnit,
    FinanceRevisionAction,
    FinanceSource,
    FinanceStatisticsCurrency,
    FinanceStatisticsGranularity,
    FinanceStatisticsPeriod,
    FinanceTaxMode,
)
from core.finance.exceptions import (
    FinanceConflictError,
    FinanceNotFoundError,
    FinanceRateUnavailableError,
    InvalidFinanceDataError,
)
from core.i18n.enums import LanguageEnum
from core.utils import next_month

MONEY_QUANTUM = {
    FinanceCurrency.AMD: Decimal(1),
    FinanceCurrency.RUB: Decimal("0.01"),
    FinanceCurrency.USD: Decimal("0.01"),
    FinanceCurrency.EUR: Decimal("0.01"),
}
CATEGORY_NAME_MAX_LENGTH = 255
TRANSACTION_DESCRIPTION_MAX_LENGTH = 2000
AMOUNT_MAX_INTEGER_DIGITS = 18
TAX_RATE_SCALE = 10_000
TAX_FULL_RATE = 100 * TAX_RATE_SCALE


class Amount(Decimal):
    __slots__ = ()

    @classmethod
    def receipt_value(cls, value: str, currency: FinanceCurrency) -> Amount:
        if not re.fullmatch(r"[0-9]{1,18}(?:[.][0-9]{1,12})?", value):
            raise InvalidFinanceDataError
        amount = cls(value)
        currency.validate_money(amount, positive=False)
        return amount

    def validate_range(self) -> None:
        if not self.is_finite() or self.adjusted() >= AMOUNT_MAX_INTEGER_DIGITS:
            raise InvalidFinanceDataError

    def validate_precision(self, currency: FinanceCurrency) -> None:
        self.validate_range()
        try:
            if self % MONEY_QUANTUM[currency] != 0:
                raise InvalidFinanceDataError
        except InvalidOperation as error:
            raise InvalidFinanceDataError from error

    def rounded(self, currency: FinanceCurrency) -> Amount:
        return Amount(self.quantize(MONEY_QUANTUM[currency], rounding=ROUND_HALF_UP))

    def converted(self, currency: FinanceCurrency, factor: Decimal) -> Amount:
        converted = Amount(self * factor)
        converted.validate_range()
        rounded = converted.rounded(currency)
        rounded.validate_precision(currency)
        return rounded


class FinanceCategoryName(str):
    __slots__ = ()

    def __new__(cls, value: str) -> Self:
        normalized = " ".join(value.split())
        if (
            not normalized
            or len(normalized) > CATEGORY_NAME_MAX_LENGTH
            or len(normalized.casefold()) > CATEGORY_NAME_MAX_LENGTH
        ):
            raise InvalidFinanceDataError
        return super().__new__(cls, normalized)

    @property
    def normalized(self) -> str:
        return self.casefold()


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceCategory:
    id: str
    stable_id: str
    kind: FinanceKind
    name: FinanceCategoryName
    planned_amount: Amount | None
    actual_amount: Amount
    difference: Amount | None
    position: int
    archived: bool

    def check_active(self) -> None:
        if self.archived:
            raise FinanceConflictError

    def check_accepting_transaction(self, existing_category_id: str | None) -> None:
        if self.archived and self.id != existing_category_id:
            raise FinanceConflictError

    @classmethod
    def from_snapshot(
        cls,
        snapshot: FinanceCategorySnapshot,
        currency: FinanceCurrency,
        actual_amount: Amount,
    ) -> FinanceCategory:
        difference = (
            Amount(
                snapshot.planned_amount - actual_amount
                if snapshot.kind == FinanceKind.EXPENSE
                else actual_amount - snapshot.planned_amount,
            ).rounded(currency)
            if snapshot.planned_amount is not None
            else None
        )
        return cls(
            id=snapshot.id,
            stable_id=snapshot.stable_id,
            kind=snapshot.kind,
            name=snapshot.name,
            planned_amount=snapshot.planned_amount,
            actual_amount=actual_amount.rounded(currency),
            difference=difference,
            position=snapshot.position,
            archived=snapshot.archived,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceOpeningProjection:
    currency: FinanceCurrency
    amount_rub: Amount
    month_rate: Decimal
    movement_id: str | None
    transaction_id: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceTransfers:
    contributions: Amount
    withdrawals: Amount
    opening_allocation: Amount

    @property
    def effect(self) -> Amount:
        return Amount(self.withdrawals - self.contributions - self.opening_allocation)

    @classmethod
    def empty(cls) -> FinanceTransfers:
        return cls(contributions=Amount(0), withdrawals=Amount(0), opening_allocation=Amount(0))


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceMonth:
    id: str
    tracker_id: str
    period_start: date
    time_zone: ZoneInfo
    currency: FinanceCurrency
    opening_balance: Amount
    actual_income: Amount
    actual_expense: Amount
    planned_income: Amount | None
    planned_expense: Amount | None
    closing_balance: Amount
    transfers: dict[FinanceCurrency, FinanceTransfers]
    carry_correction: Amount | None
    categories: list[FinanceCategory]

    @property
    def income_minus_expenses(self) -> Amount:
        return Amount(self.actual_income - self.actual_expense)

    @classmethod
    def compose(cls, snapshot: FinanceMonthSnapshot, actuals: FinanceActuals) -> FinanceMonth:
        categories = [
            FinanceCategory.from_snapshot(
                category,
                snapshot.currency,
                actuals.by_category.get(category.id, Amount(0)),
            )
            for category in snapshot.categories
        ]
        return cls(
            id=snapshot.id,
            tracker_id=snapshot.tracker_id,
            period_start=snapshot.period_start,
            time_zone=snapshot.time_zone,
            currency=snapshot.currency,
            opening_balance=snapshot.opening_balance,
            actual_income=actuals.income.rounded(snapshot.currency),
            actual_expense=actuals.expense.rounded(snapshot.currency),
            planned_income=snapshot.planned_total(FinanceKind.INCOME),
            planned_expense=snapshot.planned_total(FinanceKind.EXPENSE),
            carry_correction=actuals.carry_correction,
            transfers=actuals.transfers,
            closing_balance=actuals.closing_balance(snapshot.opening_balance, snapshot.currency),
            categories=categories,
        )

    def check_transaction_period(self, period: date | None, *, allow_older: bool) -> None:
        if period is None or period == self.period_start:
            return
        if period.day != 1 or period > self.period_start:
            raise FinanceConflictError
        if not allow_older and next_month(period) != self.period_start:
            raise FinanceConflictError

    def is_before_previous_month(self, now: datetime) -> bool:
        current = now.astimezone(self.time_zone).date().replace(day=1)
        return self.period_start < current and next_month(self.period_start) < current

    def crossed_limits(
        self,
        before: FinanceMonth,
        transaction: FinanceTransaction,
    ) -> list[FinanceEventPayload]:
        limits = []
        for category in self.categories:
            if category.kind != FinanceKind.EXPENSE or category.planned_amount is None:
                continue
            previous = before.get_category(category.id)
            if previous.actual_amount <= category.planned_amount < category.actual_amount:
                limits.append(
                    FinanceLimit(
                        scope=FinanceLimitScope.CATEGORY,
                        category_id=category.id,
                        category_name=category.name,
                        planned=category.planned_amount,
                        actual=category.actual_amount,
                    ),
                )
        if (
            self.planned_expense is not None
            and before.actual_expense <= self.planned_expense < self.actual_expense
        ):
            limits.append(
                FinanceLimit(
                    scope=FinanceLimitScope.MONTH,
                    category_id=None,
                    category_name="",
                    planned=self.planned_expense,
                    actual=self.actual_expense,
                ),
            )
        return [FinanceEventPayload.for_limit(self, transaction, limit) for limit in limits]

    def get_category(self, category_id: str) -> FinanceCategory:
        for category in self.categories:
            if category.id == category_id:
                return category
        raise FinanceNotFoundError

    def check_category_name(
        self,
        kind: FinanceKind,
        name: FinanceCategoryName,
        excluded_id: str | None,
    ) -> None:
        if any(
            category.kind == kind
            and category.name.normalized == name.normalized
            and category.id != excluded_id
            for category in self.categories
        ):
            raise FinanceConflictError

    def next_category_position(self, kind: FinanceKind) -> int:
        return (
            max(
                (category.position for category in self.categories if category.kind == kind),
                default=-1,
            )
            + 1
        )

    def convert_amounts(
        self,
        currency: FinanceCurrency,
        factor: Decimal,
    ) -> FinanceCurrencyConversion:
        return FinanceCurrencyConversion(
            opening_balance=self.opening_balance.converted(currency, factor),
            plans={
                category.id: category.planned_amount.converted(currency, factor)
                for category in self.categories
                if category.planned_amount is not None
            },
        )

    def needs_budget_rate(self, currency: FinanceStatisticsCurrency) -> bool:
        return currency not in {FinanceStatisticsCurrency.MONTH, self.currency} and (
            self.opening_balance != 0
            or any(category.planned_amount for category in self.categories)
        )

    def statistics_projection(
        self,
        currency: FinanceCurrency,
        facts: list[FinanceStatisticsFact],
        rate: FinanceRateSet | None,
    ) -> FinanceMonth:
        factor = rate.conversion_factor(self.currency, currency) if rate is not None else Decimal(1)
        current = [
            fact
            for fact in facts
            if fact.occurred_at.astimezone(self.time_zone).date().replace(day=1)
            == self.period_start
        ]
        by_category = {
            category.id: Amount(
                sum(
                    (
                        share.amount
                        for fact in current
                        for share in fact.shares
                        if share.category_id == category.stable_id
                    ),
                    Amount(0),
                ),
            )
            for category in self.categories
        }
        return FinanceMonth.compose(
            FinanceMonthSnapshot(
                id=self.id,
                tracker_id=self.tracker_id,
                period_start=self.period_start,
                time_zone=self.time_zone,
                currency=currency,
                opening_balance=self.opening_balance.converted(currency, factor),
                categories=[
                    FinanceCategorySnapshot(
                        id=row.id,
                        stable_id=row.stable_id,
                        kind=row.kind,
                        name=row.name,
                        planned_amount=row.planned_amount.converted(currency, factor)
                        if row.planned_amount is not None
                        else None,
                        position=row.position,
                        archived=row.archived,
                    )
                    for row in self.categories
                ],
            ),
            FinanceActuals(
                transfers=self.transfers,
                carry_correction=self.carry_correction.converted(currency, factor)
                if self.carry_correction is not None
                else None,
                income=Amount(
                    sum(
                        (fact.amount for fact in current if fact.kind == FinanceKind.INCOME),
                        Amount(0),
                    ),
                ),
                expense=Amount(
                    sum(
                        (fact.amount for fact in current if fact.kind == FinanceKind.EXPENSE),
                        Amount(0),
                    ),
                ),
                by_category=by_category,
            ),
        )

    def amount_snapshot(self) -> FinanceCurrencyConversion:
        return FinanceCurrencyConversion(
            opening_balance=self.opening_balance,
            plans={
                category.id: category.planned_amount
                for category in self.categories
                if category.planned_amount is not None
            },
        )

    def rollover(self, excluded_stable_ids: set[str]) -> FinanceMonthRollover:
        self.closing_balance.validate_precision(self.currency)
        return FinanceMonthRollover(
            period_start=next_month(self.period_start),
            currency=self.currency,
            opening_balance=self.closing_balance,
            previous_month_id=self.id,
            categories=[
                category
                for category in self.categories
                if not category.archived and category.stable_id not in excluded_stable_ids
            ],
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceCategorySnapshot:
    id: str
    stable_id: str
    kind: FinanceKind
    name: FinanceCategoryName
    planned_amount: Amount | None
    position: int
    archived: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceMonthSnapshot:
    id: str
    tracker_id: str
    period_start: date
    time_zone: ZoneInfo
    currency: FinanceCurrency
    opening_balance: Amount
    categories: list[FinanceCategorySnapshot]

    def planned_total(self, kind: FinanceKind) -> Amount | None:
        active = [
            category
            for category in self.categories
            if category.kind == kind and not category.archived
        ]
        if any(category.planned_amount is None for category in active):
            return None
        return Amount(sum((category.planned_amount or Amount(0) for category in active), Amount(0)))


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceTransactionTotals:
    income: Amount
    expense: Amount
    by_category: dict[str, Amount]

    @classmethod
    def from_postings(cls, postings: Iterable[FinancePosting]) -> Self:
        income = Decimal(0)
        expense = Decimal(0)
        by_category: dict[str, Amount] = {}
        for posting in postings:
            for category_id, amount in posting.amounts_by_category.items():
                if category_id:
                    by_category[category_id] = Amount(
                        by_category.get(category_id, Amount(0)) + amount,
                    )
            if posting.kind == FinanceKind.INCOME:
                income += posting.amount
            else:
                expense += posting.amount
        return cls(income=Amount(income), expense=Amount(expense), by_category=by_category)


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceActuals(FinanceTransactionTotals):
    transfers: dict[FinanceCurrency, FinanceTransfers]
    carry_correction: Amount | None

    def closing_balance(self, opening: Amount, currency: FinanceCurrency) -> Amount:
        transfers = self.transfers.get(currency, FinanceTransfers.empty())
        return Amount(opening + self.income - self.expense + transfers.effect).rounded(currency)


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceCurrencyConversion:
    opening_balance: Amount
    plans: dict[str, Amount]


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceMonthRollover:
    period_start: date
    currency: FinanceCurrency
    opening_balance: Amount
    previous_month_id: str
    categories: list[FinanceCategory]


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceTemplateCategory:
    kind: FinanceKind
    name: FinanceCategoryName
    position: int


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceTracker:
    id: str
    time_zone: ZoneInfo

    def current_period(self, now: datetime) -> date:
        local = now.astimezone(self.time_zone)
        return date(local.year, local.month, 1)


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceReceiptLimits:
    max_items: int
    max_product_name_length: int
    max_barcode_length: int
    max_taxes: int
    max_tax_name_length: int


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceReceiptItem:
    name: str
    barcode: str
    unit: FinanceProductUnit
    quantity: str
    unit_price: str
    amount: str
    discount: str
    category_id: str

    def validate(self, currency: FinanceCurrency, limits: FinanceReceiptLimits) -> None:
        if (
            not self.name.strip()
            or len(self.name) > limits.max_product_name_length
            or len(self.barcode) > limits.max_barcode_length
            or "\x00" in self.name + self.barcode
            or self.unit not in FinanceProductUnit
            or (not self.quantity and (self.unit or self.unit_price))
        ):
            raise InvalidFinanceDataError
        gross = Amount.receipt_value(self.amount, currency)
        if Amount.receipt_value(self.discount, currency) > gross:
            raise InvalidFinanceDataError
        if self.quantity and (
            not re.fullmatch(r"[0-9]{1,18}(?:[.][0-9]{1,6}0{0,6})?", self.quantity)
            or Decimal(self.quantity) <= 0
        ):
            raise InvalidFinanceDataError
        if self.unit_price:
            price = Amount.receipt_value(self.unit_price, currency)
            expected = Amount(Decimal(self.quantity) * price)
            expected.validate_range()
            if expected.rounded(currency) != gross:
                raise InvalidFinanceDataError

    @property
    def subtotal(self) -> Decimal:
        return Decimal(self.amount) - Decimal(self.discount)


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceReceiptTax:
    name: str
    mode: FinanceTaxMode
    value: str
    included: bool

    def validate(self, currency: FinanceCurrency, limits: FinanceReceiptLimits) -> None:
        if len(self.name) > limits.max_tax_name_length or "\x00" in self.name:
            raise InvalidFinanceDataError
        if self.mode == FinanceTaxMode.MONEY:
            amount = Amount.receipt_value(self.value, currency)
            places = -MONEY_QUANTUM[currency].adjusted()
            if amount <= 0 or len(self.value.partition(".")[2]) > places:
                raise InvalidFinanceDataError
        elif (
            self.mode != FinanceTaxMode.PERCENT
            or not re.fullmatch(r"[0-9]{1,18}(?:[.][0-9]{1,4})?", self.value)
            or not 0 < self.rate <= TAX_FULL_RATE
        ):
            raise InvalidFinanceDataError

    @property
    def rate(self) -> int:
        return int(Decimal(self.value) * TAX_RATE_SCALE)

    def units(self, currency: FinanceCurrency, base: int, denominator: int) -> int:
        if self.mode == FinanceTaxMode.MONEY:
            return int(Decimal(self.value) / MONEY_QUANTUM[currency])
        whole, remainder = divmod(base * self.rate, denominator)
        return whole + (2 * remainder >= denominator)


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceReceipt:
    items: list[FinanceReceiptItem]
    discount: str
    taxes: list[FinanceReceiptTax]

    def validate(
        self,
        currency: FinanceCurrency,
        amount: Amount,
        limits: FinanceReceiptLimits,
    ) -> None:
        if not 1 <= len(self.items) <= limits.max_items or len(self.taxes) > limits.max_taxes:
            raise InvalidFinanceDataError
        for item in self.items:
            item.validate(currency, limits)
        Amount.receipt_value(self.discount, currency)
        for tax in self.taxes:
            tax.validate(currency, limits)
        if sum(self.paid_amounts(currency)) != amount:
            raise InvalidFinanceDataError

    @property
    def category_ids(self) -> set[str]:
        return {item.category_id for item in self.items if item.category_id}

    def paid_amounts(self, currency: FinanceCurrency) -> list[Decimal]:
        quantum = MONEY_QUANTUM[currency]
        units = [int(item.subtotal / quantum) for item in self.items]
        discount = int(Decimal(self.discount) / quantum)
        base = sum(units) - discount
        if base <= 0:
            raise InvalidFinanceDataError
        if discount:
            units = self._allocate(units, -discount)
        if self.taxes and (added := self._added_tax_units(currency, base)):
            units = self._allocate(units, added)
        return [value * quantum for value in units]

    def _added_tax_units(self, currency: FinanceCurrency, base: int) -> int:
        included = [tax for tax in self.taxes if tax.included]
        net = base - sum(
            tax.units(currency, base, TAX_FULL_RATE)
            for tax in included
            if tax.mode == FinanceTaxMode.MONEY
        )
        rates = [tax for tax in included if tax.mode == FinanceTaxMode.PERCENT]
        denominator = TAX_FULL_RATE + sum(tax.rate for tax in rates)
        if net < 0 or sum(tax.units(currency, net, denominator) for tax in rates) > net:
            raise InvalidFinanceDataError
        return sum(
            tax.units(currency, base, TAX_FULL_RATE) for tax in self.taxes if not tax.included
        )

    @staticmethod
    def _allocate(units: list[int], adjustment: int) -> list[int]:
        subtotal = sum(units)
        # Integer remainders keep ties exact, including near the upper money limit.
        shares = [divmod(value * abs(adjustment), subtotal) for value in units]
        left = abs(adjustment) - sum(share for share, _ in shares)
        order = sorted(range(len(units)), key=lambda i: shares[i][1], reverse=True)
        extra = set(order[:left])
        sign = 1 if adjustment > 0 else -1
        return [value + sign * (shares[i][0] + (i in extra)) for i, value in enumerate(units)]


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceAllocation:
    category_id: str
    currency: FinanceCurrency
    amount: Decimal
    receipt: FinanceReceipt | None

    @property
    def amounts(self) -> dict[str, Decimal]:
        if self.receipt is None:
            return {self.category_id: self.amount}
        amounts: dict[str, Decimal] = {}
        for item, paid in zip(
            self.receipt.items,
            self.receipt.paid_amounts(self.currency),
            strict=True,
        ):
            if paid:
                key = item.category_id or self.category_id
                amounts[key] = amounts.get(key, Decimal(0)) + paid
        return amounts

    def converted(self, amount_rub: Decimal, rate: Decimal) -> dict[str, Decimal]:
        amounts = self.amounts
        if len(amounts) == 1:
            return {next(iter(amounts)): amount_rub / rate}
        # Multiplying two 30-digit values before dividing preserves exact half-cent ties.
        with localcontext(prec=60):
            denominator = self.amount * rate
            return {key: amount_rub * amounts[key] / denominator for key in sorted(amounts)}


@dataclass(frozen=True, slots=True, kw_only=True)
class FinancePosting:
    kind: FinanceKind
    currency: FinanceCurrency
    occurred_at: datetime
    period_start: date
    allocation: FinanceAllocation
    amount_rub: Decimal
    rub_per_unit: Decimal | None

    @property
    def rate(self) -> Decimal:
        if self.rub_per_unit is None or self.rub_per_unit <= 0:
            raise FinanceRateUnavailableError
        return self.rub_per_unit

    @property
    def amount(self) -> Amount:
        return Amount(self.amount_rub / self.rate)

    @property
    def amounts_by_category(self) -> dict[str, Decimal]:
        return self.allocation.converted(self.amount_rub, self.rate)


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceProduct:
    name: str
    barcode: str
    unit: FinanceProductUnit
    unit_price: str
    currency: FinanceCurrency


class FinanceProductSearchTerm(str):
    __slots__ = ()

    def __new__(cls, value: str) -> Self:
        term = value.strip()
        if not term or "\x00" in term:
            raise InvalidFinanceDataError
        return super().__new__(cls, term)


@dataclass(frozen=True, slots=True, kw_only=True)
class SearchFinanceProductsParams:
    owner_username: str
    query: FinanceProductSearchTerm
    limit: int


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceTransactionDraft:
    receipt_limits: FinanceReceiptLimits
    receipt: FinanceReceipt | None
    keep_receipt: bool
    category_id: str
    amount: Amount
    currency: FinanceCurrency
    occurred_at: datetime
    description: str

    def check_categories(
        self,
        month: FinanceMonth,
        existing: FinanceTransaction | None,
    ) -> FinanceCategory | None:
        if existing is not None and existing.category_id is None and not self.category_id:
            category = None
            kind = existing.kind
        else:
            category = month.get_category(self.category_id)
            category.check_accepting_transaction(existing.category_id if existing else None)
            kind = category.kind
        if self.receipt is not None:
            if kind != FinanceKind.EXPENSE:
                raise InvalidFinanceDataError
            retained = existing.receipt.category_ids if existing and existing.receipt else set()
            # Deleted snapshots remain uncategorized. Only the old receipt may retain them.
            for category_id in self.receipt.category_ids - retained:
                item_category = month.get_category(category_id)
                item_category.check_accepting_transaction(
                    existing.category_id if existing else None,
                )
                if item_category.kind != FinanceKind.EXPENSE:
                    raise InvalidFinanceDataError
        return category

    def validate(self, *, period_start: date, time_zone: ZoneInfo) -> None:
        self.validate_values()
        local_date = self.occurred_at.astimezone(time_zone).date()
        if local_date.year != period_start.year or local_date.month != period_start.month:
            raise InvalidFinanceDataError

    def validate_values(self) -> None:
        self.currency.validate_money(self.amount, positive=True)
        if self.receipt is not None:
            self.receipt.validate(self.currency, self.amount, self.receipt_limits)
        if self.occurred_at.tzinfo is None:
            raise InvalidFinanceDataError
        if len(self.description) > TRANSACTION_DESCRIPTION_MAX_LENGTH:
            raise InvalidFinanceDataError


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceTransaction:
    receipt: FinanceReceipt | None
    attachment_count: int
    managed_by_assets: bool
    created_at: datetime
    source: FinanceSource
    author_id: str
    author_label: str
    id: str
    category_id: str | None
    category_name: str
    kind: FinanceKind
    amount: Amount
    currency: FinanceCurrency
    converted_amount: Amount
    occurred_at: datetime
    description: str
    rate_effective_on: date
    version: int
    deleted: bool
    pricing: FinanceTransactionPricing

    @property
    def allows_direct_changes(self) -> bool:
        return not self.managed_by_assets

    def check_writable(self, month: FinanceMonth, now: datetime) -> None:
        if not self.allows_direct_changes:
            raise FinanceConflictError
        current = now.astimezone(month.time_zone).date().replace(day=1)
        if (
            month.period_start != current
            and self.created_at.astimezone(month.time_zone).date().replace(day=1) != current
        ):
            raise FinanceConflictError

    def receipt_only(self, draft: FinanceTransactionDraft) -> bool:
        if (
            draft.receipt is None
            or self.receipt == draft.receipt
            or self.amount != draft.amount
            or self.currency != draft.currency
            or self.occurred_at != draft.occurred_at
            or self.description != draft.description
            or (self.category_id or "") != draft.category_id
        ):
            return False
        before = FinanceAllocation(
            category_id=draft.category_id,
            amount=self.amount,
            currency=self.currency,
            receipt=self.receipt,
        )
        return before.amounts == replace(before, receipt=draft.receipt).amounts

    def validate_update(
        self,
        params: UpdateFinanceTransactionParams,
        month: FinanceMonth,
    ) -> UpdateFinanceTransactionParams:
        self.check_updatable(params.version)
        draft = params.draft
        if draft.keep_receipt:
            if self.receipt and draft.currency != self.currency:
                raise FinanceConflictError
            draft = replace(draft, receipt=self.receipt, keep_receipt=False)
        if draft.occurred_at == self.occurred_at:
            draft.validate_values()
        else:
            draft.validate(period_start=month.period_start, time_zone=month.time_zone)
        if not self.allows_direct_changes or not self.receipt_only(draft):
            self.check_writable(month, params.now)
            if not draft.category_id and self.category_id is None:
                raise FinanceNotFoundError
        return replace(params, draft=draft)

    def check_updatable(self, version: int) -> None:
        if self.version != version or self.deleted:
            raise FinanceConflictError

    def has_monetary_change(self, draft: FinanceTransactionDraft, time_zone: ZoneInfo) -> bool:
        return (
            self.amount != draft.amount
            or self.currency != draft.currency
            or self.occurred_at.astimezone(time_zone).date()
            != draft.occurred_at.astimezone(time_zone).date()
        )

    def check_deletion_change(self, version: int, *, deleted: bool) -> None:
        if self.version != version or self.deleted == deleted:
            raise FinanceConflictError

    def snapshot(self) -> FinanceTransactionSnapshot:
        return {
            "receipt": self.receipt,
            "categoryId": self.category_id,
            "kind": self.kind.value,
            "amount": str(self.amount),
            "currency": self.currency.value,
            "amountRub": str(self.pricing.amount_rub),
            "rateSetId": self.pricing.rate_set_id,
            "occurredAt": self.occurred_at.isoformat(),
            "description": self.description,
            "version": self.version,
            "deleted": self.deleted,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceTransactionPricing:
    rate_set_id: str
    amount_rub: Amount

    def converted(self, currency: FinanceCurrency, rub_per_unit: Decimal) -> Amount:
        return Amount(self.amount_rub / rub_per_unit).rounded(currency)

    @classmethod
    def from_draft(
        cls,
        draft: FinanceTransactionDraft,
        rate_set_id: str,
        rate_set: FinanceRateSet,
    ) -> FinanceTransactionPricing:
        amount_rub = Amount(draft.amount * rate_set.rates[draft.currency])
        amount_rub.validate_range()
        return cls(
            rate_set_id=rate_set_id,
            amount_rub=amount_rub,
        )


class FinanceTransactionSnapshot(TypedDict):
    receipt: FinanceReceipt | None
    categoryId: str | None
    kind: str
    amount: str
    currency: str
    amountRub: str
    rateSetId: str
    occurredAt: str
    description: str
    version: int
    deleted: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceTransactionRevision:
    number: int
    action: FinanceRevisionAction
    previous_state: FinanceTransactionSnapshot
    actor_username: str
    changed_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceRateSet:
    effective_on: date
    fetched_at: datetime
    rates: dict[FinanceCurrency, Decimal]
    nominals: dict[FinanceCurrency, int]
    payload_hash: str

    def conversion_factor(self, source: FinanceCurrency, target: FinanceCurrency) -> Decimal:
        return self.rates[source] / self.rates[target]


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceCurrencyChange:
    month_id: str
    time_zone: ZoneInfo
    previous_currency: FinanceCurrency
    new_currency: FinanceCurrency
    rate_set_id: str
    before: FinanceCurrencyConversion
    after: FinanceCurrencyConversion
    actor_username: str
    now: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceTransactions:
    transactions: list[FinanceTransaction]


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceRevisions:
    revisions: list[FinanceTransactionRevision]


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceMonthParams:
    owner_username: str
    now: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class EnsureFinanceMonthParams(FinanceMonthParams):
    time_zone: ZoneInfo
    language: LanguageEnum


@dataclass(frozen=True, slots=True, kw_only=True)
class UpdateOpeningBalanceParams(FinanceMonthParams):
    amount: Amount


@dataclass(frozen=True, slots=True, kw_only=True)
class ChangeFinanceCurrencyParams(FinanceMonthParams):
    currency: FinanceCurrency


@dataclass(frozen=True, slots=True, kw_only=True)
class CreateFinanceCategoryParams(FinanceMonthParams):
    kind: FinanceKind
    name: FinanceCategoryName
    planned_amount: Amount | None

    def validate(self, currency: FinanceCurrency) -> None:
        if self.planned_amount is not None:
            currency.validate_money(self.planned_amount, positive=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class UpdateFinanceCategoryParams(FinanceMonthParams):
    category_id: str
    name: FinanceCategoryName
    planned_amount: Amount | None
    position: int

    def validate(self, currency: FinanceCurrency) -> None:
        if self.planned_amount is not None:
            currency.validate_money(self.planned_amount, positive=False)
        if self.position < 0:
            raise InvalidFinanceDataError


@dataclass(frozen=True, slots=True, kw_only=True)
class SetFinanceCategoryArchivedParams(FinanceMonthParams):
    category_id: str
    archived: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class DeleteFinanceCategoryParams(FinanceMonthParams):
    category_id: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ListFinanceTransactionsParams(FinanceMonthParams):
    include_deleted: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceActor:
    source: FinanceSource
    identifier: str
    label: str
    connection_id: str
    telegram_user_id: int | None
    private_chat_id: int | None
    operation_id: str
    month_id: str

    @classmethod
    def web(cls, owner_username: str) -> FinanceActor:
        return cls(
            source=FinanceSource.WEB,
            identifier=owner_username,
            label=owner_username,
            connection_id="",
            telegram_user_id=None,
            private_chat_id=None,
            operation_id="",
            month_id="",
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class TelegramFinanceContextParams:
    telegram_user_id: int
    private_chat_id: int
    now: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class CreateFinanceTransactionParams(FinanceMonthParams):
    period_start: date | None
    draft: FinanceTransactionDraft
    actor: FinanceActor


@dataclass(frozen=True, slots=True, kw_only=True)
class UpdateFinanceTransactionParams(FinanceMonthParams):
    period_start: date | None
    transaction_id: str
    draft: FinanceTransactionDraft
    version: int


@dataclass(frozen=True, slots=True, kw_only=True)
class SetFinanceTransactionDeletedParams(FinanceMonthParams):
    period_start: date | None
    transaction_id: str
    version: int
    deleted: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceTransactionRevisionsParams(FinanceMonthParams):
    transaction_id: str


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceOpeningBalanceUpdate:
    month: FinanceMonth
    params: UpdateOpeningBalanceParams


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceCategoryCreation:
    month: FinanceMonth
    params: CreateFinanceCategoryParams
    position: int


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceCategoryUpdate:
    month: FinanceMonth
    category: FinanceCategory
    params: UpdateFinanceCategoryParams


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceCategoryArchival:
    month: FinanceMonth
    category: FinanceCategory
    params: SetFinanceCategoryArchivedParams


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceCategoryDeletion:
    month: FinanceMonth
    category: FinanceCategory


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceTransactionCreation:
    month: FinanceMonth
    category: FinanceCategory
    params: CreateFinanceTransactionParams
    pricing: FinanceTransactionPricing


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceTransactionUpdate:
    month: FinanceMonth
    category: FinanceCategory | None
    transaction: FinanceTransaction
    params: UpdateFinanceTransactionParams
    pricing: FinanceTransactionPricing | None

    @property
    def effective_pricing(self) -> FinanceTransactionPricing:
        return self.pricing if self.pricing is not None else self.transaction.pricing

    @property
    def category_id(self) -> str | None:
        return self.category.id if self.category is not None else None

    @property
    def kind(self) -> FinanceKind:
        return self.category.kind if self.category is not None else self.transaction.kind


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceTransactionDeletionChange:
    month: FinanceMonth
    transaction: FinanceTransaction
    params: SetFinanceTransactionDeletedParams

    @property
    def action(self) -> FinanceRevisionAction:
        return (
            FinanceRevisionAction.DELETE if self.params.deleted else FinanceRevisionAction.RESTORE
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceEventPayload:
    month_id: str
    period_start: date
    transaction_id: str
    transaction_version: int
    author_id: str
    author_label: str
    source: str
    kind: FinanceKind
    amount: Amount
    currency: FinanceCurrency
    category_id: str | None
    category_name: str
    limit_scope: FinanceLimitScope
    planned_amount: Amount | None
    actual_amount: Amount | None

    @classmethod
    def for_limit(
        cls,
        month: FinanceMonth,
        transaction: FinanceTransaction,
        limit: FinanceLimit,
    ) -> FinanceEventPayload:
        return cls(
            month_id=month.id,
            period_start=month.period_start,
            transaction_id=transaction.id,
            transaction_version=transaction.version,
            author_id=transaction.author_id,
            author_label=transaction.author_label,
            source=transaction.source.value,
            kind=FinanceKind.EXPENSE,
            amount=transaction.amount,
            currency=month.currency,
            category_id=limit.category_id,
            category_name=limit.category_name,
            limit_scope=limit.scope,
            planned_amount=limit.planned,
            actual_amount=limit.actual,
        )

    @classmethod
    def for_transaction(
        cls,
        month: FinanceMonth,
        transaction: FinanceTransaction,
    ) -> FinanceEventPayload:
        return cls(
            month_id=month.id,
            period_start=month.period_start,
            transaction_id=transaction.id,
            transaction_version=transaction.version,
            author_id=transaction.author_id,
            author_label=transaction.author_label,
            source=transaction.source.value,
            kind=transaction.kind,
            amount=transaction.amount,
            currency=transaction.currency,
            category_id=transaction.category_id,
            category_name=transaction.category_name,
            limit_scope=FinanceLimitScope.CATEGORY,
            planned_amount=None,
            actual_amount=None,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceEvent:
    owner_username: str
    kind: FinanceEventKind
    payload: FinanceEventPayload
    created_at: datetime
    expires_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceEventConfig:
    lifetime: timedelta


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceLimit:
    scope: FinanceLimitScope
    category_id: str | None
    category_name: str
    planned: Amount
    actual: Amount


@dataclass(frozen=True, slots=True, kw_only=True)
class ConfirmedFinanceOperationParams:
    actor: FinanceActor
    owner_username: str
    now: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceHistoricalMonthParams(FinanceMonthParams):
    period_start: date

    def check_period(self, month: FinanceMonth) -> None:
        if self.period_start.day != 1 or self.period_start > month.period_start:
            raise InvalidFinanceDataError


@dataclass(frozen=True, slots=True, kw_only=True)
class EnsureHistoricalFinanceMonthParams(FinanceHistoricalMonthParams):
    currency: FinanceCurrency


@dataclass(frozen=True, slots=True, kw_only=True)
class ListHistoricalFinanceTransactionsParams(FinanceHistoricalMonthParams):
    include_deleted: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class HistoricalFinanceRevisionsParams(FinanceHistoricalMonthParams):
    transaction_id: str


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceStatisticsParams(FinanceMonthParams):
    period: FinanceStatisticsPeriod
    currency: FinanceStatisticsCurrency
    period_start: date | None = None

    def report_currency(self, month: FinanceMonth) -> FinanceCurrency | None:
        if self.currency != FinanceStatisticsCurrency.MONTH:
            return FinanceCurrency(self.currency)
        return month.currency if self.period == FinanceStatisticsPeriod.THIS_MONTH else None

    def check_period(self, month: FinanceMonth) -> None:
        if self.period_start is not None and (
            self.period != FinanceStatisticsPeriod.THIS_MONTH
            or self.period_start.day != 1
            or self.period_start > month.period_start
        ):
            raise InvalidFinanceDataError


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceStatisticsWindow:
    start: datetime
    end: datetime
    granularity: FinanceStatisticsGranularity

    @classmethod
    def for_period(
        cls,
        period: FinanceStatisticsPeriod,
        now: datetime,
        time_zone: ZoneInfo,
        period_start: date | None = None,
    ) -> tuple[FinanceStatisticsWindow, FinanceStatisticsWindow]:
        today = now.astimezone(time_zone).date()
        granularity = FinanceStatisticsGranularity.DAY
        if period == FinanceStatisticsPeriod.TODAY:
            start = today
            end = today + timedelta(days=1)
            previous_start = start - timedelta(days=1)
            granularity = FinanceStatisticsGranularity.HOUR
        elif period == FinanceStatisticsPeriod.THIS_WEEK:
            start = today - timedelta(days=today.weekday())
            end = start + timedelta(days=7)
            previous_start = start - timedelta(days=7)
        elif period == FinanceStatisticsPeriod.THIS_MONTH:
            start = period_start if period_start is not None else today.replace(day=1)
            end = next_month(start)
            previous_start = (start - timedelta(days=1)).replace(day=1)
        elif period == FinanceStatisticsPeriod.THIS_YEAR:
            start = date(today.year, 1, 1)
            end = date(today.year + 1, 1, 1)
            previous_start = date(today.year - 1, 1, 1)
            granularity = FinanceStatisticsGranularity.MONTH
        else:
            days = {
                FinanceStatisticsPeriod.LAST_7_DAYS: 7,
                FinanceStatisticsPeriod.LAST_30_DAYS: 30,
                FinanceStatisticsPeriod.LAST_365_DAYS: 365,
            }[period]
            end = today + timedelta(days=1)
            start = end - timedelta(days=days)
            previous_start = start - timedelta(days=days)
            if period == FinanceStatisticsPeriod.LAST_365_DAYS:
                granularity = FinanceStatisticsGranularity.MONTH
        return (
            cls(
                start=datetime.combine(start, datetime.min.time(), time_zone),
                end=datetime.combine(end, datetime.min.time(), time_zone),
                granularity=granularity,
            ),
            cls(
                start=datetime.combine(previous_start, datetime.min.time(), time_zone),
                end=datetime.combine(start, datetime.min.time(), time_zone),
                granularity=granularity,
            ),
        )

    def contains(self, occurred_at: datetime) -> bool:
        return self.start <= occurred_at < self.end


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceStatisticsHistoryPeriod:
    start: datetime
    end: datetime
    in_progress: bool
    complete: bool

    @classmethod
    def for_window(
        cls,
        period: FinanceStatisticsPeriod,
        window: FinanceStatisticsWindow,
        now: datetime,
    ) -> list[Self]:
        limit = {
            FinanceStatisticsPeriod.TODAY: 14,
            FinanceStatisticsPeriod.THIS_WEEK: 12,
            FinanceStatisticsPeriod.THIS_MONTH: 12,
            FinanceStatisticsPeriod.THIS_YEAR: 5,
            FinanceStatisticsPeriod.LAST_7_DAYS: 12,
            FinanceStatisticsPeriod.LAST_30_DAYS: 12,
            FinanceStatisticsPeriod.LAST_365_DAYS: 5,
        }[period]
        start, end = window.start.date(), window.end.date()
        step = end - start
        zone = window.start.tzinfo
        periods: list[Self] = []
        for _ in range(limit):
            end_at = datetime.combine(end, datetime.min.time(), zone)
            in_progress = now.astimezone(UTC) < end_at.astimezone(UTC)
            periods.append(
                cls(
                    start=datetime.combine(start, datetime.min.time(), zone),
                    end=end_at,
                    in_progress=in_progress,
                    complete=not in_progress,
                ),
            )
            end = start
            if period == FinanceStatisticsPeriod.THIS_MONTH:
                start = (start - timedelta(days=1)).replace(day=1)
            elif period == FinanceStatisticsPeriod.THIS_YEAR:
                start = date(start.year - 1, 1, 1)
            else:
                start -= step
        return periods[::-1]


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceStatisticsShare:
    category_id: str
    category_name: str
    category_period: date
    amount: Amount


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceStatisticsFact:
    currency: FinanceCurrency
    occurred_at: datetime
    kind: FinanceKind
    amount: Amount
    shares: list[FinanceStatisticsShare]

    @classmethod
    def from_posting(
        cls,
        posting: FinancePosting,
        stable_ids: dict[str, str],
        labels: dict[str, FinanceCategoryLabel],
    ) -> Self:
        shares = []
        for snapshot_id, amount in posting.amounts_by_category.items():
            key = stable_ids.get(snapshot_id, "")
            label = labels.get(key)
            shares.append(
                FinanceStatisticsShare(
                    amount=Amount(amount),
                    category_id=key,
                    category_name=label.name if label else "",
                    category_period=label.period if label else posting.period_start,
                ),
            )
        return cls(
            currency=posting.currency,
            occurred_at=posting.occurred_at,
            kind=posting.kind,
            amount=posting.amount,
            shares=shares,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceCategoryLabel:
    snapshot_id: str
    stable_id: str
    name: str
    period: date


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceStatisticsData:
    available_since: date
    postings: list[FinancePosting]
    labels: list[FinanceCategoryLabel]
    month_currencies: dict[date, FinanceCurrency] | None
    time_zone: ZoneInfo

    def for_report(
        self,
        report_start: datetime,
        end: datetime,
        currency: FinanceCurrency | None,
    ) -> FinanceStatisticsSource:
        end_date = end.astimezone(self.time_zone).date()
        latest: dict[str, FinanceCategoryLabel] = {}
        stable_ids: dict[str, str] = {}
        for label in self.labels:
            stable_ids[label.snapshot_id] = label.stable_id
            # Labels arrive chronologically. A shifted posting can predate its saved month.
            if label.period < end_date or label.stable_id not in latest:
                latest[label.stable_id] = label
        report_month = report_start.astimezone(self.time_zone).date().replace(day=1)
        return FinanceStatisticsSource(
            available_since=self.available_since,
            facts=[
                FinanceStatisticsFact.from_posting(posting, stable_ids, latest)
                for posting in self.postings
            ],
            currencies=[currency]
            if currency is not None
            else sorted(
                {
                    value
                    for period, value in (self.month_currencies or {}).items()
                    if period >= report_month
                },
            ),
            month_currencies=self.month_currencies,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceStatisticsSource:
    available_since: date
    facts: list[FinanceStatisticsFact]
    currencies: list[FinanceCurrency]
    month_currencies: dict[date, FinanceCurrency] | None

    def history_coverage(
        self,
        period: FinanceStatisticsHistoryPeriod,
        now: datetime,
        currency: FinanceCurrency,
    ) -> tuple[bool, bool]:
        starts_before_tracking = period.start.date() < self.available_since
        if self.month_currencies is None:
            return True, not starts_before_tracking

        month = max(period.start.date(), self.available_since).replace(day=1)
        end = min(period.end.date(), now.astimezone(period.start.tzinfo).date() + timedelta(days=1))
        matches = []
        while month < end:
            matches.append(self.month_currencies.get(month) == currency)
            month = next_month(month)
        return any(matches), bool(matches) and all(matches) and not starts_before_tracking


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceStatisticsHistoryCategory:
    id: str
    name: str
    amounts: list[Amount | None]


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceStatisticsHistoryBreakdown:
    total_amounts: list[Amount | None]
    categories: list[FinanceStatisticsHistoryCategory]


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceStatisticsHistory:
    periods: list[FinanceStatisticsHistoryPeriod]
    income: FinanceStatisticsHistoryBreakdown
    expense: FinanceStatisticsHistoryBreakdown


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceStatisticsPoint:
    start: datetime
    end: datetime
    amount: Amount


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceStatisticsCategory:
    id: str
    name: str
    amount: Amount
    percentage: Decimal


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceStatisticsBreakdown:
    actual: Amount
    previous: Amount
    change: Amount
    change_percent: Decimal | None
    timeline: list[FinanceStatisticsPoint]
    categories: list[FinanceStatisticsCategory]


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceStatistics:
    budget_rate_effective_on: date | None
    period: FinanceStatisticsPeriod
    currency: FinanceCurrency
    timezone_name: str
    window: FinanceStatisticsWindow
    previous_window: FinanceStatisticsWindow
    available_since: date
    history: FinanceStatisticsHistory
    income: FinanceStatisticsBreakdown
    expense: FinanceStatisticsBreakdown
    net: Amount
    previous_net: Amount
    uncategorized_income: Amount
    uncategorized_expense: Amount
    monthly: FinanceMonth | None


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceTransactionMonthParams(FinanceMonthParams):
    period_start: date | None
    lock: bool
    allow_older: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceStatisticsResult:
    currency: FinanceStatisticsCurrency
    reports: list[FinanceStatistics]


@dataclass(frozen=True, slots=True, kw_only=True)
class FinanceStatisticsComposition:
    params: FinanceStatisticsParams
    month: FinanceMonth
    window: FinanceStatisticsWindow
    previous_window: FinanceStatisticsWindow
    history_periods: list[FinanceStatisticsHistoryPeriod]
    source: FinanceStatisticsSource
    budget_rate: FinanceRateSet | None
