"""Example sentences for words that have none.

A background job looks in Tatoeba first (free, real sentences) and has the AI write examples
for words Tatoeba lacks, newest words first. `Word.examples_checked` means "don't try again",
so a word the AI skips costs one request only.
"""

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel, Field

from language_learning_bot.config import settings
from language_learning_bot.db.session import SessionLocal
from language_learning_bot.languages import NATIVE_LANGUAGES, STUDY_LANGUAGES
from language_learning_bot.languages.base import LanguageProfile, NativeLanguage
from language_learning_bot.models.word import Word
from language_learning_bot.repositories.words import WordRepository
from language_learning_bot.services.cards.generator import CardGenerationError, ask_structured
from language_learning_bot.services.cards.models import Example
from language_learning_bot.services.dictionary.sentences import SentenceIndex
from language_learning_bot.services.dictionary.store import DictionaryStore

logger = logging.getLogger(__name__)

BATCH_SIZE = 20
TIMEOUT_SECONDS = 180


class WordExamples(BaseModel):
    id: int = Field(description="The word's id, as given")
    examples: list[Example] = Field(description="2 short, natural sentences (A2–B1 level) using the word in that meaning")


class ExamplesResponse(BaseModel):
    words: list[WordExamples]


class ExampleSource(Protocol):
    async def examples(self, words: list[Word], language: LanguageProfile, native: NativeLanguage) -> ExamplesResponse:
        """Raises CardGenerationError on technical failure."""


class AgentExampleSource:

    async def examples(self, words: list[Word], language: LanguageProfile, native: NativeLanguage) -> ExamplesResponse:
        return await ask_structured(
            system_prompt=_system_prompt(language, native),
            prompt=json.dumps(
                [{"id": word.id, "word": word.lemma, "meaning": word.translation} for word in words],
                ensure_ascii=False,
            ),
            response_model=ExamplesResponse,
            model=settings.hook_model,
            effort=settings.hook_effort,
            timeout_seconds=TIMEOUT_SECONDS,
            label=f"examples for {len(words)} words",
        )


@dataclass
class ExampleFinder:
    sentences: dict[str, SentenceIndex]
    dictionaries: dict[str, DictionaryStore]
    ai: ExampleSource | None = None  # None: Tatoeba only

    async def fill_next_batch(self) -> int:
        """Handle the next unchecked words; returns how many were marked as checked."""

        async with SessionLocal() as session:
            unchecked = await WordRepository(session).with_unchecked_examples(BATCH_SIZE)
        if not unchecked:
            return 0

        found: dict[int, list[Example]] = {}
        without = []
        done = []
        for word in unchecked:
            if word.examples:
                done.append(word)
                continue
            # Dictionary and sentence lookups are blocking SQLite calls
            examples = await asyncio.to_thread(self._from_tatoeba, word)
            if examples:
                found[word.id] = examples
                done.append(word)
            else:
                without.append(word)

        written, asked = await self._from_ai(without)
        found |= written
        done += asked

        await _save(done, found)
        return len(done)

    def _from_tatoeba(self, word: Word) -> list[Example]:
        index = self.sentences.get(word.language)
        # Tatoeba's translations are in the language the dictionary uses
        translated = STUDY_LANGUAGES[word.language].dictionary_translation_language == word.native_language
        if index is None or not translated:
            return []

        store = self.dictionaries.get(word.language)
        forms = store.word_forms(word.lemma, word.part_of_speech) if store else set()
        return index.find(forms | {word.lemma})

    async def _from_ai(self, words: list[Word]) -> tuple[dict[int, list[Example]], list[Word]]:
        """(examples by word id, words that are now done). One call, for one language pair."""

        if not words:
            return {}, []
        if self.ai is None:
            return {}, words

        first = words[0]
        batch = [
            word for word in words
            if (word.language, word.native_language) == (first.language, first.native_language)
        ]
        try:
            response = await self.ai.examples(
                batch, STUDY_LANGUAGES[first.language], NATIVE_LANGUAGES[first.native_language],
            )
        except CardGenerationError as error:
            # Not marked as checked: the same words come up on the next run
            logger.warning("Example sentences failed (%s)", type(error).__name__)
            return {}, []

        return {item.id: item.examples for item in response.words}, batch


async def _save(words: list[Word], examples: dict[int, list[Example]]) -> None:
    async with SessionLocal() as session:
        for word in words:
            saved = await session.get(Word, word.id)
            if saved is None:
                continue  # Deleted in the meantime
            saved.examples_checked = True
            if word.id in examples:
                saved.examples = [example.model_dump() for example in examples[word.id]]
        await session.commit()


def _system_prompt(language: LanguageProfile, native: NativeLanguage) -> str:
    return f"""\
You write example sentences for a learner of {language.name} whose language is {native.name}.
You get a JSON list of words with their meanings. For each, return its id and 2 short, natural sentences
in {language.name} (A2–B1 level, at most 10 words) using the word in that meaning.

- text: the sentence in {language.name}.
- translation: its {native.name} translation.
- word_form: the exact text of the word as it appears in the sentence, inflected if it is inflected there.
"""
