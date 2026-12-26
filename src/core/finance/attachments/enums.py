from enum import StrEnum


class FinanceOperationKind(StrEnum):
    TRANSACTION = "transaction"
    MOVEMENT = "movement"
