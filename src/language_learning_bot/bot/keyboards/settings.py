from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from language_learning_bot.languages import NATIVE_LANGUAGES, STUDY_LANGUAGES
from language_learning_bot.languages.base import LanguageProfile, NativeLanguage

STUDY_PREFIX = "study:"
NATIVE_PREFIX = "native:"


def _language_keyboard(
    languages: dict[str, LanguageProfile | NativeLanguage],
    prefix: str,
) -> InlineKeyboardMarkup:

    buttons = [
        InlineKeyboardButton(language.label, callback_data=f"{prefix}{code}")
        for code, language in languages.items()
    ]

    # Two buttons per row
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]

    return InlineKeyboardMarkup(rows)


def native_language_keyboard() -> InlineKeyboardMarkup:
    return _language_keyboard(NATIVE_LANGUAGES, NATIVE_PREFIX)


def study_language_keyboard(native_language: str | None = None) -> InlineKeyboardMarkup:
    """Languages to study, without the learner's own."""
    languages = {code: language for code, language in STUDY_LANGUAGES.items() if code != native_language}
    return _language_keyboard(languages, STUDY_PREFIX)
