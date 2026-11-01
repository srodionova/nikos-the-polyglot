"""The bot's texts in each language the learner can speak.

To add a language, copy locales/en.json to locales/<ISO 639-1 code>.json and translate it,
keeping the {placeholders}. That's all: it then appears in onboarding and /settings, and cards
are written in it by the AI (the offline dictionaries keep their own translation language).
`_name` is the language's English name, which is how it's named to the AI.
"""

import json
from contextvars import ContextVar
from pathlib import Path

DEFAULT_LANGUAGE = "en"

LOCALES: dict[str, dict] = {
    path.stem: json.loads(path.read_text(encoding="utf-8"))
    for path in sorted(Path(__file__).parent.joinpath("locales").glob("*.json"))
}

# The language of the learner this update is from; keyboards read it, so it needn't be passed around
_current_language: ContextVar[str] = ContextVar("current_language", default=DEFAULT_LANGUAGE)


def set_language(code: str | None) -> None:
    _current_language.set(code if code in LOCALES else DEFAULT_LANGUAGE)


def _entry(key: str, ui: str | None):
    locale = LOCALES[ui or _current_language.get()]
    return locale.get(key, LOCALES[DEFAULT_LANGUAGE][key])


def t(key: str, *, ui: str | None = None, **values: object) -> str:
    """The text for `key`, in `ui` or else the current learner's language."""
    return _entry(key, ui).format(**values)


def lines(key: str, *, ui: str | None = None, **values: object) -> list[str]:
    """Like t(), for a text kept as a list of lines."""
    return [line.format(**values) for line in _entry(key, ui)]


def in_every_language(key: str) -> str:
    """For when the learner's language isn't known yet."""
    return "\n".join(LOCALES[code][key] for code in LOCALES)
