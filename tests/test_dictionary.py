"""Importer + store + generator on a tiny kaikki.org-shaped sample."""

import asyncio
import gzip
import json
import sqlite3

import pytest

from language_learning_bot.languages import NATIVE_LANGUAGES, STUDY_LANGUAGES
from language_learning_bot.languages.base import InvalidInput
from language_learning_bot.languages.greek_wiktionary import derive_dependent
from language_learning_bot.models.word import PartOfSpeech
from language_learning_bot.services.dictionary.generator import DictionaryCardGenerator
from language_learning_bot.services.dictionary.importer import build
from language_learning_bot.services.dictionary.normalize import normalize
from language_learning_bot.services.dictionary.store import DictionaryStore
from language_learning_bot.services.dictionary.translations import TranslationIndex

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

HISTORY = {"word": "γράφω ιστορία", "pos": "phrase", "senses": [{"glosses": ["to make history"]}]}

LETTER = {"word": "π", "pos": "character", "senses": [{"glosses": ["The lower case letter pi"]}]}


@pytest.fixture(scope="module")
def store(tmp_path_factory) -> DictionaryStore:
    directory = tmp_path_factory.mktemp("dictionary")
    source = directory / "sample.jsonl.gz"
    with gzip.open(source, "wt", encoding="utf-8") as file:
        for entry in [GRAFO, EGRAPSA, DROMOS, DROMOI, KALOS, KALA, GREECE, HISTORY, LETTER]:
            file.write(json.dumps(entry, ensure_ascii=False) + "\n")

    output = directory / "dictionary-el.db"
    stats = build(greek, {"kaikki": source}, output)
    assert stats["entries"] == 6  # γράφω, δρόμος, καλός, καλά, Ελλάδα, γράφω ιστορία; forms and letters skipped

    return DictionaryStore(output, greek.sound_key)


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


async def test_generator_finds_lemma_and_raises_for_unknown(store):
    generator = DictionaryCardGenerator({"el": store})

    lookup = await generator.generate("έγραψα", greek, NATIVE_LANGUAGES["en"])
    assert lookup.cards[0].lemma == "γράφω"
    assert lookup.cards[0].notes is None  # no 💡 section on new cards
    assert lookup.notice is None

    with pytest.raises(InvalidInput) as raised:
        await generator.generate("ξξξξ", greek, NATIVE_LANGUAGES["en"])
    assert raised.value.suggestions == []


@pytest.mark.parametrize(("typo", "lemma"), [
    ("γραφο", "γράφω"),     # ο for ω
    ("γαρφω", "γράφω"),     # swapped letters
    ("δρομοι", "δρόμος"),   # ι for οι, matching a form
    ("δρομοσσ", "δρόμος"),  # extra letter in a longer word
])
def test_typo_lookup(store, typo, lemma):
    assert store.lookup_typo(typo)[0].card.lemma == lemma


def test_typo_lookup_is_strict_for_short_words(store):
    # 3 letters: one letter off from καλά, but short words only match same-sounding spellings
    assert store.lookup_typo("κλα") == []
    # 4+ letters: one difference is allowed
    assert store.lookup_typo("κλαα")[0].card.lemma == "καλά"


async def test_generator_marks_typo_matches_with_a_notice(store):
    generator = DictionaryCardGenerator({"el": store})

    lookup = await generator.generate("γραφο", greek, NATIVE_LANGUAGES["en"])

    assert lookup.cards[0].lemma == "γράφω"
    assert "closest match" in lookup.notice


def test_phrase_typed_in_another_form(store):
    assert [match.card.lemma for match in store.lookup_phrase("έγραψα ιστορία")] == ["γράφω ιστορία"]
    assert store.lookup_phrase("έγραψα") == []  # one word is not a phrase


async def test_generator_finds_phrases_and_words_after_an_article(store):
    generator = DictionaryCardGenerator({"el": store})

    lookup = await generator.generate("έγραψα ιστορία", greek, NATIVE_LANGUAGES["en"])
    assert lookup.cards[0].lemma == "γράφω ιστορία"
    assert greek.pos_label(lookup.cards[0]) == "phrase"

    lookup = await generator.generate("ο δρόμος", greek, NATIVE_LANGUAGES["en"])
    assert lookup.cards[0].lemma == "δρόμος"


async def test_phrase_is_never_taken_for_a_typo_of_one_word(store):
    generator = DictionaryCardGenerator({"el": store})

    # "γράφω ι" is a letter away from γράφω, but it was typed as two words
    assert store.lookup_typo("γράφω ι")[0].card.lemma == "γράφω"
    with pytest.raises(InvalidInput):
        await generator.generate("γράφω ι", greek, NATIVE_LANGUAGES["en"])


def test_sound_key_merges_same_sounding_spellings():
    from language_learning_bot.services.dictionary.normalize import sound_key

    assert sound_key("γράφω") == sound_key("γραφο")
    assert sound_key("θάλασσα") == sound_key("θαλασα")
    assert sound_key("παιδί") == sound_key("πεδι")
    assert sound_key("ευχαριστώ") == "ευχαριστο"  # ευ is /ev/, not /i/
    assert sound_key("ούτε") != sound_key("ίτε")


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


# --- modern-greek-inflexion fills gaps ----------------------------------------------------------

def verb_entry(word, *head_forms, table=()):
    return {
        "word": word, "pos": "verb",
        "forms": [{"form": form, "tags": tags} for form, tags in head_forms] + list(table),
        "senses": [{"glosses": ["meaning"]}],
    }


def adjective_entry(word, table=()):
    return {"word": word, "pos": "adj", "forms": list(table), "senses": [{"glosses": ["meaning"]}]}


def test_verb_page_without_any_forms_gets_library_past_and_future():
    card = greek.card_from_wiktionary(verb_entry("βήχω"))

    assert card.forms == {"present": "βήχω", "aorist": "έβηξα", "future": "θα βήξω"}


def test_imperfect_mislabeled_as_past_is_replaced():
    card = greek.card_from_wiktionary(verb_entry("αρθρογραφώ", ("αρθρογραφούσα", ["past"])))

    assert card.forms["aorist"] == "αρθρογράφησα"
    assert card.forms["future"] == "θα αρθρογραφήσω"


def test_form_with_latin_letter_is_replaced():
    card = greek.card_from_wiktionary(verb_entry("κοινωνικοποιώ", ("κοινωνικοποίησa", ["past"])))  # Latin "a"

    assert card.forms["aorist"] == "κοινωνικοποίησα"


def test_imperfective_only_verb_is_not_given_an_invented_aorist():
    # A conjugation table without perfective forms: the verb really has none (Wiktionary: ξέρω, περιπολώ)
    entry = verb_entry(
        "περιπολώ", ("περιπολούσα", ["imperfect"]),
        table=[
            {"form": "περιπολώ", "tags": ["active", "first-person", "present", "singular"], "source": "conjugation"},
            {"form": "θα περιπολώ", "tags": ["active", "first-person", "future", "singular"], "source": "conjugation"},
        ],
    )

    card = greek.card_from_wiktionary(entry)

    assert card.forms == {"present": "περιπολώ", "aorist": "περιπολούσα", "future": "θα περιπολώ"}


def test_broken_adjective_table_is_replaced():
    glued = [
        decl(f"τσιμεντένιος{ending}", gender, case, number)
        for gender, endings in {
            "masculine": ("", "", "", ""), "feminine": ("η", "η", "ες", "ες"), "neuter": ("ο", "ο", "α", "α"),
        }.items()
        for ending, (case, number) in zip(endings, [
            ("nominative", "singular"), ("accusative", "singular"), ("nominative", "plural"), ("accusative", "plural"),
        ])
    ]

    card = greek.card_from_wiktionary(adjective_entry("τσιμεντένιος", glued))

    assert card.forms["feminine"]["nom_sg"] == "τσιμεντένια"
    assert card.forms["masculine"]["acc_pl"] == "τσιμεντένιους"


def test_adjective_without_table_gets_library_table():
    card = greek.card_from_wiktionary(adjective_entry("άκοπος"))

    assert card.forms["feminine"] == {"nom_sg": "άκοπη", "acc_sg": "άκοπη", "nom_pl": "άκοπες", "acc_pl": "άκοπες"}


def test_indeclinable_adjective_gets_no_table():
    assert greek.card_from_wiktionary(adjective_entry("οβάλ")).forms == {}


def test_participle_like_adjective_table_is_not_considered_broken():
    from language_learning_bot.languages.greek_wiktionary import _is_broken_table

    table = {"masculine": {"nom_sg": "αποχρών", "acc_sg": "αποχρώντα", "nom_pl": "αποχρώντες", "acc_pl": "αποχρώντες"}}

    assert not _is_broken_table("αποχρών", table)


def test_library_variant_with_lemma_stress_wins():
    from language_learning_bot.languages.greek_inflexion import _same_stress

    assert _same_stress("τιτάνιος", {"τιτάνιους", "τιτανίους"}) == "τιτάνιους"
    assert _same_stress("τιτάνιος", {"α", "β"}) is None


def test_library_future_for_nasal_infix_verb():
    card = greek.card_from_wiktionary(verb_entry("συλλαμβάνω", ("συνέλαβα", ["past"])))

    assert card.forms["future"] == "θα συλλάβω"


def test_library_future_with_dropped_prefix_is_rejected():
    from language_learning_bot.languages.greek_wiktionary import _library_dependent

    assert _library_dependent("επαναπροσδιορίζω", {"προσδιορίσω"}) is None
    assert _library_dependent("μαθαίνω", {"μάθω"}) == "μάθω"


@pytest.fixture(scope="module")
def translations(tmp_path_factory) -> TranslationIndex:
    path = tmp_path_factory.mktemp("wikdict") / "translations-el.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE simple_translation(written_rep TEXT, trans_list, max_score, rel_importance)")
        connection.executemany("INSERT INTO simple_translation VALUES (?, ?, 100, 1)", [
            ("write", "γράφω | συγγράφω"),
            ("road", "[[δρόμος|δρόμο]] | οδός"),
            ("Greece", "Ελλάδα"),
            ("well", "καλα | καλά"),  # an unaccented spelling must not match καλά
            ("cuttlefish", "σουπιά"),
        ])
    return TranslationIndex(path)


def test_translation_index(translations):
    assert translations.lookup("to write") == ["γράφω", "συγγράφω"]
    assert translations.lookup("Road") == ["δρόμος", "οδός"]  # any case; link markup removed
    assert translations.lookup("greece") == ["Ελλάδα"]
    assert translations.lookup("nothing") == []


def test_greek_script_check():
    assert greek.is_written_in("γράφω")
    assert greek.is_written_in("ο δρόμος")
    assert not greek.is_written_in("to write")


async def test_english_input_finds_greek_cards(store, translations):
    generator = DictionaryCardGenerator({"el": store}, {"el": translations})

    lookup = await generator.generate("to write", greek, NATIVE_LANGUAGES["en"])
    assert [card.lemma for card in lookup.cards] == ["γράφω"]  # συγγράφω isn't in the dictionary
    assert lookup.notice == "🔎 Greek word for «to write»"

    lookup = await generator.generate("well", greek, NATIVE_LANGUAGES["en"])
    assert [card.lemma for card in lookup.cards] == ["καλά"]


async def test_english_input_without_cards(store, translations):
    generator = DictionaryCardGenerator({"el": store}, {"el": translations})

    # Translated, but the Greek dictionary has no card: the translations become suggestions
    with pytest.raises(InvalidInput) as raised:
        await generator.generate("cuttlefish", greek, NATIVE_LANGUAGES["en"])
    assert raised.value.suggestions == ["σουπιά"]

    with pytest.raises(InvalidInput) as raised:
        await generator.generate("xyzzy", greek, NATIVE_LANGUAGES["en"])
    assert raised.value.suggestions == []


async def test_english_input_without_translation_index(store):
    generator = DictionaryCardGenerator({"el": store})

    with pytest.raises(InvalidInput) as raised:
        await generator.generate("write", greek, NATIVE_LANGUAGES["en"])
    assert "uv run import-dictionary el" in raised.value.message


async def test_concurrent_dictionary_reads_keep_results_separate(store):
    words = ["γράφω", "not in dictionary"] * 32
    results = await asyncio.gather(*(asyncio.to_thread(store.lookup, word) for word in words))
    for word, matches in zip(words, results, strict=True):
        assert [match.card.lemma for match in matches] == (["γράφω"] if word == "γράφω" else [])
