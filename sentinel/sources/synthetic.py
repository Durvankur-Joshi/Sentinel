"""SyntheticSource: the prototype LogSource backed by the generator."""

from __future__ import annotations

from sentinel.generator.mock_signer import MockRingsSigner
from sentinel.generator.personas import generate_batch
from sentinel.sources.base import Batch

# [ASSUMPTION] Synthetic personas use obviously fictional names and colleges;
# no real person or institution is represented.
_PROFILES: dict[str, dict[str, str]] = {
    "genuine": {
        "display_name": "Meera Synthetic",
        "college": "Synthetic Institute of Technology, Pune",
    },
    "padded": {
        "display_name": "Rohan Placeholder",
        "college": "Sample State University",
    },
    "scripted_fake": {
        "display_name": "Kabir Template",
        "college": "Model Institute of Technology",
    },
    "genuine_fast_expert": {
        "display_name": "Anaya Synthetic",
        "college": "Synthetic Institute of Technology, Pune",
    },
    "genuine_night_owl": {
        "display_name": "Dev Synthetic",
        "college": "Sample State University",
    },
    "careful_faker": {
        "display_name": "Tara Placeholder",
        "college": "Model Institute of Technology",
    },
    "unverifiable": {
        "display_name": "Nisha Tampered",
        "college": "Sample State University",
    },
}


def synthetic_profile(persona: str) -> dict[str, str]:
    """Fictional display name and college for a persona."""
    if persona not in _PROFILES:
        raise ValueError(f"unknown persona {persona!r}")
    return dict(_PROFILES[persona])


class SyntheticSource:
    """Produces one deterministic, mock-signed batch for a persona and seed."""

    def __init__(self, persona: str, seed: int, signer: MockRingsSigner) -> None:
        if persona not in _PROFILES:
            raise ValueError(f"unknown persona {persona!r}")
        self.persona = persona
        self.seed = seed
        self._signer = signer

    @property
    def user_ref(self) -> str:
        return f"u_demo_{self.persona}"

    def fetch_batches(self, user_ref: str) -> list[Batch]:
        if user_ref != self.user_ref:
            raise ValueError(
                f"source is for {self.user_ref}, not {user_ref}; "
                "create one SyntheticSource per persona"
            )
        return [generate_batch(self.persona, self.seed, self._signer)]
