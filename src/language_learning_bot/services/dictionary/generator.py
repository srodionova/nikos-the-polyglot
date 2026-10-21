"""Cards from the offline Wiktionary dictionary: free, instant, no LLM."""

import asyncio

from language_learning_bot.languages.base import InvalidInput, LanguageProfile, NativeLanguage
from language_learning_bot.services.cards.generator import CardGenerationError, Lookup
from language_learning_bot.services.cards.models import CardData
from language_learning_bot.services.dictionary.store import DictionaryStore, Match
from language_learning_bot.services.dictionary.translations import TranslationIndex

# Dictionaries are built from English Wiktionary
DICTIONARY_LANGUAGE = "en"

# Cards offered for a word typed in English
MAX_TRANSLATIONS = 5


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
            raise CardGenerationError(f"No dictionary installed for {language.name}")

        if not language.is_written_in(text):
            return await self._lookup_english(store, text, language, native)

        # SQLite calls are blocking; keep them off the event loop
        matches = await asyncio.to_thread(store.lookup, text)
        notice = None

        if not matches:
            matches = await asyncio.to_thread(store.lookup_typo, text)
            notice = f"🔤 «{text}» isn't in the dictionary, so here's the closest match."

        if not matches:
            suggestions = await asyncio.to_thread(store.suggest, text)
            raise InvalidInput(f"I couldn't find «{text}» in the dictionary.", suggestions)

        return Lookup([_with_notes(match, native) for match in matches], notice)


    async def _lookup_english(
        self,
        store: DictionaryStore,
        text: str,
        language: LanguageProfile,
        native: NativeLanguage,
    ) -> Lookup:
        """Cards for the words WikDict gives as translations of the English `text`, best first."""

        index = self.translations.get(language.code)
        if index is None:
            raise InvalidInput(
                f"To add words in English, download the English–{language.name} dictionary: "
                f"uv run import-dictionary {language.code}"
            )

        words = await asyncio.to_thread(index.lookup, text)
        cards = []
        for word in words:
            # Only the word itself, accents included: not words that merely have it as a form,
            # nor ones spelled the same without accents (έδω "to eat" isn't εδώ "here")
            matches = await asyncio.to_thread(store.lookup, word)
            match = next((match for match in matches if match.is_lemma and match.form == word), None)
            if match is not None and match.card.lemma not in {card.lemma for card in cards}:
                cards.append(_with_notes(match, native))
            if len(cards) == MAX_TRANSLATIONS:
                break

        if not cards:
            # Translations the dictionary has no card for are still worth showing
            raise InvalidInput(f"I couldn't find a {language.name} word for «{text}» in the dictionary.", words)

        noun = "word" if len(cards) == 1 else "words"
        return Lookup(cards, f"🔎 {language.name} {noun} for «{text}»")


def _with_notes(match: Match, native: NativeLanguage) -> CardData:
    card = match.card
    notes = []

    if not match.is_lemma:
        what = match.description or "a form"
        notes.append(f"{match.form} — {what} of {card.lemma}")

    if native.code != DICTIONARY_LANGUAGE:
        notes.append("Translation is in English: the dictionary only has English translations.")

    if not notes:
        return card

    return card.model_copy(update={"notes": "\n".join(notes)})
