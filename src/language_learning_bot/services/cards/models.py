from typing import Any

from pydantic import BaseModel, Field

from language_learning_bot.models.word import PartOfSpeech, Word


class Example(BaseModel):
    text: str
    translation: str
    # The word exactly as it appears in `text`; used later for fill-the-gap quizzes
    word_form: str


class CardData(BaseModel):
    """Language-independent card content: what gets previewed, saved and reviewed."""

    lemma: str
    part_of_speech: PartOfSpeech
    translation: str
    forms: dict[str, Any] = Field(default_factory=dict)
    examples: list[Example] = Field(default_factory=list)
    notes: str | None = None
    emoji: str | None = None
    memory_hook: str | None = None
    leech_hint: str | None = None

    @classmethod
    def from_word(cls, word: Word) -> "CardData":
        return cls.model_validate(word, from_attributes=True)

    @classmethod
    def from_word_summary(cls, word: Word) -> "CardData":
        """Only the fields needed for headwords, form eligibility and list labels."""
        return cls(lemma=word.lemma, part_of_speech=word.part_of_speech, translation=word.translation, forms=word.forms)
