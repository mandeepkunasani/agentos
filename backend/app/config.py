from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: str = "development"
    database_url: str = "sqlite:///./data/agentos.db"
    jwt_secret: str = "change-me-in-.env"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 30
    refresh_token_days: int = 7
    fernet_key: str = ""

    redis_url: str = ""  # broker, pub/sub and rate limits; empty -> in-process fallbacks
    # celery = Redis-backed Celery workers; thread = background thread in the API; inline = synchronous (tests)
    execution_mode: str = "thread"

    # LLM providers. None are required: the clearly-labelled local demo provider works offline.
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"  # any OpenAI-compatible endpoint (e.g. Ollama http://host.docker.internal:11434/v1)
    anthropic_api_key: str = ""
    embedding_provider: str = "local"  # local (hashing, lexical) | openai
    embedding_dim: int = 384

    # Web search tool provider (optional)
    tavily_api_key: str = ""
    brave_api_key: str = ""

    max_upload_mb: int = 15
    rate_limit_per_minute: int = 600
    auth_rate_limit_per_minute: int = 30
    sandbox_timeout_s: int = 5
    sandbox_memory_mb: int = 256

    seed_on_startup: bool = True
    allow_registration: bool = True
    cors_origins: str = "http://localhost:5173"


@lru_cache
def get_settings() -> Settings:
    return Settings()
