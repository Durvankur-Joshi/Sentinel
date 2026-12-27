"""R6 Copied work: artifacts that repeat another artifact or a known reference note.

Text is untrusted data: it is only tokenised and compared, never executed or
followed. Similarity is the Jaccard index of word 5-gram shingles, computed in
integer basis points. Each artifact is compared with every other artifact in
the consented sessions and with a fixed 50-item reference corpus.

Thresholds (spec 6.3): at least 80% is strong (4000 bp), 60% to below 80% is
weak (1500 bp). Strong matches win over weak ones. Evidence refs are the event
ids taking part in the strongest class of match. Boundary: 8000 bp is strong,
6000 bp is weak, 5999 bp is below the weak threshold.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from sentinel.constants import R6_REFERENCE_CORPUS_SIZE
from sentinel.rules.base import (
    RuleContext,
    RuleResult,
    format_bp,
    make_finding,
    make_result,
)
from sentinel.rules.reference_corpus import REFERENCE_ARTIFACTS

RULE_ID = "R6"
SHINGLE_SIZE = 5
STRONG_BP = 8000
WEAK_BP = 6000
STRONG_WEIGHT_BP = 4000
WEAK_WEIGHT_BP = 1500

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)

Shingles = frozenset[tuple[str, ...]]


def shingles(text: str) -> Shingles:
    """Word 5-gram shingles of lower-cased tokens (empty if fewer than 5 words)."""
    tokens = _TOKEN_RE.findall(text.lower())
    if len(tokens) < SHINGLE_SIZE:
        return frozenset()
    return frozenset(
        tuple(tokens[index : index + SHINGLE_SIZE])
        for index in range(len(tokens) - SHINGLE_SIZE + 1)
    )


def jaccard_bp(left: Shingles, right: Shingles) -> int:
    """Jaccard index of two shingle sets in basis points (0 if either is empty)."""
    if not left or not right:
        return 0
    intersection = len(left & right)
    union = len(left) + len(right) - intersection
    return (intersection * 10000) // union


def _corpus_shingles() -> tuple[Shingles, ...]:
    if len(REFERENCE_ARTIFACTS) != R6_REFERENCE_CORPUS_SIZE:
        raise ValueError(
            f"R6 reference corpus must hold exactly {R6_REFERENCE_CORPUS_SIZE} items, "
            f"found {len(REFERENCE_ARTIFACTS)}"
        )
    return tuple(shingles(text) for text in REFERENCE_ARTIFACTS)


_CORPUS: tuple[Shingles, ...] = _corpus_shingles()


def evaluate(context: RuleContext) -> RuleResult:
    artifacts: list[tuple[str, Shingles]] = []
    artifact_events = 0
    for event in context.artifact_events:
        if event.artifact_text is None:
            continue
        artifact_events += 1
        event_shingles = shingles(event.artifact_text)
        if event_shingles:
            artifacts.append((event.event_id, event_shingles))

    strong_ids: set[str] = set()
    weak_ids: set[str] = set()
    strong_pairs = 0
    weak_pairs = 0
    reference_matches = 0
    strong_reference_matches = 0
    max_bp = 0
    pairs_compared = 0

    for index, (id_a, set_a) in enumerate(artifacts):
        for id_b, set_b in artifacts[index + 1 :]:
            pairs_compared += 1
            similarity = jaccard_bp(set_a, set_b)
            if similarity > max_bp:
                max_bp = similarity
            if similarity >= STRONG_BP:
                strong_pairs += 1
                strong_ids.update((id_a, id_b))
            elif similarity >= WEAK_BP:
                weak_pairs += 1
                weak_ids.update((id_a, id_b))
        for reference in _CORPUS:
            similarity = jaccard_bp(set_a, reference)
            if similarity > max_bp:
                max_bp = similarity
            if similarity >= STRONG_BP:
                reference_matches += 1
                strong_reference_matches += 1
                strong_ids.add(id_a)
            elif similarity >= WEAK_BP:
                reference_matches += 1
                weak_ids.add(id_a)

    metrics = {
        "artifact_events": artifact_events,
        "artifacts_compared": len(artifacts),
        "pairs_compared": pairs_compared,
        "strong_pairs": strong_pairs,
        "weak_pairs": weak_pairs,
        "reference_matches": reference_matches,
        "strong_reference_matches": strong_reference_matches,
        "max_jaccard_bp": max_bp,
    }

    if strong_pairs or strong_reference_matches:
        weight = STRONG_WEIGHT_BP
        refs: Iterable[str] = strong_ids
        label = "strong copy"
    elif weak_pairs or reference_matches:
        weight = WEAK_WEIGHT_BP
        refs = weak_ids
        label = "weak similarity"
    else:
        return make_result(RULE_ID, metrics=metrics)

    explanation = (
        f"Copied work ({label}): highest word 5-gram Jaccard is {format_bp(max_bp)} "
        f"(80% strong, 60% weak); {strong_pairs} artifact pair(s) at 80%+, {weak_pairs} "
        f"pair(s) at 60-80%, {reference_matches} match(es) against the 50-item reference "
        f"corpus across {artifact_events} artifact(s)"
    )
    finding = make_finding(RULE_ID, weight, explanation, context.order_refs(refs))
    return make_result(RULE_ID, [finding], metrics)
