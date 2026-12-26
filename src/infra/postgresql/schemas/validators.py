def read_legacy_receipt(value: object) -> object:
    if isinstance(value, dict) and "taxes" not in value:
        return {**value, "taxes": []}
    return value


def read_legacy_transaction_snapshot(value: object) -> object:
    if isinstance(value, dict) and "receipt" not in value:
        return {**value, "receipt": None}
    return value
