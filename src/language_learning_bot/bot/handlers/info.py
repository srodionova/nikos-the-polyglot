"""/info (and /help): what the bot can do and how reviews work."""

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import CommandHandler, ContextTypes

from language_learning_bot.bot import texts
from language_learning_bot.bot.handlers.add_word import FALLBACK_KEY
from language_learning_bot.config import settings
from language_learning_bot.db.session import SessionLocal
from language_learning_bot.languages import STUDY_LANGUAGES
from language_learning_bot.languages.base import LanguageProfile
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.services.review.modes import FILL_GAP_FROM_DAYS, TYPING_FROM_DAYS


def info_text(language: LanguageProfile, ask_ai: bool, ui: str = texts.DEFAULT_LANGUAGE) -> str:
    """`ui`: the language to write in."""
    return "\n".join(_russian(language, ask_ai) if ui == "ru" else _english(language, ask_ai))


def _english(language: LanguageProfile, ask_ai: bool) -> list[str]:
    form, lemma = language.form_example
    translation, word = language.translation_example
    name = language.name
    adding = [
        "➕ <b>Adding words</b>",
        f"Send me any word, in any form: <i>{form}</i> finds <b>{lemma}</b>. Small typos are fine. "
        f"You can also type its translation: <i>{translation}</i> → <b>{word}</b>.",
        "You get a card with the translation, grammar (verb tenses and other forms worth learning) and "
        "examples. Check it, edit it if needed, and save.",
        "📦 /bundle adds a whole topic at once, e.g. <i>/bundle top 50 slang words</i>.",
        "📈 /suggest offers words for your level, A1 to C2.",
    ]
    if ask_ai:
        adding.append("🧠 The AI gives each word an emoji and a memory hook, shown on the review answer.")
        adding.append(
            "🤖 <b>Ask AI</b> describes a word the dictionary doesn't have, or gets a better card "
            "when the dictionary picks the wrong word."
        )

    reviewing = [
        "🔁 <b>Reviewing</b> · /review",
        "Words come back just before you'd forget them (spaced repetition), in both directions: "
        f"{name} → translation and translation → {name}.",
        "New words start as flashcards, then multiple choice. As you remember a word longer, it gets "
        f"harder: fill it into a sentence (once it sticks for ~{FILL_GAP_FROM_DAYS} days), then type it "
        f"from memory (~{TYPING_FROM_DAYS} days).",
        "On a flashcard, say how sure you are to see the answer: 😎 Sure, 🤔 Maybe or 🤷 No idea.",
        f"Up to {settings.new_cards_per_day} new words a day; each word's two directions are never asked on the same day.",
        f"A session stops after {settings.review_session_size} words; if more are waiting, tap ▶️ Next for another batch.",
    ]
    if ask_ai:
        reviewing.append("🩹 Words you keep forgetting get a new hook, a simpler example and a contrast with look-alikes.")

    return [
        "📖 <b>What can this bot do?</b>",
        "",
        *adding,
        "",
        *reviewing,
        "",
        "🏋️ <b>Practice</b> · /practice",
        "Quiz yourself on random words in any mode, drill 🧩 Forms (past, plural, article…) or try 🎧 Dictation. "
        "It doesn't change your schedule.",
        "🔊 <b>Listen</b> on an answer plays the word and its example.",
        "",
        "🗂 <b>Your words</b>",
        "/list — browse, search, edit and delete",
        "/stats — progress, accuracy and streak",
        "/missing — words the dictionary didn't have",
        "",
        "⚙️ <b>Settings</b>",
        "/reminders — a daily reminder when words are due",
        "/settings — study and translation languages",
    ]


def _russian(language: LanguageProfile, ask_ai: bool) -> list[str]:
    form, lemma = language.form_example
    translation, word = language.translation_example
    name = texts.language_name(language.code, "ru").capitalize()
    adding = [
        "➕ <b>Добавление слов</b>",
        f"Отправьте мне слово в любой форме: <i>{form}</i> найдёт <b>{lemma}</b>. Небольшие опечатки не страшны. "
        f"Можно написать и перевод: <i>{translation}</i> → <b>{word}</b>.",
        "Вы получите карточку с переводом, грамматикой (времена глаголов и другие полезные формы) и "
        "примерами. Проверьте её, при необходимости измените и сохраните.",
        "📦 /bundle добавляет сразу целую тему, например <i>/bundle top 50 slang words</i>.",
        "📈 /suggest предлагает слова для вашего уровня, от A1 до C2.",
    ]
    if ask_ai:
        adding.append("🧠 ИИ подбирает к каждому слову эмодзи и подсказку для запоминания, они видны в ответе при повторении.")
        adding.append(
            "🤖 <b>Ask AI</b> описывает слово, которого нет в словаре, или делает карточку лучше, "
            "если словарь выбрал не то слово."
        )

    reviewing = [
        "🔁 <b>Повторение</b> · /review",
        "Слова возвращаются незадолго до того, как вы бы их забыли (интервальное повторение), в обе стороны: "
        f"{name} → перевод и перевод → {name}.",
        "Новые слова начинаются с карточек, затем идёт выбор из вариантов. Чем дольше вы помните слово, тем "
        f"сложнее задание: вставить его в предложение (примерно через {FILL_GAP_FROM_DAYS} дн.), "
        f"затем написать по памяти (примерно через {TYPING_FROM_DAYS} дн.).",
        "На карточке отметьте, насколько вы уверены, и увидите ответ: 😎 Sure, 🤔 Maybe или 🤷 No idea.",
        f"До {settings.new_cards_per_day} новых слов в день; две стороны одного слова не спрашиваются в один день.",
        f"Сессия заканчивается после {settings.review_session_size} слов; если слова ещё остались, "
        "нажмите ▶️ Next для следующей порции.",
    ]
    if ask_ai:
        reviewing.append(
            "🩹 Слова, которые вы постоянно забываете, получают новую подсказку, пример попроще и "
            "сравнение с похожими словами."
        )

    return [
        "📖 <b>Что умеет этот бот?</b>",
        "",
        *adding,
        "",
        *reviewing,
        "",
        "🏋️ <b>Тренировка</b> · /practice",
        "Проверяйте себя на случайных словах в любом режиме, отрабатывайте 🧩 Forms (прошедшее время, "
        "множественное число, артикль…) или пробуйте 🎧 Dictation. Расписание повторений при этом не меняется.",
        "🔊 <b>Listen</b> в ответе воспроизводит слово и его пример.",
        "",
        "🗂 <b>Ваши слова</b>",
        "/list — посмотреть, найти, изменить и удалить",
        "/stats — прогресс, точность и серия дней",
        "/missing — слова, которых не нашлось в словаре",
        "",
        "⚙️ <b>Настройки</b>",
        "/reminders — ежедневное напоминание, когда пора повторять",
        "/settings — язык изучения и язык переводов",
    ]


async def info(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    async with SessionLocal() as session:
        user = await UserRepository(session).get_by_telegram_id(update.effective_user.id)
    # Before /start: the first language on offer
    onboarded = user is not None and user.is_onboarded
    language = STUDY_LANGUAGES[user.study_language] if onboarded else next(iter(STUDY_LANGUAGES.values()))

    ask_ai = context.bot_data.get(FALLBACK_KEY) is not None
    html = info_text(language, ask_ai, texts.ui_language(user))
    await update.message.reply_text(html, parse_mode=ParseMode.HTML)


handlers = [
    CommandHandler(["info", "help"], info),
]
