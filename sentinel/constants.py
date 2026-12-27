"""Shared protocol constants (spec sections 6.3, 7.1 and 8).

Kept in one place so the generator and the rule engine (D2) cannot drift.
"""

from __future__ import annotations

from sentinel.crypto import b64u, sha256

SCHEMA_RECORD = "sentinel/1"
ISSUER_NAME = "sentinel-demo"
RINGS_SIM_KID = "rings-sim-1"

# R2 "impossible duration" minimums in seconds by difficulty (spec 6.3, [TUNE]).
DIFFICULTY_MIN_SECONDS: dict[int, int] = {1: 30, 2: 90, 3: 240, 4: 600, 5: 1200}

# [ASSUMPTION] The first event of a batch chains from sha256 of the empty string,
# so a removed first event breaks the chain just like a removed middle event.
GENESIS_PREV_HASH = b64u(sha256(b""))
