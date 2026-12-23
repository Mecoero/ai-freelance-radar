from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str
    freelancehunt_rss_url: str = "https://freelancehunt.com/projects.rss"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
