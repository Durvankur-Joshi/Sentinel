"""LogSource protocol and the batch type shared by every source."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

# One signed batch as defined in spec section 7.1 (plain JSON-compatible dict).
Batch = dict[str, Any]


@runtime_checkable
class LogSource(Protocol):
    """A source of signed, hash-chained log batches for one worker."""

    def fetch_batches(self, user_ref: str) -> list[Batch]:
        """Return the signed batches belonging to `user_ref`."""
        ...
