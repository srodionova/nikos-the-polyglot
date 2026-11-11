"""Cards from the offline Wiktionary dictionary: free, instant, no LLM."""

import asyncio

from language_learning_bot.i18n import t
from language_learning_bot.languages.base import InvalidInput, LanguageProfile, NativeLanguage
from language_learning_bot.services.cards.generator import Lookup
from language_learning_bot.services.cards.models import CardData
from language_learning_bot.services.dictionary.store import DictionaryStore
from language_learning_bot.services.dictionary.translations import TranslationIndex

# Cards offered for a word typed in English
MAX_TRANSLATIONS = 5


def word_count(text: str) -> int:
    """Words in a phrase; hyphenated ones count apart (σιγά-σιγά is σιγά σιγά)."""
    return len(text.replace("-", " ").split())


class DictionaryCardGenerator:
    supports_feedback = False
    supports_regenerate = False
    can_describe_unknown_words = False

    def __init__(
        self,
        dictionaries: dict[str, DictionaryStore],
        translations: dict[str, TranslationIndex] | None = None,
    ):
        self.dictionaries = dictionaries
        # English -> study language, for words typed in English
        self.translations = translations or {}

    async def generate(
        self,
        text: str,
        language: LanguageProfile,
        native: NativeLanguage,
        previous: CardData | None = None,
        feedback: str | None = None,
    ) -> Lookup:

        store = self.dictionaries.get(language.code)
        if store is None:
            raise InvalidInput(t("lookup.not_installed", language=t(f"language.{language.code}"), code=language.code))

        if not language.is_written_in(text):
            return await self._lookup_translation(store, text, language, native)

        # SQLite calls are blocking; keep them off the event loop
        matches = await asyncio.to_thread(store.lookup, text)
        notice = None

        article, rest = language.split_article(text)
        if not matches and article:
            # "το σπίτι", "a dog": the word itself
            text = rest
            matches = await asyncio.to_thread(store.lookup, text)

        if not matches:
            # "took part" -> "take part"
            matches = await asyncio.to_thread(store.lookup_phrase, text)

        if not matches:
            # A phrase is never "closest" to a single word: "πήρα μέρος" isn't a typo of πειράζω
            matches = [
                match for match in await asyncio.to_thread(store.lookup_typo, text)
                if word_count(match.card.lemma) == word_count(text)
            ]
            notice = t("lookup.closest", text=text)

        if not matches:
            suggestions = await asyncio.to_thread(store.suggest, text)
            raise InvalidInput(t("lookup.not_found", text=text), suggestions)

        return Lookup([match.card for match in matches], notice)


    async def _lookup_translation(
        self,
        store: DictionaryStore,
        text: str,
        language: LanguageProfile,
        native: NativeLanguage,
    ) -> Lookup:
        """Cards for the words WikDict gives as translations of `text` (e.g. English input
        for Greek, Russian input for English), best first."""

        index = self.translations.get(language.code)
        if index is None:
            raise InvalidInput(t("lookup.no_translations", language=t(f"language.{language.code}"), code=language.code))

        words = await asyncio.to_thread(index.lookup, text)
        cards = []
        for word in words:
            # Only the word itself, accents included: not words that merely have it as a form,
            # nor ones spelled the same without accents (έδω "to eat" isn't εδώ "here")
            matches = await asyncio.to_thread(store.lookup, word)
            match = next((match for match in matches if match.is_lemma and match.form == word), None)
            if match is not None and match.card.lemma not in {card.lemma for card in cards}:
                cards.append(match.card)
            if len(cards) == MAX_TRANSLATIONS:
                break

        if not cards:
            # Translations the dictionary has no card for are still worth showing
            raise InvalidInput(t("lookup.no_word_for", language=t(f"language.{language.code}"), text=text), words)

        name = t(f"language.{language.code}")
        key = "lookup.found_one" if len(cards) == 1 else "lookup.found_many"
        return Lookup(cards, t(key, language=name, text=text))
