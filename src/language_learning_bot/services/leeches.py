"""Leeches: words that keep getting forgotten, however often they're reviewed.

A word counts as one when it was failed on MIN_FAIL_DAYS different days: failing it three
times in the first session is just learning. A background job has the AI rework the card with
a new memory hook, a simpler example and, when the learner has a look-alike word, a contrast
with it. If the word keeps failing, it gets another go after MIN_FAIL_DAYS more failed days.
"""

import json
import logging
from typing import Protocol

from pydantic import BaseModel, Field
from rapidfuzz.distance import OSA

from language_learning_bot.config import settings
from language_learning_bot.db.session import SessionLocal
from language_learning_bot.languages import NATIVE_LANGUAGES, STUDY_LANGUAGES
from language_learning_bot.languages.base import LanguageProfile, NativeLanguage
from language_learning_bot.models.word import Word
from language_learning_bot.repositories.reviews import ReviewRepository
from language_learning_bot.repositories.words import WordRepository
from language_learning_bot.services.cards.generator import CardGenerationError, ask_structured
from language_learning_bot.services.cards.models import Example

logger = logging.getLogger(__name__)

MIN_FAIL_DAYS = 3
BATCH_SIZE = 5
TIMEOUT_SECONDS = 180
MAX_LOOKALIKES = 3
LOOKALIKE_DISTANCE = 2


class LeechHelp(BaseModel):
    id: int = Field(description="The word's id, as given")
    hook: str = Field(description="A new, stronger memory image in the learner's language, at most 12 words")
    example: Example = Field(description="One very simple sentence (A1–A2) using the word in that meaning")
    contrast: str | None = Field(
        description="One short line in the learner's language telling the word apart from a look-alike; "
                    "null if it has none worth mentioning"
    )


class LeechResponse(BaseModel):
    words: list[LeechHelp]


class LeechSource(Protocol):
    async def help(self, words: list[dict], language: LanguageProfile, native: NativeLanguage) -> LeechResponse:
        """Raises CardGenerationError on technical failure."""


class AgentLeechSource:

    async def help(self, words: list[dict], language: LanguageProfile, native: NativeLanguage) -> LeechResponse:
        return await ask_structured(
            system_prompt=_system_prompt(language, native),
            prompt=json.dumps(words, ensure_ascii=False),
            response_model=LeechResponse,
            model=settings.hook_model,
            effort=settings.hook_effort,
            timeout_seconds=TIMEOUT_SECONDS,
            label=f"help with {len(words)} difficult words",
        )


async def fill_next_batch(source: LeechSource) -> int:
    """Rework the next leeches, all of one learner's language; returns how many were handled."""

    async with SessionLocal() as session:
        leeches = await ReviewRepository(session).leeches(MIN_FAIL_DAYS, BATCH_SIZE)
        if not leeches:
            return 0

        first = leeches[0][0]
        batch = [
            (word, days) for word, days in leeches
            if (word.user_id, word.language, word.native_language)
            == (first.user_id, first.language, first.native_language)
        ]
        others = await WordRepository(session).list_all(first.user_id, first.language)

    language = STUDY_LANGUAGES[first.language]
    prompt = [
        {
            "id": word.id,
            "word": word.lemma,
            "meaning": word.translation,
            "look_alikes": lookalikes(word, others, language),
        }
        for word, _ in batch
    ]

    try:
        response = await source.help(prompt, language, NATIVE_LANGUAGES[first.native_language])
    except CardGenerationError as error:
        # Nothing saved: the same words come up on the next run
        logger.warning("Help with leeches failed (%s)", type(error).__name__)
        return 0

    helped = {item.id: item for item in response.words}
    async with SessionLocal() as session:
        for word, days in batch:
            saved = await session.get(Word, word.id)
            if saved is None:
                continue  # Deleted in the meantime
            # Set even if the AI skipped it, so the word isn't asked about on every run
            saved.leech_fail_days = days
            item = helped.get(word.id)
            if item is not None:
                saved.memory_hook = item.hook.strip()
                saved.leech_hint = item.contrast.strip() if item.contrast else None
                saved.examples = [item.example.model_dump(), *word.examples[:1]]
        await session.commit()
    return len(batch)


def lookalikes(word: Word, others: list[Word], language: LanguageProfile) -> list[dict[str, str]]:
    """The learner's other words that sound most like `word`, closest first."""

    sound = language.sound_key(word.lemma)
    distances = [
        (OSA.distance(sound, language.sound_key(other.lemma)), other)
        for other in others
        if other.id != word.id
    ]
    close = sorted(
        (item for item in distances if item[0] <= LOOKALIKE_DISTANCE),
        key=lambda item: item[0],
    )
    return [{"word": other.lemma, "meaning": other.translation} for _, other in close[:MAX_LOOKALIKES]]


def _system_prompt(language: LanguageProfile, native: NativeLanguage) -> str:
    return f"""\
You help a learner of {language.name} whose language is {native.name} with words they keep forgetting.
You get a JSON list of words with their meanings and, if any, the learner's other words that look or sound similar.
For each, return its id and:

- hook: a new, vivid memory image in {native.name}, at most 12 words. Link how the word sounds or looks to its
  meaning, through a similar {native.name} word, a name, or a known root. Keep it friendly, and don't invent etymology.
- example: one very simple sentence in {language.name} (A1–A2, at most 8 words), with a {native.name} translation;
  word_form is the exact text of the word as it appears in the sentence.
- contrast: if a look-alike could really be confused with this word, one short line in {native.name} on how to tell
  them apart, naming both words. Otherwise null.
"""
