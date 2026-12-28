from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass


@dataclass(slots=True, kw_only=True)
class DatabaseTransactionState:
    rollback_required: bool

    @contextmanager
    def rollback_on_error(self) -> Iterator[None]:
        # Litestar can convert an exception to a response before the request container closes.
        try:
            yield
        except BaseException:
            self.rollback_required = True
            raise
