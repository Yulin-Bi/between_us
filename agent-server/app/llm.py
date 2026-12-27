"""LLM & native async embedding factory."""

from __future__ import annotations

from urllib.parse import urlsplit

from openjiuwen.core.foundation.llm import (
    Model,
    ModelClientConfig,
    ModelRequestConfig,
    ProviderType,
)

from app import personal_keys
from app.config import Settings
from app.embedding import (
    AsyncLedgerEmbedding,
    EmbeddingEndpointConfig,
    LedgerEmbedding as LedgerEmbedding,
    embedding_metrics as embedding_metrics,
)
from app.llm_usage import StructuredTask, observe_model


def resolve_provider(provider_name: str) -> ProviderType | str:
    normalized = provider_name.strip().lower()
    mapping = {
        "deepseek": ProviderType.DeepSeek,
        "openai": ProviderType.OpenAI,
        "dashscope": ProviderType.DashScope,
        "siliconflow": ProviderType.SiliconFlow,
        "openrouter": ProviderType.OpenRouter,
        "anthropic": ProviderType.Anthropic,
        "moonshot": ProviderType.Moonshot,
        "zhipu": ProviderType.Zhipu,
    }
    return mapping.get(normalized, provider_name)


def build_model_configs(
    settings: Settings,
    *,
    temperature: float | None = None,
    max_tokens: int | None = None,
) -> tuple[ModelClientConfig, ModelRequestConfig]:
    if not settings.llm_configured:
        raise RuntimeError("MODEL_NOT_CONFIGURED: LLM_API_KEY / LLM_API_BASE / LLM_MODEL required")
    provider = resolve_provider(settings.llm_provider)
    use_deepseek = provider == ProviderType.DeepSeek
    client_cfg = ModelClientConfig(
        client_provider=provider,
        api_key=settings.llm_api_key,
        api_base=settings.llm_api_base,
        timeout=settings.llm_timeout_seconds,
        verify_ssl=settings.llm_verify_ssl,
    )
    req_cfg = ModelRequestConfig(
        model_name=settings.llm_model,
        temperature=settings.llm_temperature if temperature is None else temperature,
        max_tokens=settings.llm_max_tokens if max_tokens is None else max_tokens,
        # openJiuwen 0.1.22's reasoning profiles predate the Flash alias.
        # Send the provider's wire flag to preserve the chat/tool-call protocol.
        thinking={"type": "disabled"} if (
            use_deepseek and settings.llm_model == "deepseek-flash"
        ) else None,
    )
    return client_cfg, req_cfg


def build_chat_model_configs(settings: Settings, *, personal: bool) -> tuple[ModelClientConfig, ModelRequestConfig]:
    """Share generation settings, but keep personal routing pinned and credential-free."""
    if personal:
        settings = settings.model_copy(update={
            "llm_provider": "DeepSeek",
            "llm_api_key": "personal-ticket",
            "llm_api_base": personal_keys.BASE,
            "llm_model": personal_keys.MODEL,
            "llm_verify_ssl": True,
        })
    return build_model_configs(settings, temperature=settings.llm_chat_temperature)


def build_llm(
    settings: Settings,
    *,
    task: StructuredTask = "other",
    temperature: float | None = None,
    max_tokens: int | None = None,
) -> Model:
    client_cfg, req_cfg = build_model_configs(
        settings, temperature=temperature, max_tokens=max_tokens
    )
    return observe_model(Model(model_client_config=client_cfg, model_config=req_cfg), task)


def embedding_batch_size(settings: Settings) -> int:
    if (getattr(settings, "embedding_model", "") == "text-embedding-v3"
            and urlsplit(getattr(settings, "embedding_api_base", "")).hostname == "dashscope.aliyuncs.com"):
        return 10
    return 8  # conservative default for other endpoints and models


def build_embedding(settings: Settings) -> tuple[EmbeddingEndpointConfig, AsyncLedgerEmbedding] | None:
    if not settings.embedding_configured:
        return None
    raw_base = settings.embedding_api_base.strip().rstrip("/")
    if raw_base.endswith("/embeddings"):
        raw_base = raw_base[: -len("/embeddings")].rstrip("/")
    embed_cfg = EmbeddingEndpointConfig(
        model_name=settings.embedding_model,
        base_url=raw_base,
        api_key=settings.embedding_api_key,
    )
    embedder = AsyncLedgerEmbedding(
        config=embed_cfg,
        max_batch_size=embedding_batch_size(settings),
        dimension=settings.embedding_dim,
        verify=settings.llm_verify_ssl,
    )
    return embed_cfg, embedder
