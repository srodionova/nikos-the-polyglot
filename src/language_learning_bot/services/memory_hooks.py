"""Memory hooks: an emoji and a one-line association that help a new word stick.

A background job fills them in, newest words first, so every word gets one however it was
added and reviews never wait for the AI. An empty hook means the AI found no good one; only
NULL is picked up again. The learner can turn a hook down with 👎: it's cleared, and the next
one is asked to try a different idea.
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
# After this many turned-down hooks the word goes without one
MAX_REJECTED = 3


class WordHook(BaseModel):
    id: int = Field(description="The word's id, as given")
    emoji: str = Field(description="Exactly one emoji that pictures the word's meaning")
    hook: str = Field(description="One short association in the learner's language, at most 12 words; empty if no strong one")


class HooksResponse(BaseModel):
    hooks: list[WordHook]


class HookSource(Protocol):
    async def hooks(self, words: list[Word], language: LanguageProfile, native: NativeLanguage) -> HooksResponse:
        """Raises CardGenerationError on technical failure."""


class AgentHookSource:

    async def hooks(self, words: list[Word], language: LanguageProfile, native: NativeLanguage) -> HooksResponse:
        return await ask_structured(
            system_prompt=_system_prompt(language, native),
            prompt=json.dumps([_word_json(word) for word in words], ensure_ascii=False),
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
        logger.warning("Memory hooks failed (%s)", type(error).__name__)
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


def reject(word: Word) -> None:
    """The learner found the hook unhelpful: clear it so the background job writes another."""

    if not word.memory_hook:
        return
    word.rejected_hooks = [*word.rejected_hooks, word.memory_hook]
    word.memory_hook = "" if len(word.rejected_hooks) >= MAX_REJECTED else None


def _word_json(word: Word) -> dict:
    data = {"id": word.id, "word": word.lemma, "meaning": word.translation}
    if word.rejected_hooks:
        data["rejected"] = word.rejected_hooks
    return data


def _system_prompt(language: LanguageProfile, native: NativeLanguage) -> str:
    return f"""\
You help a learner of {language.name} whose language is {native.name} remember new words.
You get a JSON list of words. For each, return its id, an emoji and a memory hook.

- emoji: exactly one emoji that pictures the meaning. For abstract words, the closest image or feeling.
- hook: one short line in {native.name}, at most 12 words, that links the word's look or sound to its meaning,
  so the learner can get from one to the other. Use the strongest link that really exists:
  1. A word the learner surely knows with the same root: an international word or a borrowing in {native.name}
     (e.g. Greek πολύ "much" and poly- in polygon). Name that word.
  2. Otherwise a {native.name} word or name that sounds like most of the word, not just one syllable,
     tied to the meaning in one concrete scene.
  If neither link is strong and obvious, return an empty hook: no hook is better than a far-fetched one.
- Avoid puns on a single syllable, chains of unrelated images, spelled-out pronunciations, restating the
  translation, grammar, and invented etymologies.
- "rejected": hooks the learner found unhelpful. Don't reuse their idea: find a different link, or leave the
  hook empty.
"""
