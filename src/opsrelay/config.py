"""Application configuration loaded via Pydantic Settings."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Centralized configuration for OpsRelay."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Provider settings
    llm_provider: Literal["gemini", "azure_openai", "openai", "mock"] = Field(
        default="mock",
        validation_alias="LLM_PROVIDER",
    )
    llm_model: str = Field(
        default="gemini-3.5-flash-lite",
        validation_alias="LLM_MODEL",
    )
    embedding_model: str = Field(
        default="models/text-embedding-004",
        validation_alias="EMBEDDING_MODEL",
    )

    # Gemini
    gemini_api_key: str = Field(default="", validation_alias="GEMINI_API_KEY")

    # OpenAI
    openai_api_key: str = Field(default="", validation_alias="OPENAI_API_KEY")
    openai_model: str = Field(default="gpt-4o-mini", validation_alias="OPENAI_MODEL")
    openai_embedding_model: str = Field(
        default="text-embedding-3-small",
        validation_alias="OPENAI_EMBEDDING_MODEL",
    )

    # Azure OpenAI
    azure_openai_endpoint: str = Field(default="", validation_alias="AZURE_OPENAI_ENDPOINT")
    azure_openai_api_key: str = Field(default="", validation_alias="AZURE_OPENAI_API_KEY")
    azure_openai_deployment: str = Field(default="", validation_alias="AZURE_OPENAI_DEPLOYMENT")
    azure_openai_api_version: str = Field(
        default="2024-08-01-preview",
        validation_alias="AZURE_OPENAI_API_VERSION",
    )
    azure_openai_embedding_deployment: str = Field(
        default="",
        validation_alias="AZURE_OPENAI_EMBEDDING_DEPLOYMENT",
    )

    # Persistence & RAG paths
    db_path: Path = Field(default=Path("./data/opsrelay.db"), validation_alias="OPSRELAY_DB_PATH")
    checkpoint_db_path: Path = Field(
        default=Path("./data/checkpoints.db"),
        validation_alias="OPSRELAY_CHECKPOINT_DB_PATH",
    )
    chroma_dir: Path = Field(
        default=Path("./data/chroma_db"),
        validation_alias="OPSRELAY_CHROMA_DIR",
    )
    policies_dir: Path = Field(
        default=Path("./data/seed/policies"),
        validation_alias="OPSRELAY_POLICIES_DIR",
    )

    # API / UI / Logging
    api_url: str = Field(default="http://localhost:8000", validation_alias="OPSRELAY_API_URL")
    log_level: str = Field(default="INFO", validation_alias="OPSRELAY_LOG_LEVEL")
    max_revisions: int = Field(default=2, validation_alias="OPSRELAY_MAX_REVISIONS")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()


def reset_settings_cache() -> None:
    """Clear the cached Settings instance (useful in tests)."""
    get_settings.cache_clear()
