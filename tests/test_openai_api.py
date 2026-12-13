import asyncio
import json

import httpx
import pytest
from pydantic import BaseModel

from language_learning_bot.config import settings
from language_learning_bot.services.cards import openai_api
from language_learning_bot.services.cards.generator import CardGenerationError, ask_structured


class Answer(BaseModel):
    word: str


@pytest.fixture
def api_settings(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "ai_backend", "openai")
    monkeypatch.setattr(settings, "openai_api_key", "test-key")
    monkeypatch.setattr(settings, "ai_allowed_user_ids", frozenset({1, 2, 3}))
    monkeypatch.setattr(settings, "ai_daily_limit", 10)
    monkeypatch.setattr(settings, "ai_global_daily_limit", 100)
    monkeypatch.setattr(settings, "ai_concurrency", 2)
    monkeypatch.setattr(settings, "ai_usage_db", str(tmp_path / "usage.db"))
    yield
    openai_api.set_ai_actor(None)


def mock_transport(monkeypatch, handler):
    client = httpx.AsyncClient
    monkeypatch.setattr(
        openai_api.httpx, "AsyncClient",
        lambda **kwargs: client(transport=httpx.MockTransport(handler), **kwargs),
    )


def completed():
    return httpx.Response(200, json={
        "status": "completed", "output": [
            {"type": "reasoning"},
            {"type": "message", "content": [{"type": "output_text", "text": '{"word":"γράφω"}'}]},
        ],
    })


async def generate(actor):
    openai_api.set_ai_actor(actor)
    return await ask_structured("Generate a saved word.", "γράψω", Answer)


async def test_http_request_has_no_tools_and_validates_the_result(api_settings, monkeypatch):
    def handle(request):
        body = json.loads(request.content)
        assert str(request.url) == openai_api.RESPONSES_URL
        assert request.headers["Authorization"] == "Bearer test-key"
        assert body["tools"] == [] and body["store"] is False
        assert body["max_output_tokens"] == openai_api.MAX_OUTPUT_TOKENS
        assert body["text"]["format"]["schema"]["additionalProperties"] is False
        assert body["input"] == "γράψω"
        return completed()

    mock_transport(monkeypatch, handle)
    assert await generate(1) == Answer(word="γράφω")


@pytest.mark.parametrize("actor", [None, 99])
async def test_unlisted_and_background_requests_never_reach_api(api_settings, monkeypatch, actor):
    mock_transport(monkeypatch, lambda request: pytest.fail("No HTTP request should be sent"))
    with pytest.raises(CardGenerationError) as error:
        await generate(actor)
    assert error.value.message_key == "ai.not_allowed"


async def test_concurrency_limits_per_user_and_across_users(api_settings, monkeypatch):
    two_requests_started = asyncio.Event()
    release = asyncio.Event()
    started = 0

    async def hold(request):
        nonlocal started
        started += 1
        if started == 2:
            two_requests_started.set()
        await release.wait()
        return completed()

    mock_transport(monkeypatch, hold)
    tasks = [asyncio.create_task(generate(actor)) for actor in (1, 2)]
    try:
        await asyncio.wait_for(two_requests_started.wait(), timeout=5)
        for actor in (1, 3):
            with pytest.raises(CardGenerationError) as error:
                await generate(actor)
            assert error.value.message_key == "ai.busy"
    finally:
        release.set()
        await asyncio.gather(*tasks)
    assert await generate(3) == Answer(word="γράφω")


async def test_daily_limits_are_persisted_and_failed_attempts_count(api_settings, monkeypatch):
    requests = 0

    def reject(request):
        nonlocal requests
        requests += 1
        return httpx.Response(429, text="response detail that must stay private")

    mock_transport(monkeypatch, reject)
    monkeypatch.setattr(settings, "ai_daily_limit", 1)
    monkeypatch.setattr(settings, "ai_global_daily_limit", 2)
    for actor in (1, 2):
        with pytest.raises(CardGenerationError, match="OpenAI returned HTTP 429"):
            await generate(actor)
        with pytest.raises(CardGenerationError) as error:
            await generate(actor)
        assert error.value.message_key == "ai.daily_limit"
    with pytest.raises(CardGenerationError) as error:
        await generate(3)
    assert error.value.message_key == "ai.daily_limit"
    assert requests == 2


async def test_codex_has_the_same_allowlist_and_workload_limits(api_settings, monkeypatch):
    from language_learning_bot.services.cards import generator

    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def codex(*args):
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return '{"word":"γράφω"}'

    monkeypatch.setattr(settings, "ai_backend", "codex")
    monkeypatch.setattr(settings, "openai_api_key", "")
    monkeypatch.setattr(settings, "ai_concurrency", 1)
    monkeypatch.setattr(settings, "ai_daily_limit", 1)
    monkeypatch.setattr(settings, "ai_global_daily_limit", 1)
    monkeypatch.setattr(generator, "_run_codex", codex)

    for actor in (None, 99):
        with pytest.raises(CardGenerationError) as error:
            await generate(actor)
        assert error.value.message_key == "ai.not_allowed"
    task = asyncio.create_task(generate(1))
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        for actor in (1, 2):
            with pytest.raises(CardGenerationError) as error:
                await generate(actor)
            assert error.value.message_key == "ai.busy"
    finally:
        release.set()
        assert await task == Answer(word="γράφω")
    for actor in (1, 2):
        with pytest.raises(CardGenerationError) as error:
            await generate(actor)
        assert error.value.message_key == "ai.daily_limit"
    assert calls == 1
