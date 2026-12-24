from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str
    freelancehunt_rss_url: str = "https://freelancehunt.com/projects.rss"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-helium"
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    notify_min_score: int = 7

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()