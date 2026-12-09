from dataclasses import dataclass
from dotenv import load_dotenv
import os

load_dotenv()


@dataclass
class Settings:
    bot_token: str = os.getenv("BOT_TOKEN", "")
    database_url: str = os.getenv("DATABASE_URL", "sqlite+aiosqlite:///bot.db")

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

    # Card generation with the Codex CLI (CARD_SOURCE=agent)
    codex_executable: str = os.getenv("CODEX_EXECUTABLE", "")
    card_model: str = os.getenv("CARD_MODEL", "gpt-6-luna")
    card_effort: str = os.getenv("CARD_EFFORT", "low")
    card_timeout_seconds: float = float(os.getenv("CARD_TIMEOUT_SECONDS", "120"))

    # Memory hooks (emoji and association) for the review answer; needs the AI
    hook_model: str = os.getenv("HOOK_MODEL", "gpt-6-luna")
    hook_effort: str = os.getenv("HOOK_EFFORT", "low")


settings = Settings()
