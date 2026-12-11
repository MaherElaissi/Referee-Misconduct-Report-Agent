"""Runtime settings, read from environment variables or `.env`."""

from pathlib import Path
from typing import Annotated

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", env_file_encoding="utf-8", extra="ignore")

    telegram_bot_token: SecretStr | None = None
    allowed_telegram_user_ids: Annotated[list[int], NoDecode] = Field(default_factory=list)
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.8-flash"
    gemini_fallback_models: Annotated[list[str], NoDecode] = ["gemini-3.6-flash", "gemini-3.5-flash-lite"]
    anthropic_api_key: SecretStr | None = None
    gmail_credentials_file: Path = PROJECT_ROOT / "secrets" / "credentials.json"
    gmail_token_file: Path = PROJECT_ROOT / "secrets" / "token.json"
    data_dir: Path = Path("./data")
    leagues_file: Path = PROJECT_ROOT / "config" / "leagues.yaml"
    forms_dir: Path = PROJECT_ROOT / "forms"

    @field_validator("allowed_telegram_user_ids", mode="before")
    @classmethod
    def _split_ids(cls, value: object) -> object:
        """Accept a comma-separated string such as "123, 456"."""
        if isinstance(value, str):
            return [int(part) for part in value.split(",") if part.strip()]
        return value

    @field_validator("gemini_fallback_models", mode="before")
    @classmethod
    def _split_models(cls, value: object) -> object:
        """Accept a comma-separated string, tried in order. Empty means no fallback."""
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value


def get_settings() -> Settings:
    return Settings()
