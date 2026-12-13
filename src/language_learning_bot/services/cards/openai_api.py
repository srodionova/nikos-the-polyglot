"""Shared AI workload controls and the OpenAI Responses transport."""

import asyncio
import sqlite3
from contextlib import asynccontextmanager, closing
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta

import httpx

from language_learning_bot.config import settings

RESPONSES_URL = "https://api.openai.com/v1/responses"
MAX_INPUT_CHARS = 20_000
MAX_OUTPUT_TOKENS = 8_000

_actor: ContextVar[int | None] = ContextVar("ai_actor", default=None)
_active: set[int] = set()


class APIRequestError(Exception):
    def __init__(self, message: str, message_key: str | None = None):
        super().__init__(message)
        self.message_key = message_key


def set_ai_actor(telegram_id: int | None) -> None:
    _actor.set(telegram_id)


def ai_allowed(telegram_id: int) -> bool:
    if telegram_id not in settings.ai_allowed_user_ids:
        return False
    return settings.ai_backend == "codex" or (
        settings.ai_backend == "openai" and bool(settings.openai_api_key)
    )


def _reserve_daily_request(telegram_id: int) -> None:
    today = datetime.now(UTC).date()
    with closing(sqlite3.connect(settings.ai_usage_db, timeout=3)) as db, db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS ai_usage (
                day TEXT NOT NULL, telegram_id INTEGER NOT NULL, requests INTEGER NOT NULL,
                PRIMARY KEY (day, telegram_id)
            )
        """)
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM ai_usage WHERE day < ?", ((today - timedelta(days=89)).isoformat(),))
        total, user_total = db.execute("""
            SELECT COALESCE(SUM(requests), 0),
                   COALESCE(SUM(CASE WHEN telegram_id = ? THEN requests ELSE 0 END), 0)
            FROM ai_usage WHERE day = ?
        """, (telegram_id, today.isoformat())).fetchone()
        if user_total >= settings.ai_daily_limit or total >= settings.ai_global_daily_limit:
            raise APIRequestError("Daily AI quota reached", "ai.daily_limit")
        db.execute("""
            INSERT INTO ai_usage (day, telegram_id, requests) VALUES (?, ?, 1)
            ON CONFLICT (day, telegram_id) DO UPDATE SET requests = requests + 1
        """, (today.isoformat(), telegram_id))


@asynccontextmanager
async def generation_slot(system_prompt: str, prompt: str):
    telegram_id = _actor.get()
    if telegram_id is None or not ai_allowed(telegram_id):
        raise APIRequestError("No API access for this learner", "ai.not_allowed")
    if len(prompt) + len(system_prompt) > MAX_INPUT_CHARS:
        raise APIRequestError("AI input is too long", "ai.input_limit")
    if telegram_id in _active or len(_active) >= settings.ai_concurrency:
        raise APIRequestError("All AI slots are busy", "ai.busy")
    _active.add(telegram_id)
    try:
        await asyncio.to_thread(_reserve_daily_request, telegram_id)
        yield
    finally:
        _active.remove(telegram_id)


async def request_json(system_prompt: str, prompt: str, schema: dict, model: str, effort: str) -> str:
    try:
        async with httpx.AsyncClient(follow_redirects=False, trust_env=False, timeout=None) as client:
            response = await client.post(
                RESPONSES_URL,
                headers={"Authorization": f"Bearer {settings.openai_api_key}"},
                json={
                    "model": model,
                    "instructions": system_prompt,
                    "input": prompt,
                    "reasoning": {"effort": effort},
                    "max_output_tokens": MAX_OUTPUT_TOKENS,
                    "store": False,
                    "tools": [],
                    "text": {"format": {
                        "type": "json_schema", "name": "bot_response", "strict": True, "schema": schema,
                    }},
                },
            )
            response.raise_for_status()
        payload = response.json()
        if payload["status"] == "completed":
            for item in payload["output"]:
                if item["type"] == "message":
                    for part in item["content"]:
                        if part["type"] == "output_text":
                            return part["text"]
    except httpx.HTTPStatusError as error:
        raise APIRequestError(f"OpenAI returned HTTP {error.response.status_code}") from None
    except (httpx.RequestError, ValueError, KeyError, TypeError):
        raise APIRequestError("OpenAI returned an unusable response") from None
    raise APIRequestError("OpenAI returned no completed text response")
