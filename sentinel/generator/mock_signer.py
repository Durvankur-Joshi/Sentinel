"""Mock Rings log-source signer (spec sections 7.1 and 8.4).

The real Rings source is not documented yet, so the prototype simulates a
source that signs each batch with ES256 over the canonical JSON of the batch
minus its `signature` field. [ASSUMPTION] `signer_kid` is the fixed source
identifier "rings-sim-1"; the verifier trusts the key configured in
`keys/rings_sim_p256.pem` rather than looking the kid up.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

from cryptography.hazmat.primitives.asymmetric import ec

from sentinel.canon import canon
from sentinel.constants import RINGS_SIM_KID
from sentinel.crypto import sign_es256
from sentinel.keys import load_private_key


class MockRingsSigner:
    """Signs synthetic log batches as the simulated Rings source."""

    def __init__(self, private_key: ec.EllipticCurvePrivateKey) -> None:
        self._private_key = private_key

    @classmethod
    def from_key_file(cls, path: str | os.PathLike[str]) -> MockRingsSigner:
        """Load the mock signer key from `keys/rings_sim_p256.pem`."""
        return cls(load_private_key(path))

    @property
    def kid(self) -> str:
        return RINGS_SIM_KID

    @property
    def public_key(self) -> ec.EllipticCurvePublicKey:
        return self._private_key.public_key()

    def sign_batch(self, unsigned_batch: Mapping[str, Any]) -> str:
        """ES256 signature over canon(batch minus signature), as raw r||s base64url."""
        unsigned = {key: value for key, value in unsigned_batch.items() if key != "signature"}
        return sign_es256(self._private_key, canon(unsigned))
