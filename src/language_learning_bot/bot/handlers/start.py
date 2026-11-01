"""/start onboarding and /settings: choose study and translation languages."""

from telegram import Update
from telegram.ext import (
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
)

from language_learning_bot.bot.keyboards.settings import (
    NATIVE_PREFIX,
    STUDY_PREFIX,
    native_language_keyboard,
    study_language_keyboard,
)
from language_learning_bot.db.session import SessionLocal
from language_learning_bot.languages import NATIVE_LANGUAGES, STUDY_LANGUAGES
from language_learning_bot.models.user import User
from language_learning_bot.repositories.users import UserRepository


def _summary(user: User) -> str:
    return (
        f"You're learning {STUDY_LANGUAGES[user.study_language].label}, "
        f"translations in {NATIVE_LANGUAGES[user.native_language].label}.\n\n"
        "Send me a word in any form to add it.\n"
        "/review — review words that are due\n"
        "/practice — quiz yourself in a mode you pick\n"
        "/bundle — add words for a topic, e.g. /bundle top 50 slang words\n"
        "/list — browse, search and edit your words\n"
        "/stats — your progress\n"
        "/missing — words the dictionary didn't have\n"
        "/reminders — daily reminder and time zone\n"
        "/settings — change languages\n"
        "/info — what can this bot do?"
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    tg_user = update.effective_user

    async with SessionLocal() as session:
        user = await UserRepository(session).get_or_create(
            telegram_id=tg_user.id,
            username=tg_user.username,
            first_name=tg_user.first_name,
        )

    if user.is_onboarded:
        await update.message.reply_text(_summary(user))
        return

    await update.message.reply_text(
        f"Γεια σου, {tg_user.first_name}! 👋\n\nWhich language are you learning?",
        reply_markup=study_language_keyboard(),
    )


async def settings(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "Which language are you learning?",
        reply_markup=study_language_keyboard(),
    )


async def choose_study_language(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    code = query.data.removeprefix(STUDY_PREFIX)
    await query.answer()

    if code not in STUDY_LANGUAGES:
        return

    async with SessionLocal() as session:
        repo = UserRepository(session)
        user = await repo.get_or_create(
            telegram_id=query.from_user.id,
            username=query.from_user.username,
            first_name=query.from_user.first_name,
        )
        await repo.update(user, study_language=code)

    await query.edit_message_text(
        f"Learning: {STUDY_LANGUAGES[code].label}\n\nWhich language should translations be in?",
        reply_markup=native_language_keyboard(study_language=code),
    )


async def choose_native_language(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    code = query.data.removeprefix(NATIVE_PREFIX)
    await query.answer()

    if code not in NATIVE_LANGUAGES:
        return

    async with SessionLocal() as session:
        repo = UserRepository(session)
        user = await repo.get_or_create(
            telegram_id=query.from_user.id,
            username=query.from_user.username,
            first_name=query.from_user.first_name,
        )
        same_language = user.study_language == code
        if not same_language:
            user = await repo.update(user, native_language=code)

    if same_language:
        # A keyboard from before the study language changed
        await query.edit_message_text(
            "Translations can't be in the language you're learning. Which language should they be in?",
            reply_markup=native_language_keyboard(study_language=code),
        )
        return

    if not user.is_onboarded:
        # Old keyboard tapped out of order: restart from the study language
        await query.edit_message_text(
            "Which language are you learning?",
            reply_markup=study_language_keyboard(),
        )
        return

    await query.edit_message_text("✅ All set!\n\n" + _summary(user))


handlers = [
    CommandHandler("start", start),
    CommandHandler("settings", settings),
    CallbackQueryHandler(choose_study_language, pattern=f"^{STUDY_PREFIX}"),
    CallbackQueryHandler(choose_native_language, pattern=f"^{NATIVE_PREFIX}"),
]
