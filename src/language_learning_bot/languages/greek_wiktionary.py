"""Convert English-Wiktionary entries for Modern Greek (kaikki.org JSONL) to cards.

Entry shape (abridged):
    {"word": "γράφω", "pos": "verb",
     "forms": [{"form": "έγραψα", "tags": ["past"]},
               {"form": "γράψω", "tags": ["active", "dependent", "first-person", ...], "source": "conjugation"}],
     "head_templates": [{"name": "head", "args": {"g": "m", ...}}],
     "senses": [{"glosses": ["to write, pen"], "examples": [{"text": ..., "english": ..., "bold_text_offsets": [[0, 7]]}]}]}

Inflected forms have their own entries whose senses carry "form_of" (e.g. έγραψα -> γράφω).
"""

import unicodedata

from language_learning_bot.languages import greek_inflexion
from language_learning_bot.models.word import PartOfSpeech
from language_learning_bot.services.cards.models import CardData, Example

POS_MAP = {
    "verb": PartOfSpeech.VERB,
    "noun": PartOfSpeech.NOUN,
    "adj": PartOfSpeech.ADJECTIVE,
    "adv": PartOfSpeech.ADVERB,
    "name": PartOfSpeech.NOUN,  # proper nouns: Ελλάδα, Αθήνα
    **{
        pos: PartOfSpeech.OTHER
        for pos in [
            "phrase", "proverb", "prep", "prep_phrase", "conj", "pron", "intj", "num", "det", "particle", "article",
        ]
    },
}

GENDERS = {"m": "masculine", "f": "feminine", "n": "neuter"}

# (nominative singular, genitive singular, nominative plural)
ARTICLES = {
    "masculine": ("ο", "του", "οι"),
    "feminine": ("η", "της", "οι"),
    "neuter": ("το", "του", "τα"),
}

NON_HEADWORD_TAGS = {"form-of", "alt-of"}
# Prefer standard forms over these when a table lists several
DISPREFERRED_TAGS = {"rare", "archaic", "dated", "obsolete", "colloquial", "dialectal"}

# Short enough to memorize: the first few meanings only
MAX_MEANINGS = 3
MAX_TRANSLATION_LENGTH = 100
LONG_GLOSS = 60
MAX_EXAMPLES = 2


def is_form_entry(entry: dict) -> bool:
    """True if every sense just points to another word (an inflected or alternative form)."""
    senses = entry.get("senses", [])
    return bool(senses) and all(_is_pointer_sense(sense) for sense in senses)


def card_from_entry(entry: dict) -> CardData | None:
    part_of_speech = POS_MAP.get(entry.get("pos"))
    if part_of_speech is None:
        return None

    senses = [
        sense for sense in entry.get("senses", [])
        if sense.get("glosses") and not _is_pointer_sense(sense)
    ]
    if not senses:
        return None

    lemma = entry["word"]
    forms = _Forms(entry.get("forms", []))

    match part_of_speech:
        case PartOfSpeech.VERB:
            card_forms = _verb_forms(lemma, forms)
        case PartOfSpeech.NOUN:
            card_forms = _noun_forms(lemma, entry, senses, forms)
        case PartOfSpeech.ADJECTIVE:
            card_forms = _adjective_forms(lemma, forms)
        case _:
            card_forms = {}

    return CardData(
        lemma=lemma,
        part_of_speech=part_of_speech,
        translation=_translation(senses),
        forms=card_forms,
        examples=_examples(senses),
    )


def _is_pointer_sense(sense: dict) -> bool:
    return bool(
        NON_HEADWORD_TAGS & set(sense.get("tags", []))
        or sense.get("form_of")
        or sense.get("alt_of")
    )


class _Forms:

    def __init__(self, forms: list[dict]):
        self.head = [f for f in forms if "source" not in f and "romanization" not in f.get("tags", [])]
        self.table = [
            f for f in forms
            if f.get("source") in ("conjugation", "declension")
            and not {"table-tags", "inflection-template"} & set(f.get("tags", []))
        ]

    def find(self, *tags: str, exclude: tuple[str, ...] = ()) -> str | None:
        """First table form having all `tags` and none of `exclude`, standard forms first."""
        matches = [
            f for f in self.table
            if set(tags) <= set(f.get("tags", []))
            and not set(exclude) & set(f.get("tags", []))
        ]
        matches.sort(key=lambda f: bool(DISPREFERRED_TAGS & set(f.get("tags", []))))
        return matches[0]["form"] if matches else None

    def head_form(self, *tags: str) -> str | None:
        """Form from the headword line, e.g. (past έγραψα) or (plural δρόμοι)."""
        for f in self.head:
            if f.get("tags") == list(tags):
                return f["form"]
        return None


def _verb_forms(lemma: str, forms: _Forms) -> dict[str, str]:
    first_singular = ("first-person", "singular")

    # Deponent verbs (έρχομαι) have no active forms, so fall back to passive ones
    aorist = _greek_only(
        forms.head_form("past")
        or forms.find("active", "past", "perfective", *first_singular)
        or forms.find("past", "perfective", *first_singular)
    )
    if aorist and aorist.endswith("ούσα"):
        # A contract verb's imperfect mislabeled as "past" (αρθρογραφούσα); aorists never end so
        aorist = None

    dependent = _greek_only(
        forms.find("active", "dependent", "perfective", *first_singular)
        or forms.find("dependent", "perfective", *first_singular)
        # Many pages have no conjugation table, only "(past έβηξα)"
        or (derive_dependent(lemma, aorist) if aorist else None)
    )

    # Still missing on a page without any conjugation table: ask modern-greek-inflexion.
    # (A page *with* a table but no aorist is a verb that genuinely has none, like ξέρω.)
    if not forms.table and (not aorist or not dependent):
        library_past, library_dependent = greek_inflexion.verb_parts(lemma)
        if not dependent:
            dependent = _library_dependent(lemma, library_dependent)
        if not aorist:
            aorist = _library_past(lemma, library_past, dependent)
        if not dependent and aorist:
            dependent = derive_dependent(lemma, aorist)

    # Verbs without a perfective aspect (είμαι, έχω, ξέρω) only have the imperfect as past
    # and θα + present as future; those are their textbook principal parts
    past = aorist or _greek_only(forms.head_form("imperfect") or forms.find("imperfect", *first_singular))

    future = (
        f"θα {dependent}" if dependent
        else _greek_only(forms.find("active", "future", *first_singular) or forms.find("future", *first_singular))
    )

    result = {"present": lemma}
    if past:
        result["aorist"] = past
    if future:
        result["future"] = future
    return result


def _greek_only(form: str | None) -> str | None:
    """`form` unless it contains Latin letters (Wiktionary typos like κοινωνικοποίησa)."""
    if form is None:
        return None
    return None if any("a" <= char.lower() <= "z" for char in form) else form


def _library_dependent(lemma: str, variants: set[str]) -> str | None:
    """The library's dependent form if unambiguous and starting like the lemma.

    The check catches the library's occasional dropped prefixes (επαναπροσδιορίζω ->
    προσδιορίσω) while allowing stems that lose their nasal infix (συλλαμβάνω -> συλλάβω,
    μαθαίνω -> μάθω), so it compares all but the last four letters of the stem.
    """
    if len(variants) != 1:
        return None
    dependent = next(iter(variants))
    stem = _lemma_stem(_strip_accents(lemma))
    prefix = stem[:max(2, len(stem) - 4)]
    return dependent if _strip_accents(dependent).startswith(prefix) else None


def _library_past(lemma: str, variants: set[str], dependent: str | None) -> str | None:
    """The library's past if unambiguous; among several, the one matching the known dependent form."""
    if len(variants) == 1:
        return next(iter(variants))
    if dependent:
        consistent = [past for past in variants if derive_dependent(lemma, past) == dependent]
        if len(consistent) == 1:
            return consistent[0]
    return None


def derive_dependent(lemma: str, aorist: str) -> str | None:
    """Perfective non-past stem (the form after θα) from the aorist of a regular verb.

    έγραψα -> γράψω, μίλησα -> μιλήσω, έκλεισα -> κλείσω, κοιμήθηκα -> κοιμηθώ.
    Returns None whenever the pattern is irregular or uncertain: a missing form is
    better than a wrong one. Checked against the ~1,400 Wiktionary verbs that have a
    conjugation table: >99% of answers match.
    """
    # Diaeresis words (χάιδεψα -> χαϊδέψω) and contract-verb imperfects (-ούσα) are too irregular
    if any(char in aorist for char in "ϊΐϋΰ") or aorist.endswith("ούσα"):
        return None
    if any(pair in aorist for pair in ("άι", "όι", "έι", "άυ", "έυ", "ούι")):
        return None

    past = _strip_accents(aorist)
    plain_lemma = _strip_accents(lemma)

    # Loanwords keep the present form: αγκαζάρω, γαρνίρω, ακομπανιάρω -> θα αγκαζάρω
    if lemma.endswith(("άρω", "ίρω")) and len(lemma) > 3 and (
        _strip_accents(lemma[-4]) not in _VOWELS or lemma.endswith("ιάρω")
    ):
        return lemma

    # είχα (έχω, παρέχω), κατάπια -> καταπιώ, έρρευσα: irregular patterns
    if (past.startswith("ει") and plain_lemma.startswith("ε")) or past.endswith(("ια", "ειχα")):
        return None
    if past.startswith("ερρ"):
        return None

    if past.endswith("ηκα"):
        # Passive aorist, stress on the ending: κοιμήθηκα -> κοιμηθώ
        stem = past[:-3]
        if stem.startswith("ε") and not plain_lemma.startswith("ε"):
            return None
        result = stem + "ώ"
    elif past.endswith("α"):
        stem = past[:-1]
        # Drop the syllabic augment (έγραψα -> γραψ-) unless the verb itself starts with ε (ελέγχω)
        if aorist.startswith("έ") and not plain_lemma.startswith("ε"):
            stem = stem[1:]
        if aorist.startswith("ή") and not plain_lemma.startswith("η"):
            return None
        accented = _accent_last_vowel(stem)
        if accented is None:
            return None
        result = accented + "ω"
    else:
        return None

    # Must keep the lemma's stem (its last letter may change: γραφ- -> γραψ-). This rejects
    # compounds with an internal augment (συνέδεσα) and suppletive verbs (τρώω -> έφαγα).
    lemma_stem = _lemma_stem(plain_lemma)[:-1]
    plain_result = _strip_accents(result)
    if not lemma_stem or not plain_result.startswith(lemma_stem):
        return None
    # Same as the present: the "past" was really an imperfect (μαλάκωνα)
    if plain_result == plain_lemma:
        return None

    return result


_VOWELS = set("αεηιουω")
_ACUTE = "\u0301"


def _strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text)
    return unicodedata.normalize("NFC", "".join(char for char in decomposed if not unicodedata.combining(char)))


def _accent_last_vowel(stem: str) -> str | None:
    """Accent the last vowel of an unaccented stem. In digraphs (ει, ου, αυ, ...) that is
    the second letter, which is exactly the last vowel."""
    for i in range(len(stem) - 1, -1, -1):
        if stem[i] in _VOWELS:
            return unicodedata.normalize("NFC", stem[:i + 1] + _ACUTE + stem[i + 1:])
    return None


def _lemma_stem(plain_lemma: str) -> str:
    for ending in ("ουμαι", "ιεμαι", "ομαι", "αμαι", "εμαι", "αω", "ω"):
        if plain_lemma.endswith(ending):
            return plain_lemma[:-len(ending)]
    return plain_lemma


def _noun_forms(lemma: str, entry: dict, senses: list[dict], forms: _Forms) -> dict[str, str]:
    gender = _gender(entry, senses)
    nominative_singular = forms.find("nominative", "singular") or lemma
    genitive_singular = forms.find("genitive", "singular")
    nominative_plural = forms.find("nominative", "plural") or forms.head_form("plural")

    if gender is None:
        # Without a gender we can't add articles; show bare forms
        result = {"nominative_singular": nominative_singular}
        if genitive_singular:
            result["genitive_singular"] = genitive_singular
        if nominative_plural:
            result["nominative_plural"] = nominative_plural
        return result

    nom_article, gen_article, plural_article = ARTICLES[gender]
    result = {
        "gender": gender,
        "nominative_singular": f"{nom_article} {nominative_singular}",
    }
    if genitive_singular:
        result["genitive_singular"] = f"{gen_article} {genitive_singular}"
    if nominative_plural:
        result["nominative_plural"] = f"{plural_article} {nominative_plural}"
    return result


def _gender(entry: dict, senses: list[dict]) -> str | None:
    for template in entry.get("head_templates", []):
        # "g" looks like "m", "f", "n" or "m-p" (plural-only)
        code = template.get("args", {}).get("g", "")[:1]
        if code in GENDERS:
            return GENDERS[code]

    for sense in senses:
        for tag in sense.get("tags", []):
            if tag in ARTICLES:
                return tag

    return None


def _adjective_forms(lemma: str, forms: _Forms) -> dict[str, dict[str, str]]:
    """Wiktionary's table; the library's when Wiktionary's is missing or broken."""
    table = _wiktionary_adjective_table(forms)
    if table and not _is_broken_table(lemma, table):
        return table
    return greek_inflexion.adjective_table(lemma) or {}


def _is_broken_table(lemma: str, table: dict[str, dict[str, str]]) -> bool:
    """Wiktionary template glitches: ending glued to the whole lemma (τσιμεντένιοςη),
    or accents missing although the lemma has one (αποδοτικη)."""
    lemma_accented = _strip_accents(lemma) != lemma
    for cells in table.values():
        for form in cells.values():
            # Only lemmas ending in -ς can have an ending glued on; participle-like
            # adjectives (αποχρών -> αποχρώντα) legitimately start with the lemma
            if lemma.endswith("ς") and form != lemma and form.startswith(lemma):
                return True
            if lemma_accented and _strip_accents(form) == form and len(form) > 3:
                return True
            if _greek_only(form) is None:
                return True
    return False


def _wiktionary_adjective_table(forms: _Forms) -> dict[str, dict[str, str]]:
    table = {}
    for gender in ("masculine", "feminine", "neuter"):
        cells = {
            "nom_sg": forms.find(gender, "nominative", "singular"),
            "acc_sg": forms.find(gender, "accusative", "singular"),
            "nom_pl": forms.find(gender, "nominative", "plural"),
            "acc_pl": forms.find(gender, "accusative", "plural"),
        }
        if None in cells.values():
            # Indeclinable or incomplete table: show no table rather than a broken one
            return {}
        table[gender] = cells
    return table


def _translation(senses: list[dict]) -> str:
    glosses = []
    for sense in senses:
        # Subsenses repeat the parent gloss first; the last one is the specific meaning
        gloss = _trim_explanation(sense["glosses"][-1].strip())
        if gloss and gloss not in glosses:
            glosses.append(gloss)

    translation = ""
    for gloss in glosses[:MAX_MEANINGS]:
        candidate = f"{translation}; {gloss}" if translation else gloss
        if len(candidate) > MAX_TRANSLATION_LENGTH and translation:
            break
        translation = candidate

    return translation


def _trim_explanation(gloss: str) -> str:
    """'Israel (a country in Western Asia ...)' -> 'Israel'; short glosses are kept as they are."""
    if len(gloss) <= LONG_GLOSS or "(" not in gloss:
        return gloss
    return gloss[:gloss.index("(")].strip() or gloss


def _examples(senses: list[dict]) -> list[Example]:
    examples = []

    for sense in senses:
        for example in sense.get("examples", []):
            text = example.get("text", "").strip()
            translation = (example.get("translation") or example.get("english") or "").strip()
            if not text or not translation or len(text) > 150:
                continue

            word_form = ""
            offsets = example.get("bold_text_offsets")
            if offsets:
                start, end = offsets[0]
                word_form = text[start:end]

            examples.append(Example(text=text, translation=translation, word_form=word_form))
            if len(examples) == MAX_EXAMPLES:
                return examples

    return examples
