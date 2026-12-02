"""App settings, loaded from environment variables (or a .env file).

Use get_settings() anywhere you need a setting, e.g. get_settings().room_ttl_hours.
Never hardcode secrets or URLs in the code.
"""

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The repo root's .env (config.py -> core -> app -> backend -> repo root), so it's found
# no matter which folder the app is started from. In Docker this file doesn't exist and
# docker-compose passes the variables in instead.
ENV_FILE = Path(__file__).resolve().parents[3] / ".env"

MIN_SECRET_LENGTH = 32  # HS256 keys shorter than this are guessable


class Settings(BaseSettings):
    """App settings, read from environment variables (and .env if present)."""

    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    database_url: str = "postgresql+asyncpg://crowdsurf:crowdsurf@localhost:5432/crowdsurf"
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret: str
    host_token_ttl_hours: int = 24

    room_ttl_hours: int = 12
    vote_rate_limit: int = 10  # not used yet: rate limiting is planned after the prototype
    search_cache_ttl: int = 3600

    cors_origins: str = "http://localhost:5173"

    @field_validator("jwt_secret")
    @classmethod
    def secret_is_strong(cls, v: str) -> str:
        if len(v) < MIN_SECRET_LENGTH or v.startswith("change-me"):
            raise ValueError(
                f"JWT_SECRET must be a random string of at least {MIN_SECRET_LENGTH} "
                "characters. Generate one with: "
                'python -c "import secrets; print(secrets.token_urlsafe(48))"'
            )
        return v

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
