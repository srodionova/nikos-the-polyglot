from functools import partial
from html import escape as html_escape
from typing import Literal

from pydantic import BaseModel, Field

from language_learning_bot.i18n import t
from language_learning_bot.languages import greek_wiktionary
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
from language_learning_bot.languages.wiktionary import is_form_entry
from language_learning_bot.models.word import PartOfSpeech
from language_learning_bot.services.cards.models import CardData, Example
from language_learning_bot.services.dictionary import normalize

# Quotes don't need escaping in Telegram HTML text, and escaping them looks noisy
escape = partial(html_escape, quote=False)


class VerbForms(BaseModel):
    present: str = Field(description="1st person singular present, the dictionary form, e.g. γράφω")
    aorist: str = Field(description="1st person singular simple past (aorist), e.g. έγραψα")
    future: str = Field(description="1st person singular simple future with θα, e.g. θα γράψω")


class NounForms(BaseModel):
    gender: Literal["masculine", "feminine", "neuter"]
    nominative_singular: str = Field(description="With definite article, e.g. ο δρόμος")
    genitive_singular: str | None = Field(description="With definite article, e.g. του δρόμου; null if not used")
    nominative_plural: str | None = Field(description="With definite article, e.g. οι δρόμοι; null if no plural")


class GenderForms(BaseModel):
    nom_sg: str
    acc_sg: str
    nom_pl: str
    acc_pl: str


class AdjectiveForms(BaseModel):
    masculine: GenderForms
    feminine: GenderForms
    neuter: GenderForms


class GreekCardResponse(BaseModel):
    is_valid: bool = Field(description="False if the input is not a real Greek word/phrase and has no clear Greek equivalent")
    error: str | None = Field(description="If invalid: short explanation for the learner, in their language")
    suggestions: list[str] = Field(description="If invalid: likely intended Greek words (e.g. typo fixes); otherwise empty")
    input_analysis: str | None = Field(
        description="If the input was not the dictionary form, or not Greek: what it was, in the learner's language, "
                    "e.g. 'έγραψα — aorist, 1st person singular of γράφω'. Otherwise null"
    )
    lemma: str = Field(description="Dictionary form without article, e.g. γράφω, δρόμος, καλός")
    part_of_speech: Literal["noun", "verb", "adjective", "adverb", "other"]
    translation: str = Field(description="Concise translation in the learner's language, up to 3 meanings separated by commas")
    literal_meaning: str | None = Field(
        default=None,
        description="Only for idioms, whose words don't add up to the meaning: the word-for-word meaning in the "
                    "learner's language (for 'kick the bucket' in Russian: 'пнуть ведро'). Otherwise null"
    )
    verb_forms: VerbForms | None = Field(description="Only for verbs, otherwise null")
    noun_forms: NounForms | None = Field(description="Only for nouns, otherwise null")
    adjective_forms: AdjectiveForms | None = Field(description="Only for adjectives, otherwise null")
    examples: list[Example] = Field(description="2 short, natural example sentences (A2–B1 level) using the word")


_GENDERS = ("masculine", "feminine", "neuter")

# Keys match the verb forms stored on cards (see VerbForms)
_VERB_FIELDS = [
    EditableField("present", "Present"),
    EditableField("aorist", "Past"),
    EditableField("future", "Future"),
]
_CLEAR_VALUES = {"-", "—", "–"}
# Stored noun forms carry their article, in the genitive too
_ARTICLES = {"ο", "η", "το", "οι", "τα", "του", "της", "των"}


class Greek(LanguageProfile):
    code = "el"
    name = "Greek"
    flag = "🇬🇷"
    dictionary_sources = {"kaikki": "https://kaikki.org/dictionary/Greek/kaikki.org-dictionary-Greek.jsonl.gz"}
    translations_url = "https://download.wikdict.com/dictionaries/sqlite/2/en-el.sqlite3"
    tatoeba_codes = ("ell", "eng")
    kelly_file = "KELLY_EL.xlsx"
    frequency_url = "https://raw.githubusercontent.com/hermitdave/FrequencyWords/master/content/2018/el/el_50k.txt"
    voice = "Melina"
    form_example = ("έγραψα", "γράφω")
    translation_example = ("sea", "θάλασσα")

    def is_written_in(self, text: str) -> bool:
        # Greek and Coptic, Greek Extended
        return any("\u0370" <= char <= "\u03ff" or "\u1f00" <= char <= "\u1fff" for char in text)

    def sound_key(self, text: str) -> str:
        # ι/η/υ/ει/οι, ο/ω, ε/αι and doubled consonants sound the same
        return normalize.sound_key(text)

    def card_from_wiktionary(self, entry: dict) -> CardData | None:
        if is_form_entry(entry):
            return None
        return greek_wiktionary.card_from_entry(entry)

    def editable_fields(self, card: CardData) -> list[EditableField]:
        if card.part_of_speech is PartOfSpeech.VERB:
            return [TRANSLATION, *_VERB_FIELDS]
        return [TRANSLATION]

    def apply_edit(self, card: CardData, key: str, value: str) -> CardData:
        if key not in {field.key for field in _VERB_FIELDS}:
            return super().apply_edit(card, key, value)

        forms = dict(card.forms)

        if value in _CLEAR_VALUES:
            if key == "present":
                raise InvalidEdit(t("edit.present_required"))
            forms.pop(key, None)
            return card.model_copy(update={"forms": forms})

        if key == "future" and not value.startswith("θα "):
            value = f"θα {value}"

        forms[key] = value
        update = {"forms": forms}
        if key == "present":
            # The present is the verb's dictionary form: keep the lemma in sync for duplicate checks
            update["lemma"] = value
        return card.model_copy(update=update)

    @property
    def response_model(self) -> type[BaseModel]:
        return GreekCardResponse

    def system_prompt(self, native: NativeLanguage) -> str:
        return f"""\
You create vocabulary flashcards for a learner of Modern Greek whose language is {native.name}.
The learner sends one Greek word or short phrase, in any inflected form. Build a card for its dictionary form.

Dictionary forms (Modern Greek has no infinitive):
- verbs: 1st person singular present (γράφω; deponent verbs like έρχομαι keep the -μαι form)
- nouns: nominative singular
- adjectives: masculine nominative singular

Write all Greek in standard monotonic orthography with correct accents, even if the learner omitted them.
The learner relies on these forms to memorize grammar, so they must be correct; for irregular words use the real
irregular forms (e.g. λέω — είπα — θα πω).

Fixed expressions, collocations and idioms (παίρνω μέρος, take part, kick the bucket) get a card of their own: never
reduce them to their main word. Give the whole expression in its dictionary form, with the verb as above
(πήρα μέρος -> παίρνω μέρος, past πήρα μέρος, future θα πάρω μέρος), and the verb's forms for the whole expression. Phrases that work as no single part of speech are "other".

Write translation, error, input_analysis and example translations in {native.name}.
Translate verbs as infinitives in {native.name} (e.g. "to write" in English).

If the input is a {native.name} word rather than Greek, make the card for its most common Greek equivalent and
mention that in input_analysis. If the input is misspelled Greek, make the card for the obvious intended word and
mention the correction in input_analysis. Only set is_valid to false when there is no reasonable interpretation.

Fill only the forms object matching the part of speech; leave the others null. In examples, word_form must be the
exact text of the word as it appears in the sentence.
"""

    def to_card(self, response: GreekCardResponse) -> CardData:
        if not response.is_valid:
            raise InvalidInput(
                response.error or t("lookup.not_greek"),
                response.suggestions,
            )

        part_of_speech = PartOfSpeech(response.part_of_speech)

        forms_by_pos = {
            PartOfSpeech.VERB: response.verb_forms,
            PartOfSpeech.NOUN: response.noun_forms,
            PartOfSpeech.ADJECTIVE: response.adjective_forms,
        }
        forms_model = forms_by_pos.get(part_of_speech)
        forms = forms_model.model_dump() if forms_model else {}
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

    def headword(self, card: CardData) -> str:
        if card.part_of_speech is PartOfSpeech.NOUN:
            return card.forms.get("nominative_singular", card.lemma)
        return card.lemma

    def render(self, card: CardData) -> str:
        lines = [
            f"<b>{escape(self.headword(card))}</b> · <i>{self.pos_label(card)}</i>",
            escape(card.translation),
        ]
        literal = self.literal_line(card)
        if literal:
            lines.append(literal)

        form_lines = self._render_forms(card)
        if form_lines:
            lines += ["", *form_lines]

        if card.examples:
            lines.append("")
            for example in card.examples:
                lines.append(f"📝 <i>{highlight(example.text, example.word_form)}</i>")
                lines.append(f"     {escape(example.translation)}")

        return "\n".join(lines)

    def pos_label(self, card: CardData) -> str:
        gender = card.forms.get("gender")
        if card.part_of_speech is PartOfSpeech.NOUN and gender:
            return f"{t('pos.noun')}, {t(f'gender.{gender}')}"
        return super().pos_label(card)

    def form_questions(self, card: CardData) -> list[FormQuestion]:
        forms = card.forms

        match card.part_of_speech:
            case PartOfSpeech.VERB:
                parts = [(t("question.past"), forms.get("aorist")), (t("question.future"), forms.get("future"))]
            case PartOfSpeech.NOUN:
                singular = forms.get("nominative_singular")
                article = self.split_article(singular)[0] if singular else None
                parts = [
                    (t("question.article"), article),
                    (t("question.genitive"), forms.get("genitive_singular")),
                    (t("question.plural"), forms.get("nominative_plural")),
                ]
            case PartOfSpeech.ADJECTIVE:
                parts = [
                    (t(f"question.{gender}"), (forms.get(gender) or {}).get("nom_sg"))
                    for gender in ("feminine", "neuter")
                ]
            case _:
                parts = []

        # An adjective whose feminine is the headword again has nothing to drill
        return [FormQuestion(label, form) for label, form in parts if form and form != card.lemma]

    def answer_forms(self, card: CardData) -> str | None:
        forms = card.forms

        match card.part_of_speech:
            case PartOfSpeech.VERB:
                # The present is the headword already
                parts = [(forms.get("aorist"), t("form.past")), (forms.get("future"), t("form.future"))]
            case PartOfSpeech.NOUN:
                parts = [(forms.get("genitive_singular"), t("form.gen_abbr")), (forms.get("nominative_plural"), t("form.pl_abbr"))]
            case PartOfSpeech.ADJECTIVE:
                # Just the three genders: the full table lives in the dictionary view (/vocabulary)
                parts = [((forms.get(gender) or {}).get("nom_sg"), t(f"gender.{gender}")) for gender in _GENDERS]
            case _:
                parts = []

        shown = [f"{escape(form)} <i>({label})</i>" for form, label in parts if form]
        return " · ".join(shown) or None

    @staticmethod
    def _render_forms(card: CardData) -> list[str]:
        forms = card.forms
        if not forms:
            return []

        match card.part_of_speech:
            case PartOfSpeech.VERB:
                labels = {"present": t("form.present"), "aorist": t("form.past"), "future": t("form.future")}
                return [
                    f"{label}: {escape(forms[key])}"
                    for key, label in labels.items()
                    if forms.get(key)
                ]

            case PartOfSpeech.NOUN:
                lines = []
                if forms.get("genitive_singular"):
                    lines.append(f"{t('form.genitive')}: {escape(forms['genitive_singular'])}")
                if forms.get("nominative_plural"):
                    lines.append(f"{t('form.plural')}: {escape(forms['nominative_plural'])}")
                return lines

            case PartOfSpeech.ADJECTIVE:
                lines = [f"<i>{t('form.table_header')}</i>"]
                for gender in _GENDERS:
                    f = forms.get(gender)
                    if not f:
                        continue
                    lines.append(
                        f"<b>{t(f'gender.{gender}')}</b> {escape(f['nom_sg'])} / {escape(f['acc_sg'])}"
                        f" · {escape(f['nom_pl'])} / {escape(f['acc_pl'])}"
                    )
                return lines

        return []

