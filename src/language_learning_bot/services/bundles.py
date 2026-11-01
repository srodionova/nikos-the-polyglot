"""Topic bundles: a list of words for a topic ("top 50 slang words", "kitchen") added in one go.

The AI picks the words, with the translation and an example that fit the topic (one call for
the whole list). The offline dictionary, when it has a word, adds its forms and pronunciation.
"""

import re
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from language_learning_bot.config import settings
from language_learning_bot.languages.base import LanguageProfile, NativeLanguage
from language_learning_bot.models.word import PartOfSpeech
from language_learning_bot.services.cards.generator import ask_structured
from language_learning_bot.services.cards.models import CardData, Example
from language_learning_bot.services.dictionary.store import DictionaryStore

DEFAULT_SIZE = 30
MIN_SIZE = 5
MAX_SIZE = 100

# A 100-word list takes the AI a while
TIMEOUT_SECONDS = 300

_NUMBER = re.compile(r"\b(\d+)\b")


class BundleWord(BaseModel):
    word: str = Field(description="Dictionary form, spelled as a learner would look it up")
    part_of_speech: Literal["noun", "verb", "adjective", "adverb", "other"]
    translation: str = Field(description="Short translation in the learner's language, for the meaning that fits the topic")
    example: Example | None = Field(description="One short natural sentence using the word in that meaning")


class BundleResponse(BaseModel):
    title: str = Field(description="Short title for the list in the learner's language, e.g. 'Slang: top 50'")
    words: list[BundleWord]


@dataclass
class Bundle:
    title: str
    cards: list[CardData]


class BundleSource(Protocol):
    async def word_list(self, topic: str, size: int, language: LanguageProfile, native: NativeLanguage) -> BundleResponse:
        """Raises CardGenerationError on technical failure."""


class AgentBundleSource:

    async def word_list(self, topic: str, size: int, language: LanguageProfile, native: NativeLanguage) -> BundleResponse:
        return await ask_structured(
            system_prompt=_system_prompt(language, native),
            prompt=f"Topic: {topic}\nNumber of words: {size}",
            response_model=BundleResponse,
            model=settings.card_model,
            effort=settings.card_effort,
            timeout_seconds=TIMEOUT_SECONDS,
            label=f"word list for {topic!r}",
        )


def bundle_size(topic: str) -> int:
    """How many words the topic asks for ("top 50 slang words" -> 50), within limits."""
    match = _NUMBER.search(topic)
    if match is None:
        return DEFAULT_SIZE
    return max(MIN_SIZE, min(MAX_SIZE, int(match.group(1))))


def build_bundle(response: BundleResponse, store: DictionaryStore | None) -> Bundle:
    """Cards for the AI's words: its translation and example (they fit the topic), plus the
    dictionary's forms and pronunciation when the dictionary has the word."""

    cards: list[CardData] = []
    for item in response.words:
        part_of_speech = PartOfSpeech(item.part_of_speech)
        examples = [item.example] if item.example else []
        entry = _dictionary_card(store, item.word, part_of_speech) if store else None

        if entry is not None:
            # The dictionary's own examples may show another meaning ("a cool, dry place" for slang "cool")
            card = entry.model_copy(update={
                "translation": item.translation,
                "examples": examples or entry.examples,
                "notes": None,
            })
        else:
            card = CardData(lemma=item.word, part_of_speech=part_of_speech, translation=item.translation, examples=examples)

        if (card.lemma, card.part_of_speech) not in {(c.lemma, c.part_of_speech) for c in cards}:
            cards.append(card)

    return Bundle(response.title, cards)


def _dictionary_card(store: DictionaryStore, word: str, part_of_speech: PartOfSpeech) -> CardData | None:
    """The dictionary entry for exactly this word (accents included), same part of speech preferred."""
    entries = [match.card for match in store.lookup(word, limit=10) if match.is_lemma and match.form == word]
    same_pos = [card for card in entries if card.part_of_speech == part_of_speech]
    return (same_pos or entries or [None])[0]


def _system_prompt(language: LanguageProfile, native: NativeLanguage) -> str:
    return f"""\
You make topic vocabulary lists for a learner of {language.name} whose language is {native.name}.
The learner names a topic and how many words they want. Return that many words or phrases (fewer only if the
topic really has fewer), the most useful and common ones first, without duplicates.

- word: the dictionary form in {language.name} (verbs as in a dictionary, nouns in the singular without an article,
  adjectives in the masculine/positive form); fixed phrases and idioms as they are usually written.
- translation: short, in {native.name}, for the meaning that fits the topic.
- example: one short, natural sentence (A2–B2 level) using the word in that meaning, with a {native.name} translation;
  word_form is the exact text of the word as it appears in the sentence.
- title: a short name for the list in {native.name}.
"""
