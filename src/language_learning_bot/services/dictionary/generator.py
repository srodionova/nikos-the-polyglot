"""Cards from the offline Wiktionary dictionary: free, instant, no LLM."""

import asyncio

from language_learning_bot.languages.base import InvalidInput, LanguageProfile, NativeLanguage
from language_learning_bot.services.cards.generator import CardGenerationError
from language_learning_bot.services.cards.models import CardData
from language_learning_bot.services.dictionary.store import DictionaryStore, Match

# Dictionaries are built from English Wiktionary
DICTIONARY_LANGUAGE = "en"


class DictionaryCardGenerator:
    supports_feedback = False
    supports_regenerate = False
    can_describe_unknown_words = False

    def __init__(self, dictionaries: dict[str, DictionaryStore]):
        self.dictionaries = dictionaries

    async def generate(
        self,
        text: str,
        language: LanguageProfile,
        native: NativeLanguage,
        previous: CardData | None = None,
        feedback: str | None = None,
    ) -> list[CardData]:

        store = self.dictionaries.get(language.code)
        if store is None:
            raise CardGenerationError(f"No dictionary installed for {language.name}")

        # SQLite calls are blocking; keep them off the event loop
        matches = await asyncio.to_thread(store.lookup, text)

        if not matches:
            suggestions = await asyncio.to_thread(store.suggest, text)
            raise InvalidInput(f"I couldn't find «{text}» in the dictionary.", suggestions)

        return [_with_notes(match, native) for match in matches]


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
