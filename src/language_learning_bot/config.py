from dataclasses import dataclass
from dotenv import load_dotenv
import os

load_dotenv()


@dataclass
class Settings:
    bot_token: str = os.getenv("BOT_TOKEN", "")
    database_url: str = os.getenv("DATABASE_URL", "sqlite+aiosqlite:///bot.db")
    bot_concurrent_updates: int = int(os.getenv("BOT_CONCURRENT_UPDATES", "4"))

    # Where cards come from: "dictionary" (offline Wiktionary data) or "agent" (Codex CLI)
    card_source: str = os.getenv("CARD_SOURCE", "dictionary")
    dictionary_dir: str = os.getenv("DICTIONARY_DIR", "data")
    # With CARD_SOURCE=dictionary: offer to describe words the dictionary lacks with the agent
    agent_fallback: bool = os.getenv("AGENT_FALLBACK", "true").lower() in ("1", "true", "yes")

    # Review: new cards introduced per day (UTC), and how far ahead learning cards
    # (the 1-10 minute steps after "Again") may be shown so a session doesn't stall
    new_cards_per_day: int = int(os.getenv("NEW_CARDS_PER_DAY", "20"))
    learn_ahead_minutes: int = int(os.getenv("LEARN_AHEAD_MINUTES", "20"))
    # Forms cards (past, plural…) of words already known, on top of new words
    new_forms_per_day: int = int(os.getenv("NEW_FORMS_PER_DAY", "10"))
    # Answers in one /review session; if more words are due, the bot offers another batch
    review_session_size: int = int(os.getenv("REVIEW_SESSION_SIZE", "50"))

    # Text generation backend, shared by cards, bundles and AI practice
    ai_backend: str = os.getenv("AI_BACKEND", "codex")
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
    ai_allowed_user_ids: frozenset[int] = frozenset(
        int(user_id) for user_id in os.getenv("AI_ALLOWED_USER_IDS", "").split(",") if user_id.strip()
    )
    ai_background_user_id: int = int(os.getenv("AI_BACKGROUND_USER_ID") or "0")
    ai_daily_limit: int = int(os.getenv("AI_DAILY_LIMIT", "100"))
    ai_global_daily_limit: int = int(os.getenv("AI_GLOBAL_DAILY_LIMIT", "1000"))
    ai_concurrency: int = int(os.getenv("AI_CONCURRENCY", "2"))
    ai_usage_db: str = os.getenv("AI_USAGE_DB", "ai-usage.db")
    codex_executable: str = os.getenv("CODEX_EXECUTABLE", "")
    card_model: str = os.getenv("CARD_MODEL", "gpt-6-luna")
    card_effort: str = os.getenv("CARD_EFFORT", "low")
    card_timeout_seconds: float = float(os.getenv("CARD_TIMEOUT_SECONDS", "120"))

    # Memory hooks (emoji and association) for the review answer; needs the AI
    hook_model: str = os.getenv("HOOK_MODEL", "gpt-6-luna")
    hook_effort: str = os.getenv("HOOK_EFFORT", "low")


settings = Settings()
