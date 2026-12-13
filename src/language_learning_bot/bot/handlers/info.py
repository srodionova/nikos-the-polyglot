"""/info (and /help): what the bot can do and how reviews work."""

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import CommandHandler, ContextTypes

from language_learning_bot.bot.handlers.add_word import FALLBACK_KEY
from language_learning_bot.config import settings
from language_learning_bot.db.session import SessionLocal
from language_learning_bot.i18n import DEFAULT_LANGUAGE, lines, t
from language_learning_bot.languages import STUDY_LANGUAGES
from language_learning_bot.languages.base import LanguageProfile
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.services.review.modes import TYPING_FROM_DAYS
from language_learning_bot.services.cards.openai_api import ai_allowed


def info_text(language: LanguageProfile, ask_ai: bool, ui: str = DEFAULT_LANGUAGE) -> str:
    """`ui`: the language to write in."""
    form, lemma = language.form_example
    translation, word = language.translation_example

    adding = lines("info.adding", ui=ui, form=form, lemma=lemma, translation=translation, word=word)
    reviewing = lines(
        "info.reviewing",
        ui=ui,
        language=t(f"language.{language.code}", ui=ui).capitalize(),
        typing_days=TYPING_FROM_DAYS,
        new_per_day=settings.new_cards_per_day,
        forms_per_day=settings.new_forms_per_day,
        session_size=settings.review_session_size,
    )
    if ask_ai:
        adding += lines("info.adding_ai", ui=ui)
        reviewing += lines("info.reviewing_ai", ui=ui)

    return "\n".join([t("info.title", ui=ui), "", *adding, "", *reviewing, "", *lines("info.rest", ui=ui)])


async def info(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    async with SessionLocal() as session:
        user = await UserRepository(session).get_by_telegram_id(update.effective_user.id)
    # Before /start: the first language on offer
    onboarded = user is not None and user.is_onboarded
    language = STUDY_LANGUAGES[user.study_language] if onboarded else next(iter(STUDY_LANGUAGES.values()))

    ask_ai = context.bot_data.get(FALLBACK_KEY) is not None and ai_allowed(update.effective_user.id)
    html = info_text(language, ask_ai, (user and user.native_language) or DEFAULT_LANGUAGE)
    await update.message.reply_text(html, parse_mode=ParseMode.HTML)


handlers = [
    CommandHandler(["info", "help"], info),
]
