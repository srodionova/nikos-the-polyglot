import unicodedata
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
    # WikDict English -> study language dictionary (SQLite), for adding words by their translation
    translations_url: str | None = None

    @property
    def label(self) -> str:
        return f"{self.flag} {self.name}"

    def is_written_in(self, text: str) -> bool:
        """True if `text` is in this language's script; otherwise it's taken as a translation to look up."""
        return True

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

    def pos_label(self, card: CardData) -> str:
        """Part of speech as shown next to the word, e.g. "noun, f." where gender matters."""
        return card.part_of_speech.value

    def answer_forms(self, card: CardData) -> str | None:
        """One compact line of the forms worth memorizing, for the back of a review card."""
        return None

    def render_answer(self, card: CardData, recall: bool, native: NativeLanguage) -> str:
        """Telegram HTML for the back of a review card.

        Unlike render() (a dictionary entry), it leads with the side the learner had to
        recall, bold on a line of its own, and marks the stressed letter for spelling.
        (Not a quote block: Telegram draws those in a smaller font, so the answer got skipped.)
        """
        word = f"<b>{mark_stress(self.headword(card))}</b>"
        meaning = escape(card.translation, quote=False)
        pos = f"<i>{escape(self.pos_label(card))}</i>"

        if recall:
            lines = [f"{native.flag} {meaning} · {pos}", "", f"👉 {self.flag} {word}"]
        else:
            lines = [f"{self.flag} {word} · {pos}", "", f"👉 {native.flag} <b>{meaning}</b>"]

        forms = self.answer_forms(card)
        if forms:
            lines += ["", f"📚 {forms}"]

        for example in card.examples:
            lines += [
                "",
                f"💬 <i>{highlight(example.text, example.word_form)}</i>",
                f"      ↳ {escape(example.translation, quote=False)}",
            ]

        if card.notes:
            lines += ["", f"💡 {escape(card.notes, quote=False)}"]

        return "\n".join(lines)

    def render_front(self, card: CardData, recall: bool) -> str:
        """Telegram HTML for the question side of a flashcard.

        recall=False: show the word, the learner recalls the meaning.
        recall=True: show the meaning, the learner recalls the word.
        """
        if recall:
            return f"<b>{escape(card.translation)}</b> · <i>{card.part_of_speech.value}</i>"
        return f"<b>{escape(self.headword(card))}</b> · <i>{card.part_of_speech.value}</i>"


_ACUTE = "́"  # combining acute: the Greek tonos and other stress marks


def mark_stress(text: str) -> str:
    """Escape `text` and underline each accented letter, so the stress stands out: θ<u>ά</u>λασσα."""
    marked = []
    for char in text:
        escaped = escape(char, quote=False)
        marked.append(f"<u>{escaped}</u>" if _ACUTE in unicodedata.normalize("NFD", char) else escaped)
    return "".join(marked)


def highlight(text: str, word_form: str) -> str:
    """Escape `text` and bold the first occurrence of `word_form`."""
    start = text.find(word_form) if word_form else -1
    if start == -1:
        return escape(text, quote=False)

    end = start + len(word_form)
    return f"{escape(text[:start], quote=False)}<b>{escape(word_form, quote=False)}</b>{escape(text[end:], quote=False)}"
