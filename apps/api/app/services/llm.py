from enum import StrEnum
import logging
import math

import httpx

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)


class LLMProvider(StrEnum):
    AUTO = "auto"
    GEMINI = "gemini"
    OLLAMA = "ollama"
    OPENAI_COMPATIBLE = "openai_compatible"
    OPENAI = "openai"
    NONE = "none"


def resolve_llm_provider(settings: Settings) -> LLMProvider:
    """Resolve the active LLM provider from explicit config or available credentials."""
    configured = settings.llm_provider.strip().lower()
    if configured and configured != LLMProvider.AUTO.value:
        try:
            return LLMProvider(configured)
        except ValueError:
            logger.warning("Unknown llm_provider '%s'; falling back to auto.", configured)

    if settings.llm_base_url.strip():
        return LLMProvider.OPENAI_COMPATIBLE
    if settings.gemini_api_key.strip():
        return LLMProvider.GEMINI
    if settings.openai_api_key.strip():
        return LLMProvider.OPENAI
    return LLMProvider.NONE


def _normalize_vector_dimension(vector: list[float], target_dim: int) -> list[float]:
    """Pad or truncate + L2-normalize an embedding vector to match pgvector column width."""
    if len(vector) == target_dim:
        return vector
    if len(vector) > target_dim:
        sliced = vector[:target_dim]
    else:
        sliced = vector + [0.0] * (target_dim - len(vector))
    norm = math.sqrt(sum(v * v for v in sliced))
    if norm == 0.0:
        return sliced
    return [v / norm for v in sliced]


async def generate_chat_completion(
    system_prompt: str,
    user_prompt: str,
    *,
    temperature: float = 0.2,
    max_tokens: int = 200,
    json_mode: bool = False,
    client: httpx.AsyncClient | None = None,
) -> str | None:
    """Run a chat completion via Gemini, Ollama, OpenAI-compatible local/cloud API, or OpenAI."""
    settings = get_settings()
    provider = resolve_llm_provider(settings)
    if provider == LLMProvider.NONE:
        return None

    try:
        if client is not None:
            return await _dispatch_chat(
                client=client,
                settings=settings,
                provider=provider,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                json_mode=json_mode,
            )
        async with httpx.AsyncClient() as owned_client:
            return await _dispatch_chat(
                client=owned_client,
                settings=settings,
                provider=provider,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                json_mode=json_mode,
            )
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
        logger.warning("LLM chat completion fallback triggered (%s): %s", provider.value, exc)
        return None


async def _dispatch_chat(
    *,
    client: httpx.AsyncClient,
    settings: Settings,
    provider: LLMProvider,
    system_prompt: str,
    user_prompt: str,
    temperature: float,
    max_tokens: int,
    json_mode: bool,
) -> str | None:
    if provider == LLMProvider.GEMINI:
        api_key = settings.gemini_api_key.strip() or settings.llm_api_key.strip()
        if not api_key:
            return None
        model = settings.llm_chat_model.strip() or settings.gemini_chat_model.strip()
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        generation_config: dict[str, object] = {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
        }
        if json_mode:
            generation_config["responseMimeType"] = "application/json"
        resp = await client.post(
            url,
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
            json={
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": generation_config,
            },
            timeout=25.0,
        )
        resp.raise_for_status()
        candidates = resp.json()["candidates"]
        parts = candidates[0]["content"]["parts"]
        text = str(parts[0]["text"]).strip()
        return text or None

    base_url, api_key, model = _resolve_openai_compatible_chat_params(settings, provider)
    if not base_url or not model:
        return None

    headers: dict[str, str] = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload: dict[str, object] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode and provider in (LLMProvider.OPENAI, LLMProvider.OPENAI_COMPATIBLE):
        payload["response_format"] = {"type": "json_object"}

    resp = await client.post(
        f"{base_url.rstrip('/')}/chat/completions",
        headers=headers,
        json=payload,
        timeout=30.0,
    )
    resp.raise_for_status()
    content = str(resp.json()["choices"][0]["message"]["content"]).strip()
    return content or None


def _resolve_openai_compatible_chat_params(
    settings: Settings,
    provider: LLMProvider,
) -> tuple[str, str, str]:
    if provider == LLMProvider.OLLAMA:
        base = (settings.llm_base_url.strip() or settings.ollama_base_url.strip()).rstrip("/")
        if not base.endswith("/v1"):
            base = f"{base}/v1"
        model = settings.llm_chat_model.strip() or settings.ollama_chat_model.strip()
        return base, settings.llm_api_key.strip(), model
    if provider == LLMProvider.OPENAI_COMPATIBLE:
        base = settings.llm_base_url.strip().rstrip("/")
        model = settings.llm_chat_model.strip() or settings.openai_chat_model.strip()
        api_key = settings.llm_api_key.strip() or settings.openai_api_key.strip()
        return base, api_key, model
    api_key = settings.openai_api_key.strip() or settings.llm_api_key.strip()
    if not api_key:
        return "", "", ""
    model = settings.llm_chat_model.strip() or settings.openai_chat_model.strip()
    return "https://api.openai.com/v1", api_key, model


async def generate_embedding(
    text: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> list[float] | None:
    """Compute an embedding vector via Gemini, Ollama, OpenAI-compatible server, or OpenAI."""
    settings = get_settings()
    provider = resolve_llm_provider(settings)
    if provider == LLMProvider.NONE:
        return None

    try:
        if client is not None:
            return await _dispatch_embedding(
                client=client,
                settings=settings,
                provider=provider,
                text=text,
            )
        async with httpx.AsyncClient() as owned_client:
            return await _dispatch_embedding(
                client=owned_client,
                settings=settings,
                provider=provider,
                text=text,
            )
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
        logger.warning("LLM embedding fallback triggered (%s): %s", provider.value, exc)
        return None


async def _dispatch_embedding(
    *,
    client: httpx.AsyncClient,
    settings: Settings,
    provider: LLMProvider,
    text: str,
) -> list[float] | None:
    target_dim = settings.embedding_dimensions
    truncated_text = text[:8000]

    if provider == LLMProvider.GEMINI:
        api_key = settings.gemini_api_key.strip() or settings.llm_api_key.strip()
        if not api_key:
            return None
        model = settings.llm_embedding_model.strip() or settings.gemini_embedding_model.strip()
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:embedContent"
        resp = await client.post(
            url,
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
            json={
                "model": f"models/{model}",
                "content": {"parts": [{"text": truncated_text}]},
            },
            timeout=20.0,
        )
        resp.raise_for_status()
        values = [float(x) for x in resp.json()["embedding"]["values"]]
        return _normalize_vector_dimension(values, target_dim)

    base_url, api_key, model = _resolve_openai_compatible_embed_params(settings, provider)
    if not base_url or not model:
        return None

    headers: dict[str, str] = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    resp = await client.post(
        f"{base_url.rstrip('/')}/embeddings",
        headers=headers,
        json={"model": model, "input": truncated_text},
        timeout=20.0,
    )
    resp.raise_for_status()
    values = [float(x) for x in resp.json()["data"][0]["embedding"]]
    return _normalize_vector_dimension(values, target_dim)


def _resolve_openai_compatible_embed_params(
    settings: Settings,
    provider: LLMProvider,
) -> tuple[str, str, str]:
    if provider == LLMProvider.OLLAMA:
        base = (settings.llm_base_url.strip() or settings.ollama_base_url.strip()).rstrip("/")
        if not base.endswith("/v1"):
            base = f"{base}/v1"
        model = settings.llm_embedding_model.strip() or settings.ollama_embedding_model.strip()
        return base, settings.llm_api_key.strip(), model
    if provider == LLMProvider.OPENAI_COMPATIBLE:
        base = settings.llm_base_url.strip().rstrip("/")
        model = settings.llm_embedding_model.strip() or settings.openai_embedding_model.strip()
        api_key = settings.llm_api_key.strip() or settings.openai_api_key.strip()
        return base, api_key, model
    api_key = settings.openai_api_key.strip() or settings.llm_api_key.strip()
    if not api_key:
        return "", "", ""
    model = settings.llm_embedding_model.strip() or settings.openai_embedding_model.strip()
    return "https://api.openai.com/v1", api_key, model
