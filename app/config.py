"""Runtime configuration for OpsRecall.

Loads defaults from `.env` and allows live updates from the web UI settings drawer
so engineers can connect Hindsight Cloud / self-hosted Hindsight and Groq without
restarting the server.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


@dataclass
class Settings:
    hindsight_api_key: str = ""
    hindsight_base_url: str = "https://api.hindsight.vectorize.io"
    hindsight_bank_id: str = "opsrecall-prod-sre"
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    host: str = "127.0.0.1"
    port: int = 8000
    local_store_path: Path = BASE_DIR / ".opsrecall_local_memory.json"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            hindsight_api_key=os.getenv("HINDSIGHT_API_KEY", "").strip(),
            hindsight_base_url=os.getenv(
                "HINDSIGHT_BASE_URL", "https://api.hindsight.vectorize.io"
            ).strip(),
            hindsight_bank_id=os.getenv(
                "HINDSIGHT_BANK_ID", "opsrecall-prod-sre"
            ).strip(),
            groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
            groq_model=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip(),
            host=os.getenv("HOST", "127.0.0.1").strip(),
            port=int(os.getenv("PORT", "8000")),
        )

    @property
    def hindsight_mode(self) -> str:
        """Returns whether we are targeting Hindsight Cloud, Self-Hosted, or Local Fallback."""
        if self.hindsight_api_key:
            return "hindsight_cloud"
        if self.hindsight_base_url and (
            "localhost" in self.hindsight_base_url
            or "127.0.0.1" in self.hindsight_base_url
        ):
            return "hindsight_self_hosted"
        return "local_fallback"

    @property
    def llm_mode(self) -> str:
        return "groq_live" if self.groq_api_key else "local_simulator"


settings = Settings.from_env()
