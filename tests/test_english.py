import gzip
import json

import pytest

from language_learning_bot.bot.keyboards.settings import study_language_keyboard
from language_learning_bot.languages import NATIVE_LANGUAGES
from language_learning_bot.languages.english import English, EnglishCardResponse
from language_learning_bot.models.word import PartOfSpeech
from language_learning_bot.services.cards.models import CardData
from language_learning_bot.services.dictionary.generator import DictionaryCardGenerator
from language_learning_bot.services.dictionary.importer import build
from language_learning_bot.services.dictionary.store import DictionaryStore

english = English()
RUSSIAN = NATIVE_LANGUAGES["ru"]

# Russian Wiktionary: Russian meanings, examples with translations, unreliable forms
RU_GO = {
    "word": "go", "pos": "verb", "lang_code": "en",
    "forms": [{"form": "goed", "tags": ["past"]}],
    "sounds": [{"ipa": "[gəu]"}],
    "senses": [
        {"glosses": ["идти"], "examples": [
            {"text": "to go slowly", "translation": "идти́ ме́дленно", "bold_text_offsets": [[3, 5]]},
        ]},
        {"glosses": ["устар. уходить, идти"]},
        {"glosses": ["ездить, передвигаться [2]"]},
    ],
}
RU_DOG = {
    "word": "dog", "pos": "noun", "lang_code": "en",
    "senses": [{"glosses": ["зоол. собака, пёс"]}, {"glosses": ["перен., бран. собака, подлец"]}],
}
RU_GOOD = {"word": "good", "pos": "adj", "lang_code": "en", "senses": [{"glosses": ["хороший"]}]}
RU_BEAUTIFUL = {"word": "beautiful", "pos": "adj", "lang_code": "en", "senses": [{"glosses": ["красивый"]}]}
RU_RECIEVE = {"word": "recieve", "pos": "verb", "lang_code": "en", "senses": [{"glosses": ["вариант receive"]}]}

# English Wiktionary: reliable forms, pronunciation, English examples
EN_GO = {
    "word": "go", "pos": "verb", "lang_code": "en",
    "forms": [
        {"form": "goes", "tags": ["present", "singular", "third-person"]},
        {"form": "went", "tags": ["past"]},
        {"form": "yode", "tags": ["obsolete", "past"]},
        {"form": "gone", "tags": ["participle", "past"]},
    ],
    "sounds": [{"ipa": "/ɡoʊ/", "tags": ["General-American"]}, {"ipa": "/ɡəʊ/", "tags": ["Received-Pronunciation"]}],
    "senses": [{"glosses": ["To move."], "examples": [
        {"text": "Why don’t you go with us?", "type": "example", "bold_text_offsets": [[14, 16]]},
    ]}],
}
EN_WENT = {
    "word": "went", "pos": "verb", "lang_code": "en",
    "senses": [{"glosses": ["simple past of go"], "form_of": [{"word": "go"}]}],
}
EN_DOG = {
    "word": "dog", "pos": "noun", "lang_code": "en",
    "forms": [{"form": "dogs", "tags": ["plural"]}],
    "sounds": [{"ipa": "/dɒɡ/", "tags": ["Received-Pronunciation"]}],
    "senses": [{"glosses": ["A mammal."]}],
}
EN_GOOD = {
    "word": "good", "pos": "adj", "lang_code": "en",
    "forms": [{"form": "better", "tags": ["comparative"]}, {"form": "best", "tags": ["superlative"]}],
    "senses": [{"glosses": ["Of high quality."]}],
}
EN_BEAUTIFUL = {
    "word": "beautiful", "pos": "adj", "lang_code": "en",
    "forms": [{"form": "more beautiful", "tags": ["comparative"]}],
    "senses": [{"glosses": ["Attractive."]}],
}
EN_GREEK_WORD = {"word": "go", "pos": "verb", "lang_code": "el", "forms": [{"form": "WRONG", "tags": ["past"]}]}


def write_jsonl(path, entries):
    with gzip.open(path, "wt", encoding="utf-8") as file:
        for entry in entries:
            file.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return path


@pytest.fixture(scope="module")
def store(tmp_path_factory) -> DictionaryStore:
    directory = tmp_path_factory.mktemp("english")
    sources = {
        "ruwiktionary": write_jsonl(directory / "ru.jsonl.gz", [RU_GO, RU_DOG, RU_GOOD, RU_BEAUTIFUL, RU_RECIEVE]),
        "kaikki": write_jsonl(directory / "en.jsonl.gz", [EN_GREEK_WORD, EN_GO, EN_WENT, EN_DOG, EN_GOOD, EN_BEAUTIFUL]),
    }
    output = directory / "dictionary-en.db"
    stats = build(english, sources, output)
    assert stats["entries"] == 4  # go, dog, good, beautiful; the "вариант" entry is skipped
    return DictionaryStore(output, english.sound_key)


def test_verb_card_merges_both_editions(store):
    card = store.lookup("go")[0].card

    assert card.translation == "идти; ездить, передвигаться; уходить"  # dated meaning last, repeats dropped
    assert card.forms == {"past": "went", "past_participle": "gone", "ipa": "/ɡəʊ/"}  # English forms, British IPA
    # Translated example first, stress marks removed; then English-only ones
    assert [(e.text, e.translation, e.word_form) for e in card.examples] == [
        ("to go slowly", "идти медленно", "go"),
        ("Why don’t you go with us?", "", "go"),
    ]


def test_forms_find_the_word(store):
    [match] = store.lookup("went")
    assert match.card.lemma == "go"
    assert match.description == "past"
    assert store.lookup("yode") == []  # obsolete forms aren't indexed


def test_noun_and_adjective_forms(store):
    assert store.lookup("dogs")[0].card.forms == {"plural": "dogs", "ipa": "/dɒɡ/"}
    assert store.lookup("dog")[0].card.translation == "собака, пёс; подлец"
    assert store.lookup("good")[0].card.forms == {"comparative": "better", "superlative": "best"}
    assert store.lookup("beautiful")[0].card.forms == {}  # "more beautiful" is regular


async def test_typo_finds_word(store):
    generator = DictionaryCardGenerator({"en": store})
    lookup = await generator.generate("beautifull", english, RUSSIAN)
    assert lookup.cards[0].lemma == "beautiful"


def test_render_and_answer():
    card = english.to_card(EnglishCardResponse(
        is_valid=True, error=None, suggestions=[], input_analysis=None,
        lemma="go", part_of_speech="verb", ipa="/ɡəʊ/", translation="идти",
        verb_forms={"past": "went", "past_participle": "gone"}, noun_forms=None, adjective_forms=None,
        examples=[{"text": "Let's go!", "translation": "Пошли!", "word_form": "go"}],
    ))

    assert card.forms == {"past": "went", "past_participle": "gone", "ipa": "/ɡəʊ/"}
    html = english.render(card)
    assert html.startswith("<b>go</b> /ɡəʊ/ · <i>verb</i>\nидти")
    assert "went <i>(past)</i> · gone <i>(past participle)</i>" in html

    answer = english.render_answer(card, recall=True, native=RUSSIAN)
    assert "👉 🇬🇧 <b>go</b> /ɡəʊ/" in answer


def test_idiom_card_shows_its_literal_meaning():
    card = english.to_card(EnglishCardResponse(
        is_valid=True, error=None, suggestions=[], input_analysis=None,
        lemma="kick the bucket", part_of_speech="other", ipa=None, translation="умереть",
        literal_meaning="пнуть ведро",
        verb_forms=None, noun_forms=None, adjective_forms=None, examples=[],
    ))

    assert card.forms == {"literal": "пнуть ведро"}
    html = english.render(card)
    assert html.startswith("<b>kick the bucket</b> · <i>idiom</i>\nумереть\n🔍 literally: «пнуть ведро»")
    assert "🔍 literally: «пнуть ведро»" in english.render_answer(card, recall=False, native=RUSSIAN)
    assert english.form_questions(card) == []


def test_phrase_labels():
    phrase = CardData(lemma="by the way", part_of_speech=PartOfSpeech.OTHER, translation="кстати")
    assert english.pos_label(phrase) == "phrase"
    verb = CardData(lemma="take part", part_of_speech=PartOfSpeech.VERB, translation="участвовать")
    assert english.pos_label(verb) == "verb"
    idiom = verb.model_copy(update={"forms": {"literal": "взять часть"}})
    assert english.pos_label(idiom) == "verb, idiom"
    assert english.pos_label(CardData(lemma="of", part_of_speech=PartOfSpeech.OTHER, translation="из")) == "other"


def test_typed_answer_may_start_with_to_or_an_article():
    assert english.split_article("to go") == ("to", "go")
    assert english.split_article("a dog") == ("a", "dog")
    assert english.split_article("go") == (None, "go")


def test_script_check():
    assert english.is_written_in("dog")
    assert not english.is_written_in("собака")


def test_study_languages_exclude_your_own():
    keyboard = study_language_keyboard(native_language="en")
    assert [button.text for row in keyboard.inline_keyboard for button in row] == ["🇬🇷 Greek"]


def test_edit_verb_forms():
    card = english.to_card(EnglishCardResponse(
        is_valid=True, error=None, suggestions=[], input_analysis=None,
        lemma="dream", part_of_speech="verb", ipa=None, translation="мечтать",
        verb_forms={"past": "dreamed", "past_participle": "dreamed"}, noun_forms=None, adjective_forms=None,
        examples=[],
    ))

    assert [field.label for field in english.editable_fields(card)] == ["Translation", "Past", "Past participle"]
    assert english.apply_edit(card, "past", "dreamt").forms["past"] == "dreamt"
    assert "past" not in english.apply_edit(card, "past", "-").forms


def test_form_questions_skip_regular_forms():
    card = CardData(
        lemma="go", part_of_speech=PartOfSpeech.VERB, translation="идти",
        forms={"past": "went", "past_participle": "gone", "ipa": "/ɡəʊ/"},
    )
    regular = CardData(lemma="dog", part_of_speech=PartOfSpeech.NOUN, translation="собака", forms={"plural": "dogs"})

    assert [(q.label, q.answer) for q in english.form_questions(card)] == [("Past", "went"), ("Past participle", "gone")]
    assert english.form_questions(regular) == []
