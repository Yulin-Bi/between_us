from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    agent_server_host: str = "0.0.0.0"
    agent_server_port: int = 8000
    cors_origins: str = (
        "http://127.0.0.1:5173,http://localhost:5173,https://zhijian-between.pages.dev"
    )

    # Supabase (Auth / Postgres / RLS privacy ledger)
    supabase_url: str = ""
    supabase_publishable_key: str = ""
    supabase_service_role_key: str = ""
    database_url: str = ""

    # LLM configuration (openJiuwen ProviderType / ModelClientConfig)
    llm_provider: str = "DeepSeek"
    llm_api_key: str = ""
    llm_api_base: str = "https://api.deepseek.com/v1"
    llm_model: str = "deepseek-chat"
    llm_temperature: float = 0.4
    llm_max_tokens: int = 2048
    llm_timeout_seconds: float = 90.0
    llm_verify_ssl: bool = True

    # Embedding configuration (OpenAI-compatible, e.g. SiliconFlow BGE-M3 / DashScope)
    embedding_api_key: str = ""
    embedding_api_base: str = "https://api.siliconflow.cn/v1"
    embedding_model: str = "BAAI/bge-m3"
    embedding_dim: int = 1024

    # Memory vector backend: "pgvector" (uses DATABASE_URL) or "memory" (zero-dep fallback)
    memory_vector_backend: Literal["pgvector", "memory"] = "pgvector"

    # Background autonomous workers (memory consolidation + pgvector sync + recap + advice + Mango care)
    enable_background_workers: bool = True
    worker_interval_minutes: int = 60
    worker_admin_secret: str = ""

    @property
    def effective_worker_secret(self) -> str:
        return self.worker_admin_secret.strip() or self.supabase_service_role_key.strip()

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def supabase_configured(self) -> bool:
        return bool(
            self.supabase_url
            and self.supabase_publishable_key
            and self.supabase_service_role_key
        )

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_api_key and self.llm_api_base and self.llm_model)

    @property
    def embedding_configured(self) -> bool:
        return bool(self.embedding_api_key and self.embedding_api_base and self.embedding_model)

    @property
    def pgvector_ready(self) -> bool:
        return (
            self.memory_vector_backend == "pgvector"
            and bool(self.database_url)
            and self.embedding_configured
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
