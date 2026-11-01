"""/missing: words the dictionary didn't have, kept to describe later (e.g. with the agent)."""

from html import escape

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import CallbackQueryHandler, CommandHandler, ContextTypes

from language_learning_bot.db.session import SessionLocal
from language_learning_bot.i18n import t
from language_learning_bot.db.types import utcnow
from language_learning_bot.languages import STUDY_LANGUAGES
from language_learning_bot.models.user import User
from language_learning_bot.repositories.missing_words import MissingWordRepository
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.services.review.scheduler import format_interval

MISSING_PREFIX = "miss:"
CLEAR = "clear"
CONFIRM_CLEAR = "confirm"
CANCEL = "cancel"

MAX_SHOWN = 50


async def missing_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = await _load_user(update.effective_user.id)
    if user is None or not user.is_onboarded:
        await update.message.reply_text("Let's set up your languages first: /start")
        return

    html, keyboard = await _list_screen(user)
    await update.message.reply_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    action = query.data.removeprefix(MISSING_PREFIX)
    user = await _load_user(query.from_user.id)

    if action == CLEAR:
        await query.edit_message_text(
            "🗑 Clear the whole list of words to describe later?",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton(t("button.confirm_clear"), callback_data=MISSING_PREFIX + CONFIRM_CLEAR),
                InlineKeyboardButton(t("button.cancel"), callback_data=MISSING_PREFIX + CANCEL),
            ]]),
        )
        return

    if action == CONFIRM_CLEAR:
        async with SessionLocal() as session:
            await MissingWordRepository(session).clear(user.id, user.study_language)

    html, keyboard = await _list_screen(user)
    await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def _list_screen(user: User) -> tuple[str, InlineKeyboardMarkup | None]:
    async with SessionLocal() as session:
        missing = await MissingWordRepository(session).list(user.id, user.study_language)

    if not missing:
        return "✅ No missing words. Words the dictionary doesn't know will be listed here.", None

    language = STUDY_LANGUAGES[user.study_language]
    now = utcnow()
    lines = [
        f"📝 <b>Not found in the {language.name} dictionary</b> ({len(missing)})",
        "<i>Kept to describe later. They disappear from here once found.</i>",
        "",
    ]
    for number, word in enumerate(missing[:MAX_SHOWN], start=1):
        times = f" · {word.lookups}×" if word.lookups > 1 else ""
        lines.append(f"{number}. <b>{escape(word.text)}</b>{times} · {format_interval(now - word.last_seen)} ago")
    if len(missing) > MAX_SHOWN:
        lines.append(f"… and {len(missing) - MAX_SHOWN} more")

    keyboard = InlineKeyboardMarkup([[InlineKeyboardButton(t("button.clear_list"), callback_data=MISSING_PREFIX + CLEAR)]])
    return "\n".join(lines), keyboard


async def _load_user(telegram_id: int) -> User | None:
    async with SessionLocal() as session:
        return await UserRepository(session).get_by_telegram_id(telegram_id)


handlers = [
    CommandHandler("missing", missing_command),
    CallbackQueryHandler(on_callback, pattern=f"^{MISSING_PREFIX}"),
]
