"""Vocabulary-independent practice for time expressions and ordinal numbers."""

import random
from dataclasses import dataclass

from pydantic import BaseModel

from language_learning_bot.languages.base import LanguageProfile
from language_learning_bot.services.cards.generator import CardGenerationError, ask_structured


@dataclass(frozen=True)
class DrillQuestion:
    prompt: str
    answer: str
    distractors: tuple[str, ...]
    solution: str
    instruction_key: str


def _time_questions(answer: str, distractors: tuple[str, ...], *expressions: str) -> list[DrillQuestion]:
    return [
        DrillQuestion(f"___ {expression}", answer, distractors, f"{answer} {expression}", "question.time_expression")
        for expression in expressions
    ]


_TIME_GROUPS = {
    "en": (
        _time_questions("on", ("at", "in"), "Monday", "Wednesday", "Friday", "Sunday"),
        _time_questions("at", ("on", "in"), "6:40", "noon", "midnight", "8 o’clock"),
        _time_questions("on", ("at", "in"), "July 1st", "March 15th", "August 23rd", "December 31st"),
        _time_questions("in", ("on", "at"), "July", "March", "August", "December"),
    ),
    "el": (
        _time_questions("τη", ("το", "στις"), "Δευτέρα", "Παρασκευή")
        + _time_questions("την", ("το", "στις"), "Τρίτη", "Τετάρτη", "Πέμπτη", "Κυριακή")
        + _time_questions("το", ("τη", "στις"), "Σάββατο"),
        _time_questions("στις", ("τη", "το"), "6:40", "8:15", "10:30", "δύο και δέκα")
        + _time_questions("στη", ("το", "στις"), "μία και τέταρτο"),
        _time_questions("στις", ("το", "στο"), "1 Ιουλίου", "15 Μαρτίου", "23 Αυγούστου", "31 Δεκεμβρίου")
        + _time_questions("την", ("το", "τις"), "πρώτη Ιουλίου"),
        _time_questions("τον", ("τη", "στις"), "Ιούλιο", "Μάρτιο", "Αύγουστο", "Δεκέμβριο"),
    ),
}

_CARDINALS = {
    "en": (
        "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
        "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty",
    ),
    "el": (
        "ένα", "δύο", "τρία", "τέσσερα", "πέντε", "έξι", "επτά", "οκτώ", "εννέα", "δέκα", "έντεκα", "δώδεκα",
        "δεκατρία", "δεκατέσσερα", "δεκαπέντε", "δεκαέξι", "δεκαεπτά", "δεκαοκτώ", "δεκαεννέα", "είκοσι",
    ),
}
_ORDINALS = {
    "en": (
        "first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth",
        "eleventh", "twelfth", "thirteenth", "fourteenth", "fifteenth", "sixteenth", "seventeenth",
        "eighteenth", "nineteenth", "twentieth",
    ),
    "el": (
        "πρώτος", "δεύτερος", "τρίτος", "τέταρτος", "πέμπτος", "έκτος", "έβδομος", "όγδοος", "ένατος",
        "δέκατος", "ενδέκατος", "δωδέκατος",
    ) + tuple(f"δέκατος {unit}" for unit in (
        "τρίτος", "τέταρτος", "πέμπτος", "έκτος", "έβδομος", "όγδοος", "ένατος",
    )) + ("εικοστός",),
}
_TENS = {
    "en": ("twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"),
    "el": ("είκοσι", "τριάντα", "σαράντα", "πενήντα", "εξήντα", "εβδομήντα", "ογδόντα", "ενενήντα"),
}
_ORDINAL_TENS = {
    "en": ("twentieth", "thirtieth", "fortieth", "fiftieth", "sixtieth", "seventieth", "eightieth", "ninetieth"),
    "el": ("εικοστός", "τριακοστός", "τεσσαρακοστός", "πεντηκοστός", "εξηκοστός", "εβδομηκοστός",
           "ογδοηκοστός", "ενενηκοστός"),
}
_GREEK_HUNDREDS = ("εκατό", "διακόσια", "τριακόσια", "τετρακόσια", "πεντακόσια", "εξακόσια",
                   "επτακόσια", "οκτακόσια", "εννιακόσια")
_GREEK_ORDINAL_HUNDREDS = ("εκατοστός", "διακοσιοστός", "τριακοσιοστός", "τετρακοσιοστός", "πεντακοσιοστός",
                           "εξακοσιοστός", "επτακοσιοστός", "οκτακοσιοστός", "εννιακοσιοστός")
BUILTIN_ORDINAL_LIMIT = 1000
MAX_ORDINAL_DIGITS = 30


class LargeOrdinal(BaseModel):
    cardinal: str
    ordinal: str
    distractors: list[str]


async def large_ordinal_question(language: LanguageProfile, number: int) -> DrillQuestion:
    step = 1000 if number % 1000 == 0 else 1
    alternatives = (number - step, number + step, number + 2 * step)
    names = await ask_structured(
        system_prompt=(
            f"Spell number names in {language.name}. Put the target's cardinal and ordinal in the "
            "cardinal and ordinal fields. In distractors, put exactly the three ordinal names of the "
            "specified alternative numbers in the same order. Check that all four ordinal names are distinct. "
            "Use masculine nominative for Greek ordinals. Write the names in words without digits."
        ),
        prompt=f"Target number: {number}\nAlternative numbers: {', '.join(map(str, alternatives))}",
        response_model=LargeOrdinal,
        label="custom ordinal practice",
    )
    cardinal, ordinal, *distractors = (
        " ".join(name.split()) for name in (names.cardinal, names.ordinal, *names.distractors)
    )
    options = (ordinal, *distractors)
    if (
        len(options) != 4 or len({option.casefold() for option in options}) != 4
        or any(not 0 < len(name) <= 500 or any(char.isdigit() for char in name) for name in (cardinal, *options))
    ):
        raise CardGenerationError("Codex returned unusable ordinal names")
    return ordinal_from_names(language.code, number, cardinal, ordinal, tuple(distractors))


def _number_names(language: str, number: int) -> tuple[str, str]:
    if number <= 20:
        return _CARDINALS[language][number - 1], _ORDINALS[language][number - 1]
    if number == 1000:
        return ("χίλια", "χιλιοστός") if language == "el" else ("one thousand", "one thousandth")
    if number < 100:
        tens, unit = divmod(number, 10)
        cardinal = _TENS[language][tens - 2]
        if not unit:
            return cardinal, _ORDINAL_TENS[language][tens - 2]
        unit_cardinal, unit_ordinal = _number_names(language, unit)
        separator = " " if language == "el" else "-"
        prefix = _ORDINAL_TENS[language][tens - 2] if language == "el" else cardinal
        return f"{cardinal}{separator}{unit_cardinal}", f"{prefix}{separator}{unit_ordinal}"
    hundreds, rest = divmod(number, 100)
    if language == "el":
        cardinal = _GREEK_HUNDREDS[hundreds - 1]
        ordinal = _GREEK_ORDINAL_HUNDREDS[hundreds - 1]
        if rest:
            tail_cardinal, tail_ordinal = _number_names(language, rest)
            cardinal = "εκατόν" if hundreds == 1 else cardinal
            return f"{cardinal} {tail_cardinal}", f"{ordinal} {tail_ordinal}"
        return cardinal, ordinal
    cardinal = f"{_CARDINALS[language][hundreds - 1]} hundred"
    if rest:
        tail_cardinal, tail_ordinal = _number_names(language, rest)
        return f"{cardinal} {tail_cardinal}", f"{cardinal} {tail_ordinal}"
    return cardinal, f"{cardinal}th"


def ordinal_question(language: str, number: int, rng: random.Random) -> DrillQuestion:
    if not 1 <= number <= BUILTIN_ORDINAL_LIMIT:
        raise ValueError(f"Built-in ordinals range from 1 to {BUILTIN_ORDINAL_LIMIT}")
    cardinal, ordinal = _number_names(language, number)
    nearby = [
        _number_names(language, other)[1]
        for other in range(max(1, number - 4), min(BUILTIN_ORDINAL_LIMIT, number + 4) + 1)
        if other != number
    ]
    return ordinal_from_names(language, number, cardinal, ordinal, tuple(rng.sample(nearby, 3)))


def ordinal_from_names(
    language: str, number: int, cardinal: str, ordinal: str, distractors: tuple[str, ...],
) -> DrillQuestion:
    instruction = "question.ordinal_masculine" if language == "el" else "question.ordinal"
    return DrillQuestion(f"{number} · {cardinal} → ___", ordinal, distractors, f"{cardinal} → {ordinal}", instruction)


def time_round(language: str, rng: random.Random) -> list[DrillQuestion]:
    questions = [question for group in _TIME_GROUPS[language] for question in rng.sample(group, 3)]
    rng.shuffle(questions)
    return questions


def ordinal_round(language: str, rng: random.Random) -> list[DrillQuestion]:
    numbers = [
        number
        for start, stop in ((1, 11), (11, 21), (21, 32))
        for number in rng.sample(range(start, stop), 4)
    ]
    rng.shuffle(numbers)
    return [ordinal_question(language, number, rng) for number in numbers]
