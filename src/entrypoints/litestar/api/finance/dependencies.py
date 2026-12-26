from datetime import date, datetime
from typing import Annotated

from backend_sdk import Principal
from backend_sdk.integrations.litestar import AuthContext
from dishka import FromDishka
from dishka.integrations.litestar import inject
from litestar import Request
from litestar.datastructures import State
from litestar.di import NamedDependency

from core.account_time_zone.clients import AccountTimeZoneReader
from core.finance.enums import (
    FinanceStatisticsCurrency,
    FinanceStatisticsPeriod,
)
from core.finance.exceptions import InvalidFinanceDataError
from core.finance.schemas import (
    Amount,
    ChangeFinanceCurrencyParams,
    CreateFinanceCategoryParams,
    CreateFinanceTransactionParams,
    DeleteFinanceCategoryParams,
    EnsureFinanceMonthParams,
    EnsureHistoricalFinanceMonthParams,
    FinanceActor,
    FinanceCategoryName,
    FinanceHistoricalMonthParams,
    FinanceMonthParams,
    FinanceProductSearchTerm,
    FinanceStatisticsParams,
    FinanceTransactionRevisionsParams,
    HistoricalFinanceRevisionsParams,
    ListFinanceTransactionsParams,
    ListHistoricalFinanceTransactionsParams,
    SearchFinanceProductsParams,
    SetFinanceCategoryArchivedParams,
    SetFinanceTransactionDeletedParams,
    UpdateFinanceCategoryParams,
    UpdateFinanceTransactionParams,
    UpdateOpeningBalanceParams,
)
from entrypoints.litestar.api.finance.schemas import (
    CreateFinanceCategoryRequest,
    EnsureFinanceMonthRequest,
    FinanceMonthCurrencyRequest,
    FinanceTransactionRequest,
    FinanceTransactionUpdateRequest,
    FinanceVersionRequest,
    OpeningBalanceRequest,
    UpdateFinanceCategoryRequest,
)
from entrypoints.litestar.api.parameters import (
    FinanceCategoryIdPath,
    FinanceCurrencyQuery,
    FinanceIncludeDeletedQuery,
    FinanceMonthPath,
    FinancePeriodQuery,
    FinanceProductQuery,
    FinanceStatisticsMonthQuery,
    FinanceStatisticsYearQuery,
    FinanceTransactionIdPath,
    FinanceVersionQuery,
    FinanceYearPath,
    api_json_body,
)
from infra.config.constants import constants


@inject
async def provide_finance_context(
    request: Request[Principal, AuthContext, State],
    current_datetime: FromDishka[datetime],
) -> FinanceMonthParams:
    return FinanceMonthParams(owner_username=request.user.username, now=current_datetime)


@inject
async def provide_ensure_month_params(
    data: Annotated[
        EnsureFinanceMonthRequest,
        api_json_body(
            title="Initialize finance month",
            description=("Language for the initial month currency and category names."),
            examples=({"language": "en"},),
        ),
    ],
    month_context: NamedDependency[FinanceMonthParams],
    time_zone_reader: FromDishka[AccountTimeZoneReader],
) -> EnsureFinanceMonthParams:
    return EnsureFinanceMonthParams(
        owner_username=month_context.owner_username,
        now=month_context.now,
        time_zone=await time_zone_reader.get_time_zone(owner_username=month_context.owner_username),
        language=data.language,
    )


def provide_opening_balance_params(
    data: Annotated[
        OpeningBalanceRequest,
        api_json_body(
            title="Opening balance replacement",
            description=("New opening balance in the month currency."),
            examples=({"amount": "20000.00"},),
        ),
    ],
    month_context: NamedDependency[FinanceMonthParams],
) -> UpdateOpeningBalanceParams:
    return UpdateOpeningBalanceParams(
        owner_username=month_context.owner_username,
        now=month_context.now,
        amount=Amount(data.amount),
    )


def provide_currency_change_params(
    data: Annotated[
        FinanceMonthCurrencyRequest,
        api_json_body(
            title="Month currency change",
            description=("Supported currency to use for this finance month."),
            examples=({"currency": "RUB"},),
        ),
    ],
    month_context: NamedDependency[FinanceMonthParams],
) -> ChangeFinanceCurrencyParams:
    return ChangeFinanceCurrencyParams(
        owner_username=month_context.owner_username,
        now=month_context.now,
        currency=data.currency,
    )


def provide_create_category_params(
    data: Annotated[
        CreateFinanceCategoryRequest,
        api_json_body(
            title="Create finance category",
            description=("Income or expense category with an optional plan."),
            examples=({"kind": "expense", "name": "Groceries", "plannedAmount": "15000.00"},),
        ),
    ],
    month_context: NamedDependency[FinanceMonthParams],
) -> CreateFinanceCategoryParams:
    return CreateFinanceCategoryParams(
        owner_username=month_context.owner_username,
        now=month_context.now,
        kind=data.kind,
        name=FinanceCategoryName(data.name),
        planned_amount=Amount(data.planned_amount) if data.planned_amount is not None else None,
    )


def provide_update_category_params(
    category_id: FinanceCategoryIdPath,
    data: Annotated[
        UpdateFinanceCategoryRequest,
        api_json_body(
            title="Replace finance category",
            description=("Complete editable category fields, including its display position."),
            examples=({"name": "Groceries", "plannedAmount": "15000.00", "position": 0},),
        ),
    ],
    month_context: NamedDependency[FinanceMonthParams],
) -> UpdateFinanceCategoryParams:
    return UpdateFinanceCategoryParams(
        owner_username=month_context.owner_username,
        now=month_context.now,
        category_id=category_id,
        name=FinanceCategoryName(data.name),
        planned_amount=Amount(data.planned_amount) if data.planned_amount is not None else None,
        position=data.position,
    )


def provide_archive_category_params(
    category_id: FinanceCategoryIdPath,
    month_context: NamedDependency[FinanceMonthParams],
) -> SetFinanceCategoryArchivedParams:
    return SetFinanceCategoryArchivedParams(
        owner_username=month_context.owner_username,
        now=month_context.now,
        category_id=category_id,
        archived=True,
    )


def provide_restore_category_params(
    category_id: FinanceCategoryIdPath,
    month_context: NamedDependency[FinanceMonthParams],
) -> SetFinanceCategoryArchivedParams:
    return SetFinanceCategoryArchivedParams(
        owner_username=month_context.owner_username,
        now=month_context.now,
        category_id=category_id,
        archived=False,
    )


def provide_delete_category_params(
    category_id: FinanceCategoryIdPath,
    month_context: NamedDependency[FinanceMonthParams],
) -> DeleteFinanceCategoryParams:
    return DeleteFinanceCategoryParams(
        owner_username=month_context.owner_username,
        now=month_context.now,
        category_id=category_id,
    )


def provide_list_transactions_params(
    include_deleted: FinanceIncludeDeletedQuery,
    month_context: NamedDependency[FinanceMonthParams],
) -> ListFinanceTransactionsParams:
    return ListFinanceTransactionsParams(
        owner_username=month_context.owner_username,
        now=month_context.now,
        include_deleted=include_deleted,
    )


def provide_create_transaction_params(
    data: Annotated[
        FinanceTransactionRequest,
        api_json_body(
            title="Create finance transaction",
            description=(
                "Positive amount, supported currency, category in this month, and "
                "occurrence timestamp."
            ),
            examples=(
                {
                    "categoryId": "4e92d4de561f4bc7a3eed227868952db",
                    "amount": "1250.50",
                    "currency": "RUB",
                    "occurredAt": "2026-10-18T09:00:00Z",
                    "description": "Weekly groceries",
                },
            ),
        ),
    ],
    month_context: NamedDependency[FinanceMonthParams],
) -> CreateFinanceTransactionParams:
    return CreateFinanceTransactionParams(
        period_start=None,
        owner_username=month_context.owner_username,
        now=month_context.now,
        draft=data.to_domain_schema(),
        actor=FinanceActor.web(month_context.owner_username),
    )


def provide_update_transaction_params(
    transaction_id: FinanceTransactionIdPath,
    data: Annotated[
        FinanceTransactionUpdateRequest,
        api_json_body(
            title="Replace finance transaction",
            description=(
                "Complete transaction fields and the latest optimistic concurrency version."
            ),
            examples=(
                {
                    "categoryId": "4e92d4de561f4bc7a3eed227868952db",
                    "amount": "1300.00",
                    "currency": "RUB",
                    "occurredAt": "2026-10-18T09:00:00Z",
                    "description": "Corrected grocery receipt",
                    "version": 2,
                },
            ),
        ),
    ],
    month_context: NamedDependency[FinanceMonthParams],
) -> UpdateFinanceTransactionParams:
    return UpdateFinanceTransactionParams(
        period_start=None,
        owner_username=month_context.owner_username,
        now=month_context.now,
        transaction_id=transaction_id,
        draft=data.to_domain_schema(),
        version=data.root.version,
    )


def provide_delete_transaction_params(
    transaction_id: FinanceTransactionIdPath,
    version: FinanceVersionQuery,
    month_context: NamedDependency[FinanceMonthParams],
) -> SetFinanceTransactionDeletedParams:
    return SetFinanceTransactionDeletedParams(
        period_start=None,
        owner_username=month_context.owner_username,
        now=month_context.now,
        transaction_id=transaction_id,
        version=version,
        deleted=True,
    )


def provide_restore_transaction_params(
    transaction_id: FinanceTransactionIdPath,
    data: Annotated[
        FinanceVersionRequest,
        api_json_body(
            title="Transaction version",
            description=(
                "Latest version returned for this transaction; stale versions produce HTTP 409."
            ),
            examples=({"version": 2},),
        ),
    ],
    month_context: NamedDependency[FinanceMonthParams],
) -> SetFinanceTransactionDeletedParams:
    return SetFinanceTransactionDeletedParams(
        period_start=None,
        owner_username=month_context.owner_username,
        now=month_context.now,
        transaction_id=transaction_id,
        version=data.version,
        deleted=False,
    )


def provide_transaction_revisions_params(
    transaction_id: FinanceTransactionIdPath,
    month_context: NamedDependency[FinanceMonthParams],
) -> FinanceTransactionRevisionsParams:
    return FinanceTransactionRevisionsParams(
        owner_username=month_context.owner_username,
        now=month_context.now,
        transaction_id=transaction_id,
    )


def provide_historical_context(
    year: FinanceYearPath,
    month: FinanceMonthPath,
    month_context: NamedDependency[FinanceMonthParams],
) -> FinanceHistoricalMonthParams:
    try:
        period_start = date(year, month, 1)
    except ValueError as error:
        raise InvalidFinanceDataError from error
    return FinanceHistoricalMonthParams(
        owner_username=month_context.owner_username,
        now=month_context.now,
        period_start=period_start,
    )


def provide_ensure_historical_month_params(
    data: Annotated[
        FinanceMonthCurrencyRequest,
        api_json_body(
            title="Initialize a past finance month",
            description="Currency for the new historical month.",
            examples=({"currency": "RUB"},),
        ),
    ],
    historical_context: NamedDependency[FinanceHistoricalMonthParams],
) -> EnsureHistoricalFinanceMonthParams:
    return EnsureHistoricalFinanceMonthParams(
        owner_username=historical_context.owner_username,
        now=historical_context.now,
        period_start=historical_context.period_start,
        currency=data.currency,
    )


def provide_historical_transactions_params(
    historical_context: NamedDependency[FinanceHistoricalMonthParams],
    include_deleted: FinanceIncludeDeletedQuery,
) -> ListHistoricalFinanceTransactionsParams:
    return ListHistoricalFinanceTransactionsParams(
        owner_username=historical_context.owner_username,
        now=historical_context.now,
        period_start=historical_context.period_start,
        include_deleted=include_deleted,
    )


def provide_historical_revisions_params(
    historical_context: NamedDependency[FinanceHistoricalMonthParams],
    transaction_id: FinanceTransactionIdPath,
) -> HistoricalFinanceRevisionsParams:
    return HistoricalFinanceRevisionsParams(
        owner_username=historical_context.owner_username,
        now=historical_context.now,
        period_start=historical_context.period_start,
        transaction_id=transaction_id,
    )


def provide_statistics_params(
    period: FinancePeriodQuery,
    currency: FinanceCurrencyQuery,
    month_context: NamedDependency[FinanceMonthParams],
    year: FinanceStatisticsYearQuery = None,
    month: FinanceStatisticsMonthQuery = None,
) -> FinanceStatisticsParams:
    if (year is None) != (month is None) or (
        year is not None and period != FinanceStatisticsPeriod.THIS_MONTH
    ):
        raise InvalidFinanceDataError
    try:
        selected = FinanceStatisticsCurrency(currency)
        period_start = date(year, month, 1) if year is not None and month is not None else None
    except ValueError as error:
        raise InvalidFinanceDataError from error
    return FinanceStatisticsParams(
        owner_username=month_context.owner_username,
        now=month_context.now,
        period=period,
        currency=selected,
        period_start=period_start,
    )


def provide_historical_create_transaction_params(
    data: Annotated[
        FinanceTransactionRequest,
        api_json_body(
            title="Create finance transaction",
            description=(
                "Positive amount, supported currency, category in this month, and "
                "occurrence timestamp."
            ),
            examples=(
                {
                    "categoryId": "4e92d4de561f4bc7a3eed227868952db",
                    "amount": "1250.50",
                    "currency": "RUB",
                    "occurredAt": "2026-10-18T09:00:00Z",
                    "description": "Weekly groceries",
                },
            ),
        ),
    ],
    historical_context: NamedDependency[FinanceHistoricalMonthParams],
) -> CreateFinanceTransactionParams:
    return CreateFinanceTransactionParams(
        period_start=historical_context.period_start,
        owner_username=historical_context.owner_username,
        now=historical_context.now,
        draft=data.to_domain_schema(),
        actor=FinanceActor.web(historical_context.owner_username),
    )


def provide_historical_update_transaction_params(
    transaction_id: FinanceTransactionIdPath,
    data: Annotated[
        FinanceTransactionUpdateRequest,
        api_json_body(
            title="Replace finance transaction",
            description=(
                "Complete transaction fields and the latest optimistic concurrency version."
            ),
            examples=(
                {
                    "categoryId": "4e92d4de561f4bc7a3eed227868952db",
                    "amount": "1300.00",
                    "currency": "RUB",
                    "occurredAt": "2026-10-18T09:00:00Z",
                    "description": "Corrected grocery receipt",
                    "version": 2,
                },
            ),
        ),
    ],
    historical_context: NamedDependency[FinanceHistoricalMonthParams],
) -> UpdateFinanceTransactionParams:
    return UpdateFinanceTransactionParams(
        period_start=historical_context.period_start,
        owner_username=historical_context.owner_username,
        now=historical_context.now,
        transaction_id=transaction_id,
        draft=data.to_domain_schema(),
        version=data.root.version,
    )


def provide_historical_delete_transaction_params(
    transaction_id: FinanceTransactionIdPath,
    version: FinanceVersionQuery,
    historical_context: NamedDependency[FinanceHistoricalMonthParams],
) -> SetFinanceTransactionDeletedParams:
    return SetFinanceTransactionDeletedParams(
        period_start=historical_context.period_start,
        owner_username=historical_context.owner_username,
        now=historical_context.now,
        transaction_id=transaction_id,
        version=version,
        deleted=True,
    )


def provide_historical_restore_transaction_params(
    transaction_id: FinanceTransactionIdPath,
    data: Annotated[
        FinanceVersionRequest,
        api_json_body(
            title="Transaction version",
            description=(
                "Latest version returned for this transaction; stale versions produce HTTP 409."
            ),
            examples=({"version": 2},),
        ),
    ],
    historical_context: NamedDependency[FinanceHistoricalMonthParams],
) -> SetFinanceTransactionDeletedParams:
    return SetFinanceTransactionDeletedParams(
        period_start=historical_context.period_start,
        owner_username=historical_context.owner_username,
        now=historical_context.now,
        transaction_id=transaction_id,
        version=data.version,
        deleted=False,
    )


def provide_product_search(
    request: Request[Principal, AuthContext, State],
    search: FinanceProductQuery,
) -> SearchFinanceProductsParams:
    return SearchFinanceProductsParams(
        owner_username=request.user.username,
        query=FinanceProductSearchTerm(search),
        limit=constants.finance.product_search_limit,
    )
