"""Synthetic log generator package (personas, artifacts, mock Rings signer)."""

from sentinel.generator.mock_signer import MockRingsSigner
from sentinel.generator.personas import (
    PERSONAS,
    chain_events,
    chain_tip_of,
    generate_batch,
)

__all__ = [
    "PERSONAS",
    "MockRingsSigner",
    "chain_events",
    "chain_tip_of",
    "generate_batch",
]
