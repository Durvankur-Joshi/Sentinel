"""Runtime configuration loaded from environment / `.env` (SENTINEL_* names).

[ASSUMPTION] The model ids default to the spec's recommended values so the
prototype runs before `.env` is filled in. Real calls still require
GEMINI_API_KEY; tests never call the network. Model ids are never hard-coded
in call sites: every component reads them from Settings.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ISSUER_KEY_FILE = "issuer_p256.pem"
RINGS_SIM_KEY_FILE = "rings_sim_p256.pem"
HOLDER_KEY_FILE = "holder_p256.pem"


class Settings(BaseSettings):
    """Typed view of the SENTINEL_* environment (see `.env.example`)."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # LLM (used from D5 onward; ids come from config, never from code).
    gemini_api_key: str = ""
    sentinel_model: str = "gemini-3.7-flash"
    sentinel_model_fallback: str = "gemini-3.5-flash"

    # Storage and keys.
    sentinel_db: str = "data/sentinel.db"
    sentinel_keys_dir: str = "keys"

    # Validation / Evidence Agent.
    agent_max_calls: int = 8
    # [ASSUMPTION] the spec asks for a token ceiling without a value; this
    # counts an estimated 4 characters per token over the agent's messages.
    agent_token_ceiling: int = 30000
    rules_version: str = "2026.12-a"

    # Issuer identity (spec 7.2).
    issuer: str = "sentinel-demo"

    # Demo-only endpoints and buttons (improvement spec section 4).
    sentinel_demo_mode: bool = False

    # Web3 (Sepolia testnet only; see spec section 9).
    chain_id: int = 11155111
    chain_name: str = "Sepolia"
    sepolia_rpc_url: str = ""
    registry_address: str = ""
    explorer_url: str = "https://sepolia.etherscan.io"
    deployer_private_key: str = ""

    @property
    def db_path(self) -> Path:
        return Path(self.sentinel_db)

    @property
    def keys_dir(self) -> Path:
        return Path(self.sentinel_keys_dir)

    @property
    def issuer_key_path(self) -> Path:
        return self.keys_dir / ISSUER_KEY_FILE

    @property
    def rings_sim_key_path(self) -> Path:
        return self.keys_dir / RINGS_SIM_KEY_FILE

    @property
    def holder_key_path(self) -> Path:
        return self.keys_dir / HOLDER_KEY_FILE


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings instance (cached)."""
    return Settings()
