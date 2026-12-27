"""Canonical JSON shared byte-for-byte with the browser (spec section 8.1).

Rules: UTF-8, object keys sorted, no whitespace, no floats, ASCII-only keys.
The browser twin lives in `sentinel/web/canon.js` (added with the static pages)
and is cross-checked against `tests/vectors/canon_vectors.json` in Node.
"""

from __future__ import annotations

import json
from typing import Any


class CanonError(ValueError):
    """Raised when a value cannot be represented in canonical JSON."""


def _check(value: Any) -> None:
    """Reject anything that would hash differently in Python and browser JS."""
    if value is None or isinstance(value, (bool, str)):
        return
    if isinstance(value, int):
        return
    if isinstance(value, float):
        raise CanonError("floats are not allowed in canonical JSON")
    if isinstance(value, (list, tuple)):
        for item in value:
            _check(item)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise CanonError(f"object keys must be strings, got {type(key).__name__}")
            if not key.isascii():
                raise CanonError(f"object keys must be ASCII, got {key!r}")
            _check(item)
        return
    raise CanonError(f"unsupported type in canonical JSON: {type(value).__name__}")


def canon(obj: Any) -> bytes:
    """Return the canonical JSON bytes for `obj` (UTF-8, sorted keys, compact)."""
    _check(obj)
    text = json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return text.encode("utf-8")
