from collections.abc import Iterator
from functools import partial
from html import escape as html_escape
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from language_learning_bot.i18n import t
from language_learning_bot.languages import english_wiktionary
from language_learning_bot.languages.base import (
    LITERAL,
    TRANSLATION,
    EditableField,
    FormQuestion,
    InvalidEdit,
    InvalidInput,
    LanguageProfile,
    NativeLanguage,
    highlight,
)
from language_learning_bot.models.word import PartOfSpeech
from language_learning_bot.services.cards.models import CardData, Example

# Quotes don't need escaping in Telegram HTML text, and escaping them looks noisy
escape = partial(html_escape, quote=False)


class VerbForms(BaseModel):
    past: str = Field(description="Simple past, e.g. went, worked")
    past_participle: str = Field(description="Past participle, e.g. gone, worked")


class NounForms(BaseModel):
    plural: str | None = Field(description="Plural, e.g. children; null if the noun has no plural")


class AdjectiveForms(BaseModel):
    comparative: str | None = Field(description="One-word comparative (better, bigger); null if it's formed with 'more'")
    superlative: str | None = Field(description="One-word superlative (best, biggest); null if it's formed with 'most'")


class EnglishCardResponse(BaseModel):
    is_valid: bool = Field(description="False if the input is not a real English word/phrase and has no clear English equivalent")
    error: str | None = Field(description="If invalid: short explanation for the learner, in their language")
    suggestions: list[str] = Field(description="If invalid: likely intended English words (e.g. typo fixes); otherwise empty")
    input_analysis: str | None = Field(
        description="If the input was not the dictionary form, or not English: what it was, in the learner's language, "
                    "e.g. 'went — past tense of go'. Otherwise null"
    )
    lemma: str = Field(description="Dictionary form: go, child, good, give up")
    part_of_speech: Literal["noun", "verb", "adjective", "adverb", "other"]
    ipa: str | None = Field(description="British pronunciation in IPA between slashes, e.g. /ɡəʊ/")
    translation: str = Field(description="Concise translation in the learner's language, up to 3 meanings separated by commas")
    literal_meaning: str | None = Field(
        default=None,
        description="Only for idioms, whose words don't add up to the meaning: the word-for-word meaning in the "
                    "learner's language (for 'kick the bucket' in Russian: 'пнуть ведро'). Otherwise null"
    )
    verb_forms: VerbForms | None = Field(description="Only for verbs, otherwise null")
    noun_forms: NounForms | None = Field(description="Only for nouns, otherwise null")
    adjective_forms: AdjectiveForms | None = Field(description="Only for adjectives, otherwise null")
    examples: list[Example] = Field(description="2 short, natural example sentences (A2–B2 level) using the word")


# Keys match the verb forms stored on cards (see VerbForms)
_VERB_FIELDS = [
    EditableField("past", "Past"),
    EditableField("past_participle", "Past participle"),
]
_CLEAR_VALUES = {"-", "—", "–"}
# Typed before a word without changing it: "to go", "a dog"
_ARTICLES = {"to", "a", "an", "the"}

_FORM_KEYS = {
    PartOfSpeech.VERB: ("past", "past_participle"),
    PartOfSpeech.NOUN: ("plural",),
    PartOfSpeech.ADJECTIVE: ("comparative", "superlative"),
}


class English(LanguageProfile):
    code = "en"
    name = "English"
    flag = "🇬🇧"
    dictionary_sources = {
        "ruwiktionary": "https://kaikki.org/ruwiktionary/%D0%90%D0%BD%D0%B3%D0%BB%D0%B8%D0%B9%D1%81%D0%BA%D0%B8%D0%B9/"
                        "kaikki.org-dictionary-%D0%90%D0%BD%D0%B3%D0%BB%D0%B8%D0%B9%D1%81%D0%BA%D0%B8%D0%B9.jsonl.gz",
        "kaikki": "https://kaikki.org/dictionary/English/kaikki.org-dictionary-English.jsonl.gz",
    }
    dictionary_translation_language = "ru"
    # Russian -> English, for words typed in Russian
    translations_url = "https://download.wikdict.com/dictionaries/sqlite/2/ru-en.sqlite3"
    tatoeba_codes = ("eng", "rus")
    kelly_url = "https://ssharoff.github.io/kelly/en_m3.xls"
    voice = "Daniel"
    form_example = ("went", "go")
    translation_example = ("собака", "dog")

    def is_written_in(self, text: str) -> bool:
        return any("a" <= char <= "z" for char in text.lower())

    def dictionary_entries(self, sources: dict[str, Path]) -> Iterator[dict]:
        return english_wiktionary.merge_sources(sources["ruwiktionary"], sources["kaikki"])

    def card_from_wiktionary(self, entry: dict) -> CardData | None:
        return english_wiktionary.card_from_entry(entry)

    def wiktionary_forms(self, entry: dict) -> list[tuple[str, list[str]]]:
        return english_wiktionary.lookup_forms(entry)

    def pronunciation(self, card: CardData) -> str | None:
        return card.forms.get("ipa")

    def editable_fields(self, card: CardData) -> list[EditableField]:
        if card.part_of_speech is PartOfSpeech.VERB:
            return [TRANSLATION, *_VERB_FIELDS]
        return [TRANSLATION]

    def apply_edit(self, card: CardData, key: str, value: str) -> CardData:
        if key not in {field.key for field in _VERB_FIELDS}:
            return super().apply_edit(card, key, value)

        forms = dict(card.forms)
        if value in _CLEAR_VALUES:
            forms.pop(key, None)
        else:
            forms[key] = value
        return card.model_copy(update={"forms": forms})

    def form_questions(self, card: CardData) -> list[FormQuestion]:
        # worked, dogs: nothing to learn; irregular forms and spelling changes are what's worth drilling
        regular = {card.lemma + ending for ending in ("s", "es", "d", "ed")}
        return [
            FormQuestion(t(f"form.{key}").capitalize(), card.forms[key])
            for key in _FORM_KEYS.get(card.part_of_speech, ())
            if card.forms.get(key) and card.forms[key] not in regular
        ]

    def answer_forms(self, card: CardData) -> str | None:
        keys = _FORM_KEYS.get(card.part_of_speech, ())
        shown = [f"{escape(card.forms[key])} <i>({t(f'form.{key}')})</i>" for key in keys if card.forms.get(key)]
        return " · ".join(shown) or None

    @property
    def response_model(self) -> type[BaseModel]:
        return EnglishCardResponse

    def system_prompt(self, native: NativeLanguage) -> str:
        return f"""\
You create vocabulary flashcards for a learner of English whose language is {native.name}.
The learner sends one English word or short phrase, in any form. Build a card for its dictionary form.

Dictionary forms: verbs in the base form without "to" (go), nouns in the singular (child),
adjectives in the positive degree (good). Phrasal verbs and idioms keep their usual form (give up).

The learner relies on the forms to memorize grammar, so they must be correct, especially irregular ones
(go — went — gone, child — children, good — better — best).

Fixed expressions, collocations and idioms (παίρνω μέρος, take part, kick the bucket) get a card of their own: never
reduce them to their main word. Give the whole expression in its dictionary form, with the verb as above
(took part -> take part, past took part), and the verb's forms for the whole expression. Phrases that work as no single part of speech are "other".

Write translation, error, input_analysis and example translations in {native.name}.
Translate verbs with the {native.name} infinitive.

If the input is a {native.name} word rather than English, make the card for its most common English equivalent
and mention that in input_analysis. If the input is misspelled English, make the card for the obvious intended
word and mention the correction in input_analysis. Only set is_valid to false when there is no reasonable
interpretation.

Fill only the forms object matching the part of speech; leave the others null. In examples, word_form must be the
exact text of the word as it appears in the sentence.
"""

    def to_card(self, response: EnglishCardResponse) -> CardData:
        if not response.is_valid:
            raise InvalidInput(
                response.error or t("lookup.not_english"),
                response.suggestions,
            )

        part_of_speech = PartOfSpeech(response.part_of_speech)
        forms_by_pos = {
            PartOfSpeech.VERB: response.verb_forms,
            PartOfSpeech.NOUN: response.noun_forms,
            PartOfSpeech.ADJECTIVE: response.adjective_forms,
        }
        forms_model = forms_by_pos.get(part_of_speech)
        forms = {key: value for key, value in (forms_model.model_dump() if forms_model else {}).items() if value}
        if response.ipa:
            forms["ipa"] = response.ipa
        if response.literal_meaning:
            forms[LITERAL] = response.literal_meaning

        return CardData(
            lemma=response.lemma,
            part_of_speech=part_of_speech,
            translation=response.translation,
            forms=forms,
            examples=response.examples,
        )

    def split_article(self, text: str) -> tuple[str | None, str]:
        first, _, rest = text.partition(" ")
        if rest and first.lower() in _ARTICLES:
            return first.lower(), rest
        return None, text

    def render(self, card: CardData) -> str:
        ipa = self.pronunciation(card)
        lines = [
            f"<b>{escape(card.lemma)}</b>{f' {escape(ipa)}' if ipa else ''} · <i>{self.pos_label(card)}</i>",
            escape(card.translation),
        ]
        literal = self.literal_line(card)
        if literal:
            lines.append(literal)

        forms = self.answer_forms(card)
        if forms:
            lines += ["", forms]

        if card.examples:
            lines.append("")
            for example in card.examples:
                lines.append(f"📝 <i>{highlight(example.text, example.word_form)}</i>")
                if example.translation:
                    lines.append(f"     {escape(example.translation)}")

        return "\n".join(lines)
