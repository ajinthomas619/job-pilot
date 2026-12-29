import json
from unittest.mock import patch

import httpx
import pytest

from app.core.config import Settings
from app.services.llm import (
    LLMProvider,
    generate_chat_completion,
    generate_embedding,
    resolve_llm_provider,
)


def test_resolve_llm_provider_priority() -> None:
    assert resolve_llm_provider(Settings()) == LLMProvider.NONE
    assert resolve_llm_provider(Settings(gemini_api_key="g-key")) == LLMProvider.GEMINI
    assert (
        resolve_llm_provider(Settings(llm_base_url="http://localhost:8080/v1", gemini_api_key="g-key"))
        == LLMProvider.OPENAI_COMPATIBLE
    )
    assert resolve_llm_provider(Settings(llm_provider="ollama")) == LLMProvider.OLLAMA


@pytest.mark.asyncio
async def test_gemini_chat_and_embedding_normalization() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("x-goog-api-key") == "gem-test-key"
        if "generateContent" in str(request.url):
            return httpx.Response(
                200,
                json={"candidates": [{"content": {"parts": [{"text": "Gemini fit response"}]}}]},
            )
        return httpx.Response(200, json={"embedding": {"values": [0.5] * 768}})

    test_settings = Settings(llm_provider="gemini", gemini_api_key="gem-test-key")
    with patch("app.services.llm.get_settings", return_value=test_settings):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            chat_out = await generate_chat_completion("sys", "usr", client=client)
            embed_out = await generate_embedding("node.js engineer", client=client)

    assert chat_out == "Gemini fit response"
    assert embed_out is not None
    assert len(embed_out) == 1536


@pytest.mark.asyncio
async def test_ollama_local_and_custom_finetuned_server() -> None:
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        body = json.loads(request.content.decode("utf-8"))
        if str(request.url).endswith("/chat/completions"):
            assert body["model"] == "my-local-finetuned-model"
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "Local model output"}}]},
            )
        return httpx.Response(200, json={"data": [{"embedding": [0.25] * 1024}]})

    ollama_settings = Settings(
        llm_provider="ollama",
        ollama_base_url="http://localhost:11434",
        llm_chat_model="my-local-finetuned-model",
    )
    with patch("app.services.llm.get_settings", return_value=ollama_settings):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            chat_out = await generate_chat_completion("sys", "usr", client=client)
            embed_out = await generate_embedding("nestjs", client=client)

    assert chat_out == "Local model output"
    assert embed_out is not None
    assert len(embed_out) == 1536
    assert seen_urls[0] == "http://localhost:11434/v1/chat/completions"
    assert seen_urls[1] == "http://localhost:11434/v1/embeddings"


@pytest.mark.asyncio
async def test_llm_upstream_error_returns_none_gracefully() -> None:
    def failing_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": "unavailable"})

    test_settings = Settings(llm_provider="gemini", gemini_api_key="gem-test-key")
    with patch("app.services.llm.get_settings", return_value=test_settings):
        async with httpx.AsyncClient(transport=httpx.MockTransport(failing_handler)) as client:
            assert await generate_chat_completion("sys", "usr", client=client) is None
            assert await generate_embedding("hello", client=client) is None
