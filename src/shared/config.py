from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

PROJECT_ROOT = Path(__file__).resolve().parents[2]

DB_DRIVER = "postgresql+psycopg"

class Settings(BaseSettings):

    model_config = SettingsConfigDict(
        env_prefix="TLAI_",
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "TrafficLightAI"

    db_host: str = "localhost"
    db_port: int = 1973
    db_name: str = "traffic_light_ai"
    db_user: str = "postgres"
    db_password: SecretStr

    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_timeout_s: int = 30
    db_echo: bool = False

    jwt_secret: SecretStr | None = None
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = Field(default=480, gt=0)
    bcrypt_rounds: int = Field(default=12, ge=4, le=16)

    @property
    def sqlalchemy_url(self) -> URL:
        return URL.create(
            drivername=DB_DRIVER,
            username=self.db_user,
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )

@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()