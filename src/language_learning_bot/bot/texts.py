"""Onboarding and help texts in the learner's own language."""

from language_learning_bot.models.user import User

DEFAULT_LANGUAGE = "en"

# Before anything is known about the learner
CHOOSE_NATIVE = "Hi! 👋 Which language do you speak?\nПривет! 👋 На каком языке вы говорите?"

_LANGUAGE_NAMES = {
    "en": {"el": "Greek", "en": "English", "ru": "Russian"},
    "ru": {"el": "греческий", "en": "английский", "ru": "русский"},
}

_CHOOSE_NATIVE_AGAIN = {
    "en": "Which language should translations and instructions be in?",
    "ru": "На каком языке показывать переводы и инструкции?",
}

_CHOOSE_STUDY = {
    "en": "Which language are you learning?",
    "ru": "Какой язык вы учите?",
}

_SAME_LANGUAGE = {
    "en": "You can't learn the language you already chose for translations. Which language are you learning?",
    "ru": "Нельзя учить язык, который вы выбрали для переводов. Какой язык вы учите?",
}

_ALL_SET = {"en": "✅ All set!", "ru": "✅ Готово!"}

_SUMMARY = {
    "en": (
        "You're learning {study}, translations in {native}.\n\n"
        "Send me a word in any form to add it.\n"
        "/review — review words that are due\n"
        "/practice — quiz yourself in a mode you pick\n"
        "/bundle — add words for a topic, e.g. /bundle top 50 slang words\n"
        "/suggest — words for your level\n"
        "/list — browse, search and edit your words\n"
        "/stats — your progress\n"
        "/missing — words the dictionary didn't have\n"
        "/reminders — daily reminder and time zone\n"
        "/settings — change languages\n"
        "/info — what can this bot do?"
    ),
    "ru": (
        "Вы учите язык: {study}, переводы: {native}.\n\n"
        "Отправьте мне слово в любой форме, чтобы добавить его.\n"
        "/review — повторить слова, которым пришло время\n"
        "/practice — потренироваться в выбранном режиме\n"
        "/bundle — добавить слова по теме, например /bundle top 50 slang words\n"
        "/suggest — слова для вашего уровня\n"
        "/list — посмотреть, найти и изменить слова\n"
        "/stats — ваш прогресс\n"
        "/missing — слова, которых не нашлось в словаре\n"
        "/reminders — ежедневное напоминание и часовой пояс\n"
        "/settings — сменить языки\n"
        "/info — что умеет этот бот?"
    ),
}


def ui_language(user: User | None) -> str:
    """The language to talk to `user` in."""
    return user.native_language if user is not None and user.native_language else DEFAULT_LANGUAGE


def language_name(code: str, ui: str) -> str:
    return _LANGUAGE_NAMES[ui][code]


def choose_native(ui: str) -> str:
    return _CHOOSE_NATIVE_AGAIN[ui]


def choose_study(ui: str) -> str:
    return _CHOOSE_STUDY[ui]


def same_language(ui: str) -> str:
    return _SAME_LANGUAGE[ui]


def all_set(ui: str) -> str:
    return _ALL_SET[ui]


def summary(user: User) -> str:
    ui = ui_language(user)
    return _SUMMARY[ui].format(
        study=language_name(user.study_language, ui),
        native=language_name(user.native_language, ui),
    )
