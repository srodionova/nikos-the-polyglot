"""/start onboarding and /settings: the learner's own language first, then the one to study."""

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import (
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
)

from language_learning_bot.bot.commands import set_chat_menu
from language_learning_bot.bot.decks import deck_changed
from language_learning_bot.bot.keyboards.settings import (
    NATIVE_PREFIX,
    STUDY_PREFIX,
    native_language_keyboard,
    study_language_keyboard,
)
from language_learning_bot.db.session import SessionLocal
from language_learning_bot.i18n import DEFAULT_LANGUAGE, in_every_language, t
from language_learning_bot.languages import NATIVE_LANGUAGES, STUDY_LANGUAGES
from language_learning_bot.models.user import User
from language_learning_bot.repositories.users import UserRepository


def _summary(user: User) -> str:
    ui = user.native_language or DEFAULT_LANGUAGE
    return t(
        "summary",
        ui=ui,
        study=t(f"language.{user.study_language}", ui=ui),
        native=t(f"language.{user.native_language}", ui=ui),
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
        await update.message.reply_text(_summary(user), parse_mode=ParseMode.HTML)
        return

    await update.message.reply_text(_first_question(), reply_markup=native_language_keyboard())


async def settings(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    async with SessionLocal() as session:
        user = await UserRepository(session).get_by_telegram_id(update.effective_user.id)

    if user is None or not user.native_language:
        await update.message.reply_text(_first_question(), reply_markup=native_language_keyboard())
        return

    await update.message.reply_text(
        t("onboarding.choose_native", ui=user.native_language),
        reply_markup=native_language_keyboard(),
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
        # The studied language can't stay the same as the new one, even if the next question goes unanswered
        study_language = None if user.study_language == code else user.study_language
        changed = (user.native_language, user.study_language) != (code, study_language)
        await repo.update(user, native_language=code, study_language=study_language)
        if changed:
            deck_changed(context.user_data)

    await set_chat_menu(context.bot, query.from_user.id, code)
    await query.edit_message_text(t("onboarding.choose_study", ui=code), reply_markup=study_language_keyboard(code))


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
        native = user.native_language
        if native and native != code and user.study_language != code:
            user = await repo.update(user, study_language=code)
            deck_changed(context.user_data)

    if not native:
        # Old keyboard tapped out of order: restart from the native language
        await query.edit_message_text(_first_question(), reply_markup=native_language_keyboard())
        return

    if native == code:
        # A keyboard from before the native language changed
        await query.edit_message_text(
            t("onboarding.same_language", ui=native),
            reply_markup=study_language_keyboard(native),
        )
        return

    await query.edit_message_text(f"{t('onboarding.all_set', ui=native)}\n\n{_summary(user)}", parse_mode=ParseMode.HTML)


def _first_question() -> str:
    """The learner's language isn't known yet, so it's asked in all of them."""
    return in_every_language("onboarding.choose_native_first")


handlers = [
    CommandHandler("start", start),
    CommandHandler("settings", settings),
    CallbackQueryHandler(choose_native_language, pattern=f"^{NATIVE_PREFIX}"),
    CallbackQueryHandler(choose_study_language, pattern=f"^{STUDY_PREFIX}"),
]
