import json

import pytest

from language_learning_bot.languages import NATIVE_LANGUAGES
from language_learning_bot.languages.base import InvalidEdit, InvalidInput, mark_stress
from language_learning_bot.languages.greek import Greek, GreekCardResponse
from language_learning_bot.models.word import PartOfSpeech
from language_learning_bot.services.cards.models import CardData

greek = Greek()
ENGLISH = NATIVE_LANGUAGES["en"]

BASE = dict(
    is_valid=True,
    error=None,
    suggestions=[],
    input_analysis=None,
    verb_forms=None,
    noun_forms=None,
    adjective_forms=None,
    notes=None,
)


def response(**fields) -> GreekCardResponse:
    return GreekCardResponse(**{**BASE, **fields})


VERB = response(
    lemma="γράφω",
    part_of_speech="verb",
    translation="to write",
    verb_forms={"present": "γράφω", "aorist": "έγραψα", "future": "θα γράψω"},
    examples=[{"text": "Χθες έγραψα ένα γράμμα.", "translation": "Yesterday I wrote a letter.", "word_form": "έγραψα"}],
    input_analysis="έγραψα — aorist of γράφω",
)

NOUN = response(
    lemma="δρόμος",
    part_of_speech="noun",
    translation="road, street",
    noun_forms={
        "gender": "masculine",
        "nominative_singular": "ο δρόμος",
        "genitive_singular": "του δρόμου",
        "nominative_plural": "οι δρόμοι",
    },
    examples=[],
)

ADJECTIVE = response(
    lemma="καλός",
    part_of_speech="adjective",
    translation="good",
    adjective_forms={
        gender: {"nom_sg": nom, "acc_sg": acc, "nom_pl": npl, "acc_pl": apl}
        for gender, (nom, acc, npl, apl) in {
            "masculine": ("καλός", "καλό", "καλοί", "καλούς"),
            "feminine": ("καλή", "καλή", "καλές", "καλές"),
            "neuter": ("καλό", "καλό", "καλά", "καλά"),
        }.items()
    },
    examples=[],
)


def test_schema_is_json_serializable():
    json.dumps(GreekCardResponse.model_json_schema())


def test_verb_card():
    card = greek.to_card(VERB)

    assert card.part_of_speech is PartOfSpeech.VERB
    assert card.forms == {"present": "γράφω", "aorist": "έγραψα", "future": "θα γράψω"}
    assert card.notes == "έγραψα — aorist of γράφω"

    html = greek.render(card)
    assert html.startswith("<b>γράφω</b> · <i>verb</i>")
    assert "past: έγραψα" in html
    assert "<i>Χθες <b>έγραψα</b> ένα γράμμα.</i>" in html


def test_noun_card_shows_article_and_gender():
    html = greek.render(greek.to_card(NOUN))

    assert html.startswith("<b>ο δρόμος</b> · <i>noun, m.</i>")
    assert "genitive: του δρόμου" in html
    assert "plural: οι δρόμοι" in html


def test_adjective_card_shows_all_genders():
    html = greek.render(greek.to_card(ADJECTIVE))

    assert "<b>m.</b> καλός / καλό · καλοί / καλούς" in html
    assert "<b>f.</b> καλή / καλή · καλές / καλές" in html
    assert "<b>n.</b> καλό / καλό · καλά / καλά" in html


def test_only_matching_forms_are_kept():
    # LLM filled verb forms for a noun by mistake: they must not leak into the card
    card = greek.to_card(NOUN.model_copy(update={"verb_forms": VERB.verb_forms}))

    assert "aorist" not in card.forms


def test_invalid_input_raises_with_suggestions():
    invalid = response(
        is_valid=False, error="Not a Greek word", suggestions=["γράφω"],
        lemma="", part_of_speech="other", translation="", examples=[],
    )

    with pytest.raises(InvalidInput) as raised:
        greek.to_card(invalid)

    assert raised.value.suggestions == ["γράφω"]


def test_render_escapes_html():
    card = greek.to_card(VERB.model_copy(update={"translation": "<script>", "notes": "a & b"}))
    html = greek.render(card)

    assert "&lt;script&gt;" in html
    assert "a &amp; b" in html
    assert "<script>" not in html


def test_verb_edit_fields():
    card = greek.to_card(VERB)

    assert [field.label for field in greek.editable_fields(card)] == ["Translation", "Present", "Past", "Future"]
    assert [field.label for field in greek.editable_fields(greek.to_card(NOUN))] == ["Translation"]


def test_edit_present_updates_lemma():
    card = greek.apply_edit(greek.to_card(VERB), "present", "γράφομαι")

    assert card.lemma == "γράφομαι"
    assert card.forms["present"] == "γράφομαι"


def test_edit_future_adds_tha_once():
    card = greek.to_card(VERB)

    assert greek.apply_edit(card, "future", "γράψω").forms["future"] == "θα γράψω"
    assert greek.apply_edit(card, "future", "θα γράψω").forms["future"] == "θα γράψω"


def test_dash_removes_form_but_not_present():
    card = greek.to_card(VERB)

    assert "aorist" not in greek.apply_edit(card, "aorist", "-").forms
    with pytest.raises(InvalidEdit):
        greek.apply_edit(card, "present", "-")
    with pytest.raises(InvalidEdit):
        greek.apply_edit(card, "translation", "")


def test_mark_stress_underlines_the_accented_letter():
    assert mark_stress("η θάλασσα") == "η θ<u>ά</u>λασσα"
    assert mark_stress("<ά>") == "&lt;<u>ά</u>&gt;"


def test_review_answer_leads_with_the_meaning_for_recognition():
    html = greek.render_answer(greek.to_card(VERB), recall=False, native=ENGLISH)

    assert html.startswith("🇬🇷 <b>γρ<u>ά</u>φω</b> · <i>verb</i>\n\n👉 🇬🇧 <b>to write</b>\n")
    assert "📚 έγραψα <i>(past)</i> · θα γράψω <i>(future)</i>" in html
    assert "💬 <i>Χθες <b>έγραψα</b> ένα γράμμα.</i>" in html


def test_review_answer_leads_with_the_spelling_for_recall():
    html = greek.render_answer(greek.to_card(NOUN), recall=True, native=ENGLISH)

    assert html.startswith("🇬🇧 road, street · <i>noun, m.</i>\n\n👉 🇬🇷 <b>ο δρ<u>ό</u>μος</b>\n")
    assert "📚 του δρόμου <i>(gen.)</i> · οι δρόμοι <i>(pl.)</i>" in html


def test_review_answer_shows_adjective_genders():
    html = greek.render_answer(greek.to_card(ADJECTIVE), recall=False, native=ENGLISH)

    assert "📚 καλός <i>(m.)</i> · καλή <i>(f.)</i> · καλό <i>(n.)</i>" in html


def form_answers(card):
    return {question.label: question.answer for question in greek.form_questions(card)}


def test_form_questions_for_each_part_of_speech():
    verb = CardData(
        lemma="γράφω", part_of_speech=PartOfSpeech.VERB, translation="write",
        forms={"present": "γράφω", "aorist": "έγραψα", "future": "θα γράψω"},
    )
    noun = CardData(
        lemma="δρόμος", part_of_speech=PartOfSpeech.NOUN, translation="road",
        forms={"nominative_singular": "ο δρόμος", "genitive_singular": "του δρόμου", "nominative_plural": "οι δρόμοι"},
    )
    adjective = CardData(
        lemma="πολυτελής", part_of_speech=PartOfSpeech.ADJECTIVE, translation="luxurious",
        forms={"feminine": {"nom_sg": "πολυτελής"}, "neuter": {"nom_sg": "πολυτελές"}},
    )

    assert form_answers(verb) == {"Past": "έγραψα", "Future (with θα)": "θα γράψω"}
    assert form_answers(noun) == {"Article": "ο", "Genitive": "του δρόμου", "Plural": "οι δρόμοι"}
    assert form_answers(adjective) == {"Neuter": "πολυτελές"}  # the feminine is the headword again


def test_genitive_article_is_optional_when_typed():
    assert greek.split_article("του δρόμου") == ("του", "δρόμου")
