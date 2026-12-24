from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str
    freelancehunt_rss_url: str = "https://freelancehunt.com/projects.rss"
    freelancehunt_api_token: str = ""
    max_order_age_hours: int = 6
    max_bids_count: int = 20
    gemini_api_key: str = ""
    gemini_model: str = "gemini-helium"
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    notify_min_score: int = 7
    enable_scheduler: bool = True
    sync_interval_minutes: int = 15
    analyze_batch_limit: int = 5
    auto_bid_enabled: bool = False
    auto_bid_min_score: int = 9
    auto_bid_default_days: int = 2
    auto_bid_default_budget_uah: int = 1500

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()