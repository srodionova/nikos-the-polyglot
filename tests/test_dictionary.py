"""Importer + store + generator on a tiny kaikki.org-shaped sample."""

import gzip
import json

import pytest

from language_learning_bot.languages import NATIVE_LANGUAGES, STUDY_LANGUAGES
from language_learning_bot.languages.base import InvalidInput
from language_learning_bot.languages.greek_wiktionary import derive_dependent
from language_learning_bot.models.word import PartOfSpeech
from language_learning_bot.services.dictionary.generator import DictionaryCardGenerator
from language_learning_bot.services.dictionary.importer import build
from language_learning_bot.services.dictionary.normalize import normalize
from language_learning_bot.services.dictionary.store import DictionaryStore

greek = STUDY_LANGUAGES["el"]


def conj(form, *tags):
    return {"form": form, "tags": list(tags), "source": "conjugation"}


def decl(form, *tags):
    return {"form": form, "tags": list(tags), "source": "declension"}


GRAFO = {
    "word": "γράφω", "pos": "verb",
    "forms": [
        {"form": "gráfo", "tags": ["romanization"]},
        {"form": "έγραψα", "tags": ["past"]},
        {"form": "el-conjug-1st", "source": "conjugation", "tags": ["inflection-template"]},
        conj("γράφω", "active", "first-person", "imperfective", "indicative", "present", "singular"),
        conj("γράψω", "active", "dependent", "first-person", "indicative", "perfective", "singular"),
        conj("γράφεις", "active", "imperfective", "indicative", "present", "second-person", "singular"),
    ],
    "senses": [
        {"glosses": ["to write, pen"], "examples": [{
            "text": "Γράφετε βιβλίο;", "english": "Are you writing a book?", "bold_text_offsets": [[0, 7]],
        }]},
        {"glosses": ["to record"]},
    ],
}

EGRAPSA = {
    "word": "έγραψα", "pos": "verb",
    "senses": [{
        "glosses": ["first-person singular simple past of γράφω (gráfo)"],
        "tags": ["form-of"], "form_of": [{"word": "γράφω"}],
    }],
}

DROMOS = {
    "word": "δρόμος", "pos": "noun",
    "head_templates": [{"name": "head", "args": {"g": "m"}}],
    "forms": [
        decl("δρόμος", "nominative", "singular"),
        decl("δρόμου", "genitive", "singular"),
        decl("δρόμοι", "nominative", "plural"),
    ],
    "senses": [{"glosses": ["road, street"]}],
}

DROMOI = {
    "word": "δρόμοι", "pos": "noun",
    "senses": [
        {"glosses": ["nominative plural of δρόμος (drómos)"], "tags": ["form-of"], "form_of": [{"word": "δρόμος"}]},
        {"glosses": ["vocative plural of δρόμος (drómos)"], "tags": ["form-of"], "form_of": [{"word": "δρόμος"}]},
    ],
}

KALOS = {
    "word": "καλός", "pos": "adj",
    "forms": [
        decl(form, gender, case, number)
        for gender, forms in {
            "masculine": ("καλός", "καλό", "καλοί", "καλούς"),
            "feminine": ("καλή", "καλή", "καλές", "καλές"),
            "neuter": ("καλό", "καλό", "καλά", "καλά"),
        }.items()
        for form, (case, number) in zip(forms, [
            ("nominative", "singular"), ("accusative", "singular"),
            ("nominative", "plural"), ("accusative", "plural"),
        ])
    ],
    "senses": [{"glosses": ["good"]}, {"glosses": ["nice, likeable"]}],
}

KALA = {"word": "καλά", "pos": "adv", "senses": [{"glosses": ["well"]}]}

GREECE = {
    "word": "Ελλάδα", "pos": "name",
    "head_templates": [{"name": "head", "args": {"g": "f"}}],
    "senses": [{"glosses": ["Greece (a country in Southeastern Europe, on the Balkan Peninsula)"]}],
}

LETTER = {"word": "π", "pos": "character", "senses": [{"glosses": ["The lower case letter pi"]}]}


@pytest.fixture(scope="module")
def store(tmp_path_factory) -> DictionaryStore:
    directory = tmp_path_factory.mktemp("dictionary")
    source = directory / "sample.jsonl.gz"
    with gzip.open(source, "wt", encoding="utf-8") as file:
        for entry in [GRAFO, EGRAPSA, DROMOS, DROMOI, KALOS, KALA, GREECE, LETTER]:
            file.write(json.dumps(entry, ensure_ascii=False) + "\n")

    output = directory / "dictionary-el.db"
    stats = build(greek, source, output)
    assert stats["entries"] == 5  # γράφω, δρόμος, καλός, καλά, Ελλάδα; forms and letters skipped

    return DictionaryStore(output)


def test_normalize_ignores_case_accents_and_final_sigma():
    assert normalize("Έγραψα") == normalize("εγραψα")
    assert normalize("δρόμος") == normalize("δρομοσ")


def test_verb_card_from_wiktionary(store):
    card = store.lookup("γράφω")[0].card

    assert card.forms == {"present": "γράφω", "aorist": "έγραψα", "future": "θα γράψω"}
    assert card.translation == "to write, pen; to record"
    assert card.examples[0].word_form == "Γράφετε"


def test_noun_card_gets_articles(store):
    card = store.lookup("δρόμος")[0].card

    assert card.forms == {
        "gender": "masculine",
        "nominative_singular": "ο δρόμος",
        "genitive_singular": "του δρόμου",
        "nominative_plural": "οι δρόμοι",
    }


def test_adjective_table(store):
    card = store.lookup("καλός")[0].card

    assert card.forms["feminine"] == {"nom_sg": "καλή", "acc_sg": "καλή", "nom_pl": "καλές", "acc_pl": "καλές"}


def test_proper_noun_is_a_noun_with_short_translation(store):
    card = store.lookup("Ελλάδα")[0].card

    assert card.part_of_speech is PartOfSpeech.NOUN
    assert card.forms["nominative_singular"] == "η Ελλάδα"
    assert card.translation == "Greece"


def test_inflected_form_finds_lemma_with_description(store):
    match = store.lookup("έγραψα")[0]

    assert match.card.lemma == "γράφω"
    assert not match.is_lemma
    assert match.description == "first-person singular simple past"


def test_table_form_gets_generated_description(store):
    match = store.lookup("γράφεις")[0]

    assert match.card.lemma == "γράφω"
    assert match.description == "second-person singular present imperfective active"


def test_first_wiktionary_description_wins(store):
    assert store.lookup("δρόμοι")[0].description == "nominative plural"


def test_lookup_without_accents(store):
    assert store.lookup("εγραψα")[0].card.lemma == "γράφω"


def test_ambiguous_form_lists_lemma_first(store):
    lemmas = [match.card.lemma for match in store.lookup("καλά")]

    assert lemmas == ["καλά", "καλός"]


def test_suggest_by_prefix(store):
    assert store.suggest("δρό") == ["δρόμος"]


async def test_generator_adds_notes_and_raises_for_unknown(store):
    generator = DictionaryCardGenerator({"el": store})

    cards = await generator.generate("έγραψα", greek, NATIVE_LANGUAGES["en"])
    assert cards[0].notes == "έγραψα — first-person singular simple past of γράφω"

    cards = await generator.generate("γράφω", greek, NATIVE_LANGUAGES["ru"])
    assert "only has English" in cards[0].notes

    with pytest.raises(InvalidInput) as raised:
        await generator.generate("δρομ", greek, NATIVE_LANGUAGES["en"])
    assert raised.value.suggestions == ["δρόμος"]


@pytest.mark.parametrize(("lemma", "aorist", "expected"), [
    ("γράφω", "έγραψα", "γράψω"),       # syllabic augment dropped, stress moves
    ("βήχω", "έβηξα", "βήξω"),
    ("μιλάω", "μίλησα", "μιλήσω"),
    ("κλείνω", "έκλεισα", "κλείσω"),     # stress lands on a digraph's second letter
    ("ακούω", "άκουσα", "ακούσω"),
    ("δουλεύω", "δούλεψα", "δουλέψω"),
    ("θεραπεύω", "θεράπευσα", "θεραπεύσω"),
    ("ελέγχω", "έλεγξα", "ελέγξω"),      # ε belongs to the verb, not an augment
    ("κοιμάμαι", "κοιμήθηκα", "κοιμηθώ"),  # passive aorist
    ("αγκαζάρω", "αγκαζάρισα", "αγκαζάρω"),  # loanword keeps the present
    ("ακομπανιάρω", "ακομπανιάρισα", "ακομπανιάρω"),
    ("αφαιρώ", "αφαίρεσα", "αφαιρέσω"),   # -ρώ but not an -ίρω loanword
])
def test_derive_dependent(lemma, aorist, expected):
    assert derive_dependent(lemma, aorist) == expected


@pytest.mark.parametrize(("lemma", "aorist"), [
    ("τρώω", "έφαγα"),            # suppletive
    ("συνδέω", "συνέδεσα"),        # internal augment
    ("έχω", "είχα"),
    ("παρέχω", "παρείχα"),
    ("καταπίνω", "κατάπια"),
    ("χαϊδεύω", "χάιδεψα"),        # needs a diaeresis
    ("μαλακώνω", "μαλάκωνα"),      # an imperfect, not an aorist
])
def test_derive_dependent_abstains_on_irregular_patterns(lemma, aorist):
    assert derive_dependent(lemma, aorist) is None


def test_verb_without_conjugation_table_gets_derived_future():
    entry = {
        "word": "βήχω", "pos": "verb",
        "forms": [{"form": "έβηξα", "tags": ["past"]}],
        "senses": [{"glosses": ["to cough"]}],
    }

    card = greek.card_from_wiktionary(entry)

    assert card.forms == {"present": "βήχω", "aorist": "έβηξα", "future": "θα βήξω"}
