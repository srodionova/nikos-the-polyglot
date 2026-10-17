import json

import pytest

from language_learning_bot.languages.base import InvalidEdit, InvalidInput
from language_learning_bot.languages.greek import Greek, GreekCardResponse
from language_learning_bot.models.word import PartOfSpeech

greek = Greek()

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
