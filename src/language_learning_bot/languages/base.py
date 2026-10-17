from abc import ABC, abstractmethod
from dataclasses import dataclass
from html import escape

from pydantic import BaseModel

from language_learning_bot.services.cards.models import CardData


@dataclass(frozen=True)
class NativeLanguage:
    code: str
    name: str
    flag: str

    @property
    def label(self) -> str:
        return f"{self.flag} {self.name}"


@dataclass(frozen=True)
class EditableField:
    key: str    # "translation" or a key in CardData.forms
    label: str  # button text


TRANSLATION = EditableField("translation", "Translation")


class InvalidEdit(Exception):
    """The value the user sent can't be put into that field."""


class InvalidInput(Exception):
    """The text the user sent couldn't be turned into a card."""

    def __init__(self, message: str, suggestions: list[str] | None = None):
        super().__init__(message)
        self.message = message
        self.suggestions = suggestions or []


class LanguageProfile(ABC):
    """Everything language-specific about cards: LLM prompt, response schema, rendering."""

    code: str
    name: str
    flag: str

    # Wiktionary extract (kaikki.org JSONL) used to build the offline dictionary
    kaikki_url: str | None = None

    @property
    def label(self) -> str:
        return f"{self.flag} {self.name}"

    def card_from_wiktionary(self, entry: dict) -> CardData | None:
        """Convert one kaikki.org entry to a card; None if it isn't a headword (e.g. an inflected form)."""
        raise NotImplementedError(f"No dictionary support for {self.name}")

    def editable_fields(self, card: CardData) -> list[EditableField]:
        """Parts of the card the user can change by hand."""
        return [TRANSLATION]

    def field_value(self, card: CardData, key: str) -> str | None:
        if key == TRANSLATION.key:
            return card.translation
        value = card.forms.get(key)
        return value if isinstance(value, str) else None

    def apply_edit(self, card: CardData, key: str, value: str) -> CardData:
        """Card with `key` set to the user's `value`. Raises InvalidEdit."""
        if key == TRANSLATION.key:
            if not value:
                raise InvalidEdit("The translation can't be empty.")
            return card.model_copy(update={"translation": value})
        raise InvalidEdit(f"Can't edit {key}.")

    @property
    @abstractmethod
    def response_model(self) -> type[BaseModel]:
        """Pydantic model the LLM must fill in (sent as a JSON schema)."""

    @abstractmethod
    def system_prompt(self, native: NativeLanguage) -> str:
        ...

    @abstractmethod
    def to_card(self, response: BaseModel) -> CardData:
        """Convert a validated LLM response to a card. Raises InvalidInput."""

    @abstractmethod
    def render(self, card: CardData) -> str:
        """Telegram HTML for a card."""

    def split_article(self, text: str) -> tuple[str | None, str]:
        """("the", "road") from "the road"; (None, text) for languages without articles."""
        return None, text

    def headword(self, card: CardData) -> str:
        """How the word is shown on its own, e.g. with an article for nouns."""
        return card.lemma

    def render_front(self, card: CardData, recall: bool) -> str:
        """Telegram HTML for the question side of a flashcard.

        recall=False: show the word, the learner recalls the meaning.
        recall=True: show the meaning, the learner recalls the word.
        """
        if recall:
            return f"<b>{escape(card.translation)}</b> · <i>{card.part_of_speech.value}</i>"
        return f"<b>{escape(self.headword(card))}</b> · <i>{card.part_of_speech.value}</i>"
