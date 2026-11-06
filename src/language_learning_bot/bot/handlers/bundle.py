"""/bundle <topic>: add a list of words for a topic in one go, after a preview.

The preview is a checklist (shared with /suggest): every new word starts ticked, the learner
unticks the ones they don't want and adds the rest.
"""

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from html import escape

from sqlalchemy.exc import IntegrityError
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.constants import ChatAction, ParseMode
from telegram.ext import CallbackQueryHandler, CommandHandler, ContextTypes

from language_learning_bot.bot.handlers.add_word import GENERATOR_KEY
from language_learning_bot.config import settings
from language_learning_bot.db.session import SessionLocal
from language_learning_bot.i18n import t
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
BUNDLES_KEY = "bundles"       # in user_data: bundle id -> PendingBundle waiting for "Add"

BUNDLE_PREFIX = "bundle:"
ADD = "add"
CANCEL = "cancel"
TOGGLE = "t"      # arg: the word's index among the new cards
PAGE = "p"        # arg: page number
ALL = "all"
NONE = "none"
NOOP = "noop"     # the page counter

# Telegram allows 4096 characters per message; longer lists are split
MESSAGE_LIMIT = 3800
MAX_PENDING = 5
# Word buttons per keyboard page, two to a row: Telegram allows 100 buttons per keyboard
PAGE_SIZE = 20


@dataclass
class PendingBundle:
    cards: list[CardData]  # the words not saved yet
    numbers: list[int]     # each card's number in the preview text
    selected: set[int] = field(default_factory=set)
    page: int = 0


async def bundle_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = await _load_user(update.effective_user.id)
    if user is None or not user.is_onboarded:
        await update.message.reply_text(t("common.setup_first"))
        return

    source: BundleSource | None = context.bot_data.get(SOURCE_KEY)
    if source is None:
        await update.message.reply_text(t("bundle.needs_ai"))
        return

    topic = " ".join(context.args).strip()
    if not topic:
        await update.message.reply_text(t("bundle.usage", max_size=MAX_SIZE), parse_mode=ParseMode.HTML)
        return

    language = STUDY_LANGUAGES[user.study_language]
    native = NATIVE_LANGUAGES[user.native_language]
    size = bundle_size(topic)

    status = await update.message.reply_text(
        t("bundle.picking", size=size, language=t(f"language.{language.code}"), topic=escape(topic)),
        parse_mode=ParseMode.HTML,
    )
    await status.chat.send_action(ChatAction.TYPING)

    try:
        response = await source.word_list(topic, size, language, native)
    except CardGenerationError:
        logger.exception("Bundle generation failed for %r", topic)
        await status.edit_text(t("bundle.failed"))
        return

    generator = context.bot_data.get(GENERATOR_KEY)
    store = generator.dictionaries.get(language.code) if isinstance(generator, DictionaryCardGenerator) else None
    # Dictionary lookups are blocking SQLite calls
    bundle = await asyncio.to_thread(build_bundle, response, store)

    if not bundle.cards:
        await status.edit_text(t("bundle.nothing_found", topic=escape(topic)))
        return

    new_cards = await _new_cards(user, bundle.cards)
    await show_preview(status, context, language, bundle, new_cards)


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    action, bundle_id, arg = _parse(query.data)
    all_pending = context.user_data.get(BUNDLES_KEY, {})
    pending: PendingBundle | None = all_pending.get(bundle_id)

    if pending is None:
        # Already handled, or the bot restarted since the preview
        await query.answer()
        await query.edit_message_reply_markup(reply_markup=None)
        await query.message.reply_text(t("bundle.expired"))
        return

    if action in {TOGGLE, PAGE, ALL, NONE, NOOP}:
        await query.answer()
        if action == NOOP:
            return
        if action == TOGGLE and arg is not None and 0 <= arg < len(pending.cards):
            pending.selected ^= {arg}
        elif action == PAGE and arg is not None:
            pending.page = arg
        elif action == ALL:
            pending.selected = set(range(len(pending.cards)))
        elif action == NONE:
            pending.selected = set()
        await query.edit_message_reply_markup(reply_markup=_checklist(bundle_id, pending))
        return

    if action == ADD and not pending.selected:
        await query.answer(t("bundle.pick_some"), show_alert=True)
        return

    await query.answer()
    all_pending.pop(bundle_id)

    if action == CANCEL:
        await query.edit_message_text(
            f"{query.message.text_html}\n\n<i>{t('bundle.not_added')}</i>",
            parse_mode=ParseMode.HTML,
        )
        return

    user = await _load_user(query.from_user.id)
    chosen = [card for index, card in enumerate(pending.cards) if index in pending.selected]
    added, total = await _add_all(user, chosen)
    result = t("bundle.added_one", total=total) if added == 1 else t("bundle.added_many", count=added, total=total)
    await query.edit_message_text(
        f"{query.message.text_html}\n\n<i>{result}</i>\n"
        f"<i>{t('bundle.daily_limit', per_day=settings.new_cards_per_day)}</i>",
        parse_mode=ParseMode.HTML,
    )


async def show_preview(
    status: Message,
    context: ContextTypes.DEFAULT_TYPE,
    language: LanguageProfile,
    bundle: Bundle,
    new_cards: list[CardData],
) -> None:
    new_keys = {(card.lemma, card.part_of_speech) for card in new_cards}
    numbers = []

    lines = [f"📦 <b>{escape(bundle.title)}</b> · {t('bundle.word_count', count=len(bundle.cards))}", ""]
    for number, card in enumerate(bundle.cards, start=1):
        is_new = (card.lemma, card.part_of_speech) in new_keys
        if is_new:
            numbers.append(number)
        saved = "" if is_new else " ✓"
        lines.append(f"{number}. <b>{escape(language.headword(card))}</b> — {escape(card.translation)}{saved}")
    if len(new_cards) < len(bundle.cards):
        lines += ["", f"<i>{t('bundle.already_saved')}</i>"]

    keyboard = None
    if new_cards:
        lines += ["", f"<i>{t('bundle.untick')}</i>"]
        bundle_id = uuid.uuid4().hex[:8]
        all_pending = context.user_data.setdefault(BUNDLES_KEY, {})
        # Saved new cards in preview order; the dictionary may give the same word twice
        cards = [card for card in bundle.cards if (card.lemma, card.part_of_speech) in new_keys]
        pending = PendingBundle(cards, numbers, selected=set(range(len(cards))))
        all_pending[bundle_id] = pending
        while len(all_pending) > MAX_PENDING:
            all_pending.pop(next(iter(all_pending)))
        keyboard = _checklist(bundle_id, pending)

    chunks = _split(lines)
    for chunk in chunks[:-1]:
        await status.reply_text(chunk, parse_mode=ParseMode.HTML)

    if not new_cards:
        chunks[-1] += f"\n\n<i>{t('bundle.have_all')}</i>"

    if len(chunks) == 1:
        await status.edit_text(chunks[0], parse_mode=ParseMode.HTML, reply_markup=keyboard)
    else:
        await status.delete()
        await status.chat.send_message(chunks[-1], parse_mode=ParseMode.HTML, reply_markup=keyboard)


def _checklist(bundle_id: str, pending: PendingBundle) -> InlineKeyboardMarkup:
    """A ✅/⬜ button per word on the current page, then paging, all/none, and Add/Cancel."""

    def button(text: str, action: str, arg: int | None = None) -> InlineKeyboardButton:
        data = f"{BUNDLE_PREFIX}{action}:{bundle_id}" + ("" if arg is None else f":{arg}")
        return InlineKeyboardButton(text, callback_data=data)

    pages = (len(pending.cards) + PAGE_SIZE - 1) // PAGE_SIZE
    page = min(max(pending.page, 0), pages - 1)
    start = page * PAGE_SIZE
    shown = range(start, min(start + PAGE_SIZE, len(pending.cards)))

    word_buttons = [
        button(
            f"{'✅' if index in pending.selected else '⬜'} {pending.numbers[index]}. {pending.cards[index].lemma}",
            TOGGLE, index,
        )
        for index in shown
    ]
    rows = [word_buttons[i:i + 2] for i in range(0, len(word_buttons), 2)]

    if pages > 1:
        rows.append([
            button("◀️", PAGE, (page - 1) % pages),
            button(f"{page + 1} / {pages}", NOOP),
            button("▶️", PAGE, (page + 1) % pages),
        ])
    if len(pending.cards) > 1:
        rows.append([button(t("button.select_all"), ALL), button(t("button.select_none"), NONE)])
    rows.append([
        button(t("button.add_selected", count=len(pending.selected)), ADD),
        button(t("button.cancel_bundle"), CANCEL),
    ])
    return InlineKeyboardMarkup(rows)


def _parse(data: str) -> tuple[str, str, int | None]:
    """"bundle:t:ab12cd34:3" -> ("t", "ab12cd34", 3)."""
    action, bundle_id, *rest = data.removeprefix(BUNDLE_PREFIX).split(":")
    return action, bundle_id, int(rest[0]) if rest else None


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
