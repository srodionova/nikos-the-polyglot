"""Generate a batch of optional practice questions for saved words."""

import json
import re

from pydantic import BaseModel

from language_learning_bot.languages.base import LanguageProfile
from language_learning_bot.models.review import QuizMode
from language_learning_bot.models.word import Word
from language_learning_bot.services.cards.generator import ask_structured
from language_learning_bot.services.dictionary.normalize import normalize

BLANK = "___"


class Clue(BaseModel):
    word_id: int
    prompt: str
    options: list[str]


class ClueBatch(BaseModel):
    questions: list[Clue]


async def generate_clues(words: list[Word], language: LanguageProfile, mode: QuizMode) -> dict[int, Clue]:
    collocation = mode is QuizMode.COLLOCATION
    format_example = (
        'For the saved word "δόντια": prompt "Κάθε πρωί ___ τα δόντια μου.", '
        'options ["βουρτσίζω", "ποτίζω", "διπλώνω"].'
        if language.code == "el" else
        'For the saved word "teeth": prompt "I ___ my teeth every morning.", '
        'options ["brush", "pour", "fold"].'
    )
    task = (
        "Write a natural short phrase or sentence containing the saved word in its supplied sense, "
        "with its usual partner replaced by exactly one ___ blank. Include the saved word itself "
        "verbatim in the visible text, using a sentence that fits that form. "
        "Put the correct missing partner first in options. For the other two options, use words of the "
        "same grammatical type that are clearly incompatible with the intended meaning. "
        "Exclude synonyms, regional alternatives and any other words that form a valid expression "
        "in the sentence. Check each option in the blank. Use the saved examples when they show a natural pairing. "
        f"None of the options may be the saved word. {format_example} "
        "Write your own question. Before returning it, confirm that the prompt visibly contains the exact saved word."
        if collocation else
        "Write a brief, simple definition of the saved word in its supplied sense. "
        "Do not include the answer, its inflections, or a translation. Return an empty options array."
    )
    response = await ask_structured(
        system_prompt=(
            f"Write vocabulary practice questions in {language.name}. {task} "
            "Return at most one question per provided word_id. Skip entries without a clear, useful question."
        ),
        prompt=json.dumps([
            {
                "word_id": word.id, "word": word.lemma, "meaning": word.translation,
                "examples": [example["text"] for example in (word.examples or [])[:2]],
            }
            for word in words
        ], ensure_ascii=False),
        response_model=ClueBatch,
        label=f"{mode.value} practice questions",
    )
    words_by_id = {word.id: word for word in words}
    clues = {}
    for clue in response.questions:
        word = words_by_id.get(clue.word_id)
        if word is None or clue.word_id in clues:
            continue
        clue.prompt = " ".join(clue.prompt.split())
        clue.options = [" ".join(option.split()) for option in clue.options]
        if not 0 < len(clue.prompt) <= 300:
            continue
        target = normalize(word.lemma)
        shows_word = re.search(rf"(?<!\w){re.escape(target)}(?!\w)", normalize(clue.prompt))
        if collocation:
            options = {normalize(option) for option in clue.options}
            if (
                not shows_word or clue.prompt.count(BLANK) != 1
                or len(clue.options) != 3 or len(options) != 3 or target in options
                or any(not 0 < len(option) <= 30 for option in clue.options)
            ):
                continue
        elif clue.options or shows_word:
            continue
        clues[word.id] = clue
    return clues
