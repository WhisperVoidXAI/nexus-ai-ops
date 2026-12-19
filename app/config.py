"""Runtime settings, read once from the environment (.env supported)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    llm_api_key: str
    llm_base_url: str | None
    llm_model: str
    llm_reasoning_effort: str | None
    db_path: Path
    knowledge_dir: Path
    max_agent_steps: int
    sql_row_limit: int


def load_settings() -> Settings:
    return Settings(
        llm_api_key=os.getenv("LLM_API_KEY", ""),
        # Any OpenAI-compatible endpoint: Gemini, Groq, OpenAI, DeepSeek, Ollama...
        llm_base_url=os.getenv(
            "LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/"
        )
        or None,
        llm_model=os.getenv("LLM_MODEL", "gemini-3.1-flash-lite"),
        # low/medium/high for reasoning models; empty = provider default
        llm_reasoning_effort=os.getenv("LLM_REASONING_EFFORT", "low") or None,
        db_path=Path(os.getenv("NEXUS_DB_PATH", ROOT / "data" / "nexus.db")),
        knowledge_dir=Path(os.getenv("NEXUS_KNOWLEDGE_DIR", ROOT / "knowledge")),
        max_agent_steps=int(os.getenv("MAX_AGENT_STEPS", "8")),
        sql_row_limit=int(os.getenv("SQL_ROW_LIMIT", "50")),
    )
