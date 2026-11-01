"""/bundle <topic>: add a list of words for a topic in one go, after a preview."""

import asyncio
import logging
import uuid
from html import escape

from sqlalchemy.exc import IntegrityError
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.constants import ChatAction, ParseMode
from telegram.ext import CallbackQueryHandler, CommandHandler, ContextTypes

from language_learning_bot.bot.handlers.add_word import GENERATOR_KEY
from language_learning_bot.config import settings
from language_learning_bot.db.session import SessionLocal
from language_learning_bot.languages import NATIVE_LANGUAGES, STUDY_LANGUAGES
from language_learning_bot.languages.base import LanguageProfile
from language_learning_bot.models.user import User
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.repositories.words import WordRepository
from language_learning_bot.services.bundles import MAX_SIZE, Bundle, BundleSource, build_bundle, bundle_size
from language_learning_bot.services.cards.generator import CardGenerationError
from language_learning_bot.services.cards.models import CardData
from language_learning_bot.services.dictionary.generator import DictionaryCardGenerator

logger = logging.getLogger(__name__)

SOURCE_KEY = "bundle_source"  # in bot_data: a BundleSource, or None without the AI
BUNDLES_KEY = "bundles"       # in user_data: bundle id -> new cards waiting for "Add"

BUNDLE_PREFIX = "bundle:"
ADD = "add"
CANCEL = "cancel"

# Telegram allows 4096 characters per message; longer lists are split
MESSAGE_LIMIT = 3800
MAX_PENDING = 5

USAGE = (
    "📦 <b>Word bundles</b>\n"
    "Send /bundle and a topic, and I'll pick the words for you:\n"
    "<i>/bundle top 50 slang words</i>\n"
    "<i>/bundle kitchen</i>\n"
    "<i>/bundle phrasal verbs for work</i>\n\n"
    f"Add a number for the size (up to {MAX_SIZE}); you'll see the list before anything is added."
)


async def bundle_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = await _load_user(update.effective_user.id)
    if user is None or not user.is_onboarded:
        await update.message.reply_text("Let's set up your languages first: /start")
        return

    source: BundleSource | None = context.bot_data.get(SOURCE_KEY)
    if source is None:
        await update.message.reply_text("📦 Bundles need the AI, which is turned off (AGENT_FALLBACK=false).")
        return

    topic = " ".join(context.args).strip()
    if not topic:
        await update.message.reply_text(USAGE, parse_mode=ParseMode.HTML)
        return

    language = STUDY_LANGUAGES[user.study_language]
    native = NATIVE_LANGUAGES[user.native_language]
    size = bundle_size(topic)

    status = await update.message.reply_text(
        f"📦 Picking {size} {language.name} words for «{escape(topic)}»… This can take a minute.",
        parse_mode=ParseMode.HTML,
    )
    await status.chat.send_action(ChatAction.TYPING)

    try:
        response = await source.word_list(topic, size, language, native)
    except CardGenerationError:
        logger.exception("Bundle generation failed for %r", topic)
        await status.edit_text("⚠️ Couldn't make the list right now. Please try again in a moment.")
        return

    generator = context.bot_data.get(GENERATOR_KEY)
    store = generator.dictionaries.get(language.code) if isinstance(generator, DictionaryCardGenerator) else None
    # Dictionary lookups are blocking SQLite calls
    bundle = await asyncio.to_thread(build_bundle, response, store)

    if not bundle.cards:
        await status.edit_text(f"🤷 I couldn't find words for «{escape(topic)}». Try another topic.")
        return

    new_cards = await _new_cards(user, bundle.cards)
    await _show_preview(status, context, language, bundle, new_cards)


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    action, _, bundle_id = query.data.removeprefix(BUNDLE_PREFIX).partition(":")

    pending = context.user_data.get(BUNDLES_KEY, {}).pop(bundle_id, None)
    if pending is None:
        # Already handled, or the bot restarted since the preview
        await query.edit_message_reply_markup(reply_markup=None)
        await query.message.reply_text("This list is no longer available. Send /bundle again.")
        return

    if action == CANCEL:
        await query.edit_message_text(query.message.text_html + "\n\n<i>✖️ Not added</i>", parse_mode=ParseMode.HTML)
        return

    user = await _load_user(query.from_user.id)
    added, total = await _add_all(user, pending)
    await query.edit_message_text(
        query.message.text_html
        + f"\n\n<i>✅ Added {added} {'word' if added == 1 else 'words'} · {total} in your list.</i>\n"
        f"<i>New words come into /review up to {settings.new_cards_per_day} a day.</i>",
        parse_mode=ParseMode.HTML,
    )


async def _show_preview(
    status: Message,
    context: ContextTypes.DEFAULT_TYPE,
    language: LanguageProfile,
    bundle: Bundle,
    new_cards: list[CardData],
) -> None:
    new_keys = {(card.lemma, card.part_of_speech) for card in new_cards}

    lines = [f"📦 <b>{escape(bundle.title)}</b> · {len(bundle.cards)} words", ""]
    for number, card in enumerate(bundle.cards, start=1):
        saved = "" if (card.lemma, card.part_of_speech) in new_keys else " ✓"
        lines.append(f"{number}. <b>{escape(language.headword(card))}</b> — {escape(card.translation)}{saved}")
    if len(new_cards) < len(bundle.cards):
        lines += ["", "<i>✓ already in your list</i>"]

    chunks = _split(lines)
    for chunk in chunks[:-1]:
        await status.reply_text(chunk, parse_mode=ParseMode.HTML)

    keyboard = None
    if new_cards:
        bundle_id = uuid.uuid4().hex[:8]
        pending = context.user_data.setdefault(BUNDLES_KEY, {})
        pending[bundle_id] = new_cards
        while len(pending) > MAX_PENDING:
            pending.pop(next(iter(pending)))
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton(f"➕ Add {len(new_cards)} new", callback_data=f"{BUNDLE_PREFIX}{ADD}:{bundle_id}"),
            InlineKeyboardButton("✖️ Cancel", callback_data=f"{BUNDLE_PREFIX}{CANCEL}:{bundle_id}"),
        ]])
    else:
        chunks[-1] += "\n\n<i>You have all of these already.</i>"

    if len(chunks) == 1:
        await status.edit_text(chunks[0], parse_mode=ParseMode.HTML, reply_markup=keyboard)
    else:
        await status.delete()
        await status.chat.send_message(chunks[-1], parse_mode=ParseMode.HTML, reply_markup=keyboard)


def _split(lines: list[str]) -> list[str]:
    """Join lines into messages that fit Telegram's limit."""
    chunks = [""]
    for line in lines:
        if chunks[-1] and len(chunks[-1]) + len(line) + 1 > MESSAGE_LIMIT:
            chunks.append("")
        chunks[-1] = f"{chunks[-1]}\n{line}" if chunks[-1] else line
    return chunks


async def _new_cards(user: User, cards: list[CardData]) -> list[CardData]:
    async with SessionLocal() as session:
        repo = WordRepository(session)
        return [
            card for card in cards
            if await repo.find(user.id, user.study_language, card.lemma, card.part_of_speech) is None
        ]


async def _add_all(user: User, cards: list[CardData]) -> tuple[int, int]:
    """Save the cards; returns (how many were added, words in the list now)."""
    added = 0
    async with SessionLocal() as session:
        repo = WordRepository(session)
        for card in cards:
            try:
                await repo.create(
                    user_id=user.id,
                    language=user.study_language,
                    native_language=user.native_language,
                    lemma=card.lemma,
                    part_of_speech=card.part_of_speech,
                    translation=card.translation,
                    forms=card.forms,
                    examples=[example.model_dump() for example in card.examples],
                    notes=card.notes,
                )
            except IntegrityError:
                # Added in the meantime, e.g. by hand
                await session.rollback()
            else:
                added += 1
        total = await repo.count(user.id, user.study_language)
    return added, total


async def _load_user(telegram_id: int) -> User | None:
    async with SessionLocal() as session:
        return await UserRepository(session).get_by_telegram_id(telegram_id)


handlers = [
    CommandHandler("bundle", bundle_command),
    CallbackQueryHandler(on_callback, pattern=f"^{BUNDLE_PREFIX}"),
]
