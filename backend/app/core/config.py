from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "EGX Intelligence"
    environment: str = "development"
    database_url: str = "postgresql+psycopg://postgres@127.0.0.1:5433/egx"

    demo_mode: bool = True
    market_data_provider: str = "demo"
    younit_api_key: str | None = None
    younit_base_url: str | None = None

    news_provider: str = "none"
    news_lookback_days: int = 30
    news_max_per_stock: int = 8
    news_sync_hours: float = 6.0
    llm_base_url: str | None = None
    llm_api_key: str | None = None
    llm_model: str | None = None

    weight_technical: float = 0.50
    weight_fundamental: float = 0.30
    weight_news: float = 0.20
    buy_threshold: float = 62.0
    sell_threshold: float = 40.0
    conviction_stretch: float = 1.9
    signal_cooldown_hours: int = 24
    min_avg_turnover: float = 5_000_000.0
    max_stale_days: int = 4

    scheduler_enabled: bool = True
    market_timezone: str = "Africa/Cairo"
    cors_origins: str = "*"
    # SecretStr keeps the token out of repr()/logs if the settings object is
    # ever printed.  Read the real value only through .get_secret_value().
    api_auth_token: SecretStr = SecretStr("")

    seed_on_startup: bool = True
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
