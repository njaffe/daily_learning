from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", extra="ignore")

    database_url: str = "postgresql+psycopg://dl:dl@localhost:5433/dl"
    sources_path: Path = PROJECT_ROOT / "config" / "sources.yaml"
    http_contact: str = ""
    http_timeout_seconds: float = 30.0

    @property
    def user_agent(self) -> str:
        contact = f"; {self.http_contact}" if self.http_contact else ""
        return f"daily-learning/0.1 (personal research aggregator{contact})"


@lru_cache
def get_settings() -> Settings:
    return Settings()
