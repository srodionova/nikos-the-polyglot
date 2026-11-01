"""Memory hooks: an emoji and a one-line association that help a new word stick.

A background job fills them in, newest words first, so every word gets one however it was
added and reviews never wait for the AI. An empty hook means the AI skipped the word; only
NULL is picked up again.
"""

import json
import logging
from typing import Protocol

from pydantic import BaseModel, Field

from language_learning_bot.config import settings
from language_learning_bot.db.session import SessionLocal
from language_learning_bot.languages import NATIVE_LANGUAGES, STUDY_LANGUAGES
from language_learning_bot.languages.base import LanguageProfile, NativeLanguage
from language_learning_bot.models.word import Word
from language_learning_bot.repositories.words import WordRepository
from language_learning_bot.services.cards.generator import CardGenerationError, ask_structured

logger = logging.getLogger(__name__)

BATCH_SIZE = 20
TIMEOUT_SECONDS = 180


class WordHook(BaseModel):
    id: int = Field(description="The word's id, as given")
    emoji: str = Field(description="Exactly one emoji that pictures the word's meaning")
    hook: str = Field(description="One short, vivid association in the learner's language, at most 12 words")


class HooksResponse(BaseModel):
    hooks: list[WordHook]


class HookSource(Protocol):
    async def hooks(self, words: list[Word], language: LanguageProfile, native: NativeLanguage) -> HooksResponse:
        """Raises CardGenerationError on technical failure."""


class AgentHookSource:

    async def hooks(self, words: list[Word], language: LanguageProfile, native: NativeLanguage) -> HooksResponse:
        return await ask_structured(
            system_prompt=_system_prompt(language, native),
            prompt=json.dumps(
                [{"id": word.id, "word": word.lemma, "meaning": word.translation} for word in words],
                ensure_ascii=False,
            ),
            response_model=HooksResponse,
            model=settings.hook_model,
            effort=settings.hook_effort,
            timeout_seconds=TIMEOUT_SECONDS,
            label=f"memory hooks for {len(words)} words",
        )


async def fill_next_batch(source: HookSource) -> int:
    """Give hooks to the next words without one; returns how many words were handled."""

    async with SessionLocal() as session:
        waiting = await WordRepository(session).without_memory_hook(BATCH_SIZE)
    if not waiting:
        return 0

    # One call per language pair
    first = waiting[0]
    words = [
        word for word in waiting
        if (word.language, word.native_language) == (first.language, first.native_language)
    ]

    try:
        response = await source.hooks(words, STUDY_LANGUAGES[first.language], NATIVE_LANGUAGES[first.native_language])
    except CardGenerationError as error:
        # Nothing saved: the same words come up on the next run
        logger.warning("Memory hooks failed: %s", error)
        return 0

    hooks = {hook.id: hook for hook in response.hooks}
    async with SessionLocal() as session:
        for word in words:
            saved = await session.get(Word, word.id)
            if saved is None:
                continue  # Deleted in the meantime
            hook = hooks.get(word.id)
            saved.emoji = hook.emoji.strip()[:16] if hook else ""
            saved.memory_hook = hook.hook.strip() if hook else ""
        await session.commit()
    return len(words)


def _system_prompt(language: LanguageProfile, native: NativeLanguage) -> str:
    return f"""\
You help a learner of {language.name} whose language is {native.name} remember new words.
You get a JSON list of words. For each, return its id, an emoji and a memory hook.

- emoji: exactly one emoji that pictures the meaning. For abstract words, the closest image or feeling.
- hook: one short, vivid image in {native.name}, at most 12 words. Best is a keyword method: link how the word
  sounds or looks to its meaning, through a similar-sounding {native.name} word, a name, or a known international
  word or root. Mention that sound link, so the hook leads back to the word. Don't restate the translation
  or explain grammar. Keep it friendly, and don't invent an etymology.
"""
