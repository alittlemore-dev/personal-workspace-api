from dataclasses import replace
from typing import Any

import pytest

from core.finance.enums import FinanceCurrency, FinanceProductUnit, FinanceTaxMode
from core.finance.exceptions import InvalidFinanceDataError
from core.finance.schemas import Amount, FinanceReceipt
from infra.config.constants import constants
from tests.test_cases import TestCase


class TestReceipt(TestCase):
    limits = constants.finance.receipt_limits

    def test_rounds_half_up_and_distributes_discount_after_line_discounts_in_amd(self) -> None:
        row = self.factory.core.finance_receipt_item()
        small = replace(row, quantity="0.375", unit_price="4", amount="2")
        receipt = FinanceReceipt(items=[small, row, small], discount="3", taxes=[])
        receipt.validate(FinanceCurrency.AMD, Amount(4), self.limits)
        assert receipt.paid_amounts(FinanceCurrency.AMD) == [0, 3, 1]

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("unit", "pcs"),
            ("name", "   "),
            ("quantity", ""),
            ("quantity", "0.0000001"),
            ("quantity", "-1.5"),
            ("unit_price", "4.001"),
            ("discount", "7"),
            ("discount", "-1"),
            ("amount", "5.99"),
            ("amount", "NaN"),
        ],
    )
    def test_invalid_receipt_item(self, field: str, value: str) -> None:
        invalid: dict[str, Any] = {field: value}
        item = replace(self.factory.core.finance_receipt_item(), **invalid)
        with pytest.raises(InvalidFinanceDataError):
            item.validate(FinanceCurrency.USD, self.limits)

    def test_unit_or_price_requires_quantity(self) -> None:
        row = replace(self.factory.core.finance_receipt_item(), quantity="")
        for item in (
            replace(row, unit=FinanceProductUnit.UNSPECIFIED),
            replace(row, unit_price=""),
        ):
            with pytest.raises(InvalidFinanceDataError):
                item.validate(FinanceCurrency.USD, self.limits)

    def test_discounts_must_match_amount_exactly(self) -> None:
        receipt = FinanceReceipt(
            items=[self.factory.core.finance_receipt_item()],
            discount="1",
            taxes=[],
        )
        with pytest.raises(InvalidFinanceDataError):
            receipt.validate(FinanceCurrency.USD, Amount("3.99"), self.limits)

    def test_each_added_rate_rounds_half_up_before_allocating_the_combined_total(self) -> None:
        row = self.factory.core.finance_receipt_item()
        tax = self.factory.core.finance_receipt_tax
        receipt = FinanceReceipt(
            items=[row, row],
            discount="0",
            taxes=[tax("5", FinanceTaxMode.PERCENT), tax("5", FinanceTaxMode.PERCENT), tax("1")],
        )
        receipt.validate(FinanceCurrency.AMD, Amount(13), self.limits)
        assert receipt.paid_amounts(FinanceCurrency.AMD) == [7, 6]

    def test_included_rates_share_the_base_remaining_after_fixed_included_taxes(self) -> None:
        tax = self.factory.core.finance_receipt_tax
        rates = [tax("100", FinanceTaxMode.PERCENT, included=True)] * 3
        receipt = FinanceReceipt(
            items=[self.factory.core.finance_receipt_item()],
            discount="0",
            taxes=[tax("4", included=True), *rates],
        )
        # Each rate accounts for 1/4 of the remaining unit and rounds to zero.
        receipt.validate(FinanceCurrency.AMD, Amount(5), self.limits)
        assert receipt.paid_amounts(FinanceCurrency.AMD) == [5]
        # With two remaining units, three half-unit shares each round up to one.
        with pytest.raises(InvalidFinanceDataError):
            replace(receipt, taxes=[tax("3", included=True), *rates]).validate(
                FinanceCurrency.AMD,
                Amount(5),
                self.limits,
            )

    def test_taxes_require_a_positive_base_and_valid_included_total(self) -> None:
        tax = self.factory.core.finance_receipt_tax
        receipt = FinanceReceipt(
            items=[self.factory.core.finance_receipt_item()],
            discount="5",
            taxes=[tax("1")],
        )
        with pytest.raises(InvalidFinanceDataError):
            receipt.validate(FinanceCurrency.USD, Amount(1), self.limits)
        with pytest.raises(InvalidFinanceDataError):
            replace(receipt, discount="4", taxes=[tax("1.01", included=True)]).validate(
                FinanceCurrency.USD,
                Amount(1),
                self.limits,
            )
        with pytest.raises(InvalidFinanceDataError):
            replace(receipt, discount="4", taxes=[tax("1")] * 21).validate(
                FinanceCurrency.USD,
                Amount(22),
                self.limits,
            )

    @pytest.mark.parametrize(
        ("mode", "value"),
        [
            (FinanceTaxMode.MONEY, "0"),
            (FinanceTaxMode.MONEY, "-1"),
            (FinanceTaxMode.MONEY, "0.001"),
            (FinanceTaxMode.PERCENT, "0.0000"),
            (FinanceTaxMode.PERCENT, "100.0001"),
            (FinanceTaxMode.PERCENT, "0.00001"),
            (FinanceTaxMode.PERCENT, "NaN"),
            (FinanceTaxMode.PERCENT, "1e-2"),
        ],
    )
    def test_invalid_tax_value(self, mode: FinanceTaxMode, value: str) -> None:
        with pytest.raises(InvalidFinanceDataError):
            self.factory.core.finance_receipt_tax(value, mode).validate(
                FinanceCurrency.USD,
                self.limits,
            )
