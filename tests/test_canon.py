"""Canonical JSON tests against the shared Python/Node vectors (spec section 8.1)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from sentinel.canon import CanonError, canon

VECTOR_FILE = Path(__file__).parent / "vectors" / "canon_vectors.json"
VECTORS: list[dict[str, Any]] = json.loads(VECTOR_FILE.read_text(encoding="utf-8"))["vectors"]


@pytest.mark.parametrize("vector", VECTORS, ids=lambda vector: vector["name"])
def test_shared_vectors(vector: dict[str, Any]) -> None:
    assert canon(vector["input"]).hex() == vector["expected_hex"]


def test_vectors_cover_hindi_and_nesting() -> None:
    names = {vector["name"] for vector in VECTORS}
    assert "hindi_text" in names
    assert "nested_objects" in names
    assert "deep_nesting" in names
    hindi = next(vector for vector in VECTORS if vector["name"] == "hindi_text")
    raw = bytes.fromhex(hindi["expected_hex"])
    assert "नमस्ते".encode() in raw
    assert b"\\u" not in raw


def test_compact_sorted_no_whitespace() -> None:
    assert canon({"b": 1, "a": [True, None, "x"]}) == b'{"a":[true,null,"x"],"b":1}'


def test_hindi_is_raw_utf8_not_escaped() -> None:
    output = canon({"greeting": "नमस्ते"})
    assert "नमस्ते".encode() in output
    assert b"\\u" not in output


@pytest.mark.parametrize(
    "bad",
    [1.5, 0.0, -2.25, {"x": 1.0}, [1, 2.5], {"a": [{"b": 3.0}]}, float("nan"), float("inf")],
)
def test_floats_rejected(bad: Any) -> None:
    with pytest.raises(CanonError):
        canon(bad)


@pytest.mark.parametrize("bad", [{1: "a"}, {None: "a"}, {"ключ": 1}, {"é": 1}, {"नमस्ते": 1}])
def test_bad_keys_rejected(bad: dict[Any, Any]) -> None:
    with pytest.raises(CanonError):
        canon(bad)


@pytest.mark.parametrize("bad", [{"x": {1, 2}}, {"x": b"bytes"}, {"x": object()}, {1, 2}])
def test_unsupported_types_rejected(bad: Any) -> None:
    with pytest.raises(CanonError):
        canon(bad)


def test_canon_is_deterministic_regardless_of_insertion_order() -> None:
    first = {"z": 1, "a": {"y": 2, "b": [3, 4]}}
    second = {"a": {"b": [3, 4], "y": 2}, "z": 1}
    assert canon(first) == canon(second)
