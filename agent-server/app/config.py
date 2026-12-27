from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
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
        "http://127.0.0.1:5173,http://localhost:5173,https://zhijianapp.online,https://www.zhijianapp.online,https://zhijian-between.pages.dev,https://localhost,capacitor://localhost"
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
    llm_model: str = "deepseek-flash"
    llm_temperature: float = 0.4
    llm_chat_temperature: float = Field(default=0.75, ge=0.0, le=2.0)
    llm_max_tokens: int = 4096
    llm_timeout_seconds: float = 90.0
    llm_verify_ssl: bool = True

    # Per API process. Keep the queue within the client's first-response budget.
    foreground_ai_concurrency: int = Field(default=8, ge=1, le=1024)
    foreground_ai_queue_limit: int = Field(default=16, ge=0, le=4096)
    platform_chat_burst_limit: int = Field(default=8, ge=0, le=1024)
    foreground_ai_wait_seconds: float = Field(default=2.0, ge=0, le=15)
    chat_queue_wait_seconds: float = Field(default=21.0, ge=0, le=21)

    # Embedding configuration (OpenAI-compatible, e.g. SiliconFlow BGE-M3 / DashScope)
    embedding_api_key: str = ""
    embedding_api_base: str = "https://api.siliconflow.cn/v1"
    embedding_model: str = "BAAI/bge-m3"
    embedding_dim: int = 1024

    # Memory vector backend: "pgvector" (uses DATABASE_URL) or "memory" (zero-dep fallback)
    memory_vector_backend: Literal["pgvector", "memory"] = "pgvector"

    # Phase 3 pgvector modernization settings (aligned with openJiuwen/agent-memory PR #742)
    memory_vector_extension_schema: str = "extensions"
    memory_vector_index_type: Literal["hnsw", "ivfflat", "none"] = "hnsw"
    memory_vector_hnsw_ef_search: int = Field(default=40, ge=1, le=1000)
    memory_vector_hnsw_max_scan_tuples: int = Field(default=20000, ge=100, le=200000)
    memory_vector_ivfflat_probes: int = Field(default=10, ge=1, le=1000)
    memory_vector_ivfflat_max_probes: int | None = Field(default=None, ge=1, le=10000)

    # Memory recall switches (all reversible in 1s via env vars; rerank auto-activates when key/url/model are configured)
    memory_fusion_mode: str = "score_max"  # "legacy" | "score_max" | "weighted_rrf"
    memory_time_filter_enabled: bool = True
    memory_rerank_enabled: bool = True
    memory_rerank_dialect: str = "cohere"  # "cohere" | "dashscope"
    memory_rerank_base_url: str = ""
    memory_rerank_api_key: str = ""
    memory_rerank_model: str = ""
    memory_rerank_timeout_s: float = Field(default=3.0, gt=0.0, le=30.0)
    memory_rerank_min_score: float = Field(default=0.15, ge=0.0, le=1.0)
    memory_rerank_min_score_ratio: float = Field(default=0.40, ge=0.0, le=1.0)
    memory_rerank_include_chat: bool = True
    memory_pack_enabled: bool = True

    # Background autonomous workers (memory consolidation + pgvector sync + recap + advice + Mango care)
    enable_background_workers: bool = True
    memory_wake_enabled: bool = True
    worker_interval_minutes: int = 60
    worker_admin_secret: str = ""

    # Built-in ops monitoring dashboard (/admin, /v1/admin/*)
    admin_dashboard_secret: str = ""
    admin_allow_content_preview: bool = False
    admin_environment_label: str = "本地环境"
    backup_dir: str = "/backups"

    # Consolidation runs every three days, by default during the local overnight window.
    memory_consolidation_interval_hours: int = 72
    memory_consolidation_min_items: int = 3
    memory_consolidation_min_chars: int = 60
    memory_consolidation_max_pending: int = 6
    memory_consolidation_offpeak_only: bool = True

    # Bi-weekly recap letter gate (2nd-week Sat/Sun): require enough meaningful records
    recap_min_records: int = 4
    recap_min_chars: int = 60

    # Mango proactive care: no hourly polling — evaluate only in gentle daytime + evening windows (CST)
    # with strict 72h card cooldown, 24h evaluation cooldown, and high-signal SQL gates.
    mango_care_cooldown_hours: int = 72
    mango_care_eval_cooldown_hours: int = 24
    mango_care_window_hours_cst: str = "10,11,15,20,21,22"

    @property
    def mango_care_window_hour_set(self) -> set[int]:
        hours: set[int] = set()
        for part in self.mango_care_window_hours_cst.split(","):
            part = part.strip()
            if part.isdigit():
                val = int(part)
                if 0 <= val <= 23:
                    hours.add(val)
        return hours or {10, 11, 15, 20, 21, 22}

    @property
    def effective_worker_secret(self) -> str:
        return self.worker_admin_secret.strip() or self.supabase_service_role_key.strip()

    @property
    def effective_admin_secret(self) -> str:
        # Strictly decoupled from WORKER_ADMIN_SECRET / SUPABASE_SERVICE_ROLE_KEY
        return self.admin_dashboard_secret.strip()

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
    def memory_rerank_configured(self) -> bool:
        return bool(
            self.memory_rerank_enabled
            and self.memory_rerank_base_url.strip()
            and self.memory_rerank_api_key.strip()
            and self.memory_rerank_model.strip()
        )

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
