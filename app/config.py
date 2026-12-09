from functools import lru_cache
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', extra='ignore')
    demo_dashboard: bool = False
    database_url: str
    openai_api_key: str = ''
    gemini_api_key: str = ''
    gemini_model: str = 'gemini-2.5-flash'
    llm_provider: str = 'openai'
    openai_model: str = 'gpt-4o-mini'
    search_api_key: str = ''
    slack_webhook_url: str = ''
    webhook_secret: str = Field(min_length=24)
    api_key: str = Field(min_length=24)
    worker_concurrency: int = Field(default=4, ge=1, le=32)

@lru_cache
def settings() -> Settings:
    return Settings()
