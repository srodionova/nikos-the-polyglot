# Import every model here so Base.metadata knows about all tables
from language_learning_bot.models.missing_word import MissingWord
from language_learning_bot.models.review import Direction, QuizMode, ReviewCard, ReviewLog
from language_learning_bot.models.user import User
from language_learning_bot.models.word import PartOfSpeech, Word
from language_learning_bot.models.word_list import WordList, WordListItem

__all__ = [
    "Direction",
    "MissingWord",
    "PartOfSpeech",
    "QuizMode",
    "ReviewCard",
    "ReviewLog",
    "User",
    "Word",
    "WordList",
    "WordListItem",
]
