"""Supported languages, keyed by ISO 639-1 code."""

from language_learning_bot.i18n import LOCALES
from language_learning_bot.languages.base import LanguageProfile, NativeLanguage
from language_learning_bot.languages.english import English
from language_learning_bot.languages.greek import Greek

# Languages you can study. Each has its own card schema, prompt and rendering.
STUDY_LANGUAGES: dict[str, LanguageProfile] = {
    profile.code: profile
    for profile in [Greek(), English()]
}

# Languages translations and explanations can be written in: one per file in locales/.
NATIVE_LANGUAGES: dict[str, NativeLanguage] = {
    code: NativeLanguage(code, locale["_name"], locale["_flag"])
    for code, locale in LOCALES.items()
}
