import os
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

from dotenv import load_dotenv

load_dotenv()


@dataclass
class Settings:
    """Application configuration sourced from environment variables."""

    database_url: str
    instagram_username: Optional[str] = None
    instagram_password: Optional[str] = None
    instagram_sessionid: Optional[str] = None
    instagram_proxy: Optional[str] = None
    instagram_settings_path: Optional[str] = None
    instagram_delay_min: Optional[float] = None
    instagram_delay_max: Optional[float] = None
    openai_api_key: Optional[str] = None
    anthropic_api_key: Optional[str] = None
    google_api_key: Optional[str] = None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load settings from the environment (cached)."""

    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL environment variable is required")

    return Settings(
        database_url=database_url,
        instagram_username=os.getenv("INSTAGRAM_USERNAME"),
        instagram_password=os.getenv("INSTAGRAM_PASSWORD"),
        instagram_sessionid=os.getenv("INSTAGRAM_SESSIONID"),
        instagram_proxy=os.getenv("INSTAGRAM_PROXY"),
        instagram_settings_path=os.getenv("INSTAGRAM_SETTINGS_PATH"),
        instagram_delay_min=_parse_float(os.getenv("INSTAGRAM_DELAY_MIN")),
        instagram_delay_max=_parse_float(os.getenv("INSTAGRAM_DELAY_MAX")),
        openai_api_key=os.getenv("OPENAI_API_KEY"),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY"),
        google_api_key=os.getenv("GOOGLE_API_KEY"),
    )


def _parse_float(value: Optional[str]) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except ValueError as exc:  # noqa: BLE001
        raise RuntimeError(f"Invalid float value: {value}") from exc
