import gzip
import json
import unicodedata
from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass
from html import escape
from pathlib import Path

from pydantic import BaseModel

from language_learning_bot.i18n import t
from language_learning_bot.models.word import PartOfSpeech
from language_learning_bot.services.cards.models import CardData
from language_learning_bot.services.dictionary.normalize import normalize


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

# Key in CardData.forms: an idiom's word-for-word meaning, in the learner's language
LITERAL = "literal"


@dataclass(frozen=True)
class FormQuestion:
    """One form drill: "Past?" -> έγραψα."""

    label: str
    answer: str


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

    # Wiktionary extracts (kaikki.org JSONL.gz) the offline dictionary is built from, by name
    dictionary_sources: dict[str, str] = {}
    # Language of the translations in the offline dictionary (a NATIVE_LANGUAGES code)
    dictionary_translation_language: str = "en"
    # For /info: (inflected form, its dictionary form) and (a translation, the word it finds)
    form_example: tuple[str, str] = ("", "")
    translation_example: tuple[str, str] = ("", "")
    # WikDict English -> study language dictionary (SQLite), for adding words by their translation
    translations_url: str | None = None
    # Tatoeba language codes: (studied language, translations), for example sentences
    tatoeba_codes: tuple[str, str] | None = None
    # Where /suggest's words come from: a KELLY file in the data directory, a KELLY .xls online,
    # or a "word count" frequency list; the first one that's there is used
    kelly_file: str | None = None
    kelly_url: str | None = None
    frequency_url: str | None = None
    # macOS voice for `say`; None: no audio
    voice: str | None = None

    @property
    def label(self) -> str:
        return f"{self.flag} {self.name}"

    def is_written_in(self, text: str) -> bool:
        """True if `text` is in this language's script; otherwise it's taken as a translation to look up."""
        return True

    def card_from_wiktionary(self, entry: dict) -> CardData | None:
        """Convert one kaikki.org entry to a card; None if it isn't a headword (e.g. an inflected form)."""
        raise NotImplementedError(f"No dictionary support for {self.name}")

    def dictionary_entries(self, sources: dict[str, Path]) -> Iterator[dict]:
        """Entries to build the dictionary from (see dictionary_sources); by default every line of each source."""
        for path in sources.values():
            yield from read_jsonl(path)

    def sound_key(self, text: str) -> str:
        """Typo-matching key: spellings that sound the same get the same key. By default just
        lowercase without accents."""
        return normalize(text)

    def wiktionary_forms(self, entry: dict) -> list[tuple[str, list[str]]]:
        """(form, tags) an entry can be found by besides its lemma; by default its inflection table."""
        return [
            (form["form"], form.get("tags", []))
            for form in entry.get("forms", [])
            if form.get("source") in ("conjugation", "declension")
            and not {"table-tags", "inflection-template"} & set(form.get("tags", []))
        ]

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
                raise InvalidEdit(t("edit.empty_translation"))
            return card.model_copy(update={"translation": value})
        raise InvalidEdit(t("edit.not_editable", field=key))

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
        """Part of speech as shown next to the word, e.g. "noun, f." where gender matters.
        Set phrases show as "phrase", idioms (whose words don't add up to the meaning) as "idiom"."""
        label = t(f"pos.{card.part_of_speech.value}")
        is_other = card.part_of_speech is PartOfSpeech.OTHER
        if card.forms.get(LITERAL):
            return t("pos.idiom") if is_other else f"{label}, {t('pos.idiom')}"
        if is_other and " " in card.lemma.strip():
            return t("pos.phrase")
        return label

    def literal_line(self, card: CardData) -> str | None:
        """An idiom's word-for-word meaning, e.g. kick the bucket: literally "пнуть ведро"."""
        literal = card.forms.get(LITERAL)
        return f"🔍 {t('card.literally', text=escape(literal, quote=False))}" if literal else None

    def pronunciation(self, card: CardData) -> str | None:
        """Transcription shown next to the word, e.g. /ɡəʊ/; None where spelling is enough."""
        return None

    def answer_forms(self, card: CardData) -> str | None:
        """One compact line of the forms worth memorizing, for the back of a review card."""
        return None

    def form_questions(self, card: CardData) -> list[FormQuestion]:
        """Forms of the word worth drilling; empty when it has none (/practice falls back to typing)."""
        return []

    def render_answer(self, card: CardData, recall: bool, native: NativeLanguage) -> str:
        """Telegram HTML for the back of a review card.

        Unlike render() (a dictionary entry), it leads with the side the learner had to
        recall, bold on a line of its own, and marks the stressed letter for spelling.
        Notes stay in the dictionary view: here they only compete with the word. The memory
        hook and the examples come before the forms, so they get read while the word is fresh.
        (Not a quote block: Telegram draws those in a smaller font, so the answer got skipped.)
        """
        word = f"<b>{mark_stress(self.headword(card))}</b>"
        ipa = self.pronunciation(card)
        if ipa:
            word += f" {escape(ipa, quote=False)}"
        meaning = escape(card.translation, quote=False)
        pos = f"<i>{escape(self.pos_label(card))}</i>"
        emoji = f"{escape(card.emoji, quote=False)} " if card.emoji else ""

        if recall:
            lines = [f"{native.flag} {meaning} · {pos}", "", f"{emoji}👉 {self.flag} {word}"]
        else:
            lines = [f"{self.flag} {word} · {pos}", "", f"{emoji}👉 {native.flag} <b>{meaning}</b>"]

        literal = self.literal_line(card)
        if literal:
            lines.append(literal)

        if card.memory_hook:
            lines += ["", f"🧠 {escape(card.memory_hook, quote=False)}"]

        if card.leech_hint:
            lines += ["", f"🩹 {escape(card.leech_hint, quote=False)}"]

        for example in card.examples:
            lines += [
                "",
                f"💬 <i>{highlight(example.text, example.word_form)}</i>",
            ]
            if example.translation:
                lines.append(f"      ↳ {escape(example.translation, quote=False)}")

        forms = self.answer_forms(card)
        if forms:
            lines += ["", f"📚 {forms}"]

        return "\n".join(lines)

    def render_front(self, card: CardData, recall: bool) -> str:
        """Telegram HTML for the question side of a flashcard.

        recall=False: show the word, the learner recalls the meaning.
        recall=True: show the meaning, the learner recalls the word.
        """
        if recall:
            return f"<b>{escape(card.translation)}</b> · <i>{self.pos_label(card)}</i>"
        return f"<b>{escape(self.headword(card))}</b> · <i>{self.pos_label(card)}</i>"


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


def read_jsonl(path: Path) -> Iterator[dict]:
    """Entries of a kaikki.org .jsonl.gz file."""
    with gzip.open(path, "rt", encoding="utf-8") as lines:
        for line in lines:
            yield json.loads(line)
