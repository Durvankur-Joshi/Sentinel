"""RingsSource stub: the seam for real Rings logs (spec section 13).

Raises until Rings documentation answers: does Rings sign logs at source,
which raw timestamps exist (for `gap_cv_milli`), which fields hold artifact
content, and is there a session concept?
"""

from __future__ import annotations

from sentinel.sources.base import Batch


class RingsSource:
    """Placeholder adapter; implement LogSource once Rings docs arrive."""

    def fetch_batches(self, user_ref: str) -> list[Batch]:
        raise NotImplementedError(
            "Rings adapter awaits Rings log documentation (spec section 13)"
        )
