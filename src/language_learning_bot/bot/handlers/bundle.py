"""/bundle <topic>: add a list of words for a topic in one go, after a preview.

The preview is a checklist (shared with /suggest and /lists): ✅/⬜ before every new word, all
ticked at first, and number keys to untick the ones the learner doesn't want before adding the rest.

A topic bundle also becomes a list (/lists) named after it, with the added words and the ones
already saved, so it can be reviewed on its own.
"""

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from html import escape

from sqlalchemy.exc import IntegrityError
from telegram import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.constants import ChatAction, ParseMode
from telegram.ext import CallbackQueryHandler, CommandHandler, ContextTypes

from language_learning_bot.bot.decks import DeckSnapshot, deck_snapshot, same_deck_revision
from language_learning_bot.bot.handlers.add_word import GENERATOR_KEY
from language_learning_bot.config import settings
from language_learning_bot.db.session import SessionLocal
from language_learning_bot.i18n import t
from language_learning_bot.languages import NATIVE_LANGUAGES, STUDY_LANGUAGES
from language_learning_bot.languages.base import LanguageProfile
from language_learning_bot.models.user import User
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.repositories.word_lists import WordListRepository
from language_learning_bot.repositories.words import WordRepository
from language_learning_bot.services.bundles import MAX_SIZE, Bundle, BundleSource, build_bundle, bundle_size
from language_learning_bot.services.cards.generator import CardGenerationError
from language_learning_bot.services.cards.models import CardData
from language_learning_bot.services.cards.openai_api import ai_allowed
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
# Number keys per keyboard page, 8 to a row: Telegram allows 100 buttons per keyboard
PAGE_SIZE = 40
KEYS_PER_ROW = 8


@dataclass
class Row:
    """One word of the preview."""
    headword: str
    translation: str
    index: int | None  # among the new cards; None if already saved
    card: CardData


@dataclass
class PendingBundle:
    title: str
    rows: list[Row]
    cards: list[CardData]  # the words not saved yet
    deck: DeckSnapshot
    selected: set[int] = field(default_factory=set)
    page: int = 0
    # The preview's messages, the last one with the keyboard, and the text each shows now
    messages: list[tuple[int, int]] = field(default_factory=list)  # (chat id, message id)
    shown: list[str] = field(default_factory=list)
    # Where the words go besides the vocabulary: an existing list, or a new one of this name
    list_id: int | None = None
    new_list_name: str | None = None

    @property
    def fills_list(self) -> bool:
        return self.list_id is not None or self.new_list_name is not None


async def bundle_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = await _load_user(update.effective_user.id)
    if user is None or not user.is_onboarded:
        await update.message.reply_text(t("common.setup_first"))
        return

    source: BundleSource | None = context.bot_data.get(SOURCE_KEY)
    if source is None:
        await update.message.reply_text(t("bundle.needs_ai"))
        return
    if not ai_allowed(user.telegram_id):
        await update.message.reply_text(t("ai.not_allowed"))
        return

    topic = " ".join(context.args).strip()
    if not topic:
        await update.message.reply_text(t("bundle.usage", max_size=MAX_SIZE), parse_mode=ParseMode.HTML)
        return

    language = STUDY_LANGUAGES[user.study_language]
    native = NATIVE_LANGUAGES[user.native_language]
    deck = deck_snapshot(user, context.user_data)
    size = bundle_size(topic)

    status = await update.message.reply_text(
        t("bundle.picking", size=size, language=t(f"language.{language.code}"), topic=escape(topic)),
        parse_mode=ParseMode.HTML,
    )
    await status.chat.send_action(ChatAction.TYPING)

    try:
        response = await source.word_list(topic, size, language, native)
    except CardGenerationError as error:
        if not error.message_key:
            logger.warning("Bundle generation failed (%s)", type(error).__name__)
        await status.edit_text(t(error.message_key or "bundle.failed"))
        return

    generator = context.bot_data.get(GENERATOR_KEY)
    store = generator.dictionaries.get(language.code) if isinstance(generator, DictionaryCardGenerator) else None
    # Dictionary lookups are blocking SQLite calls
    bundle = await asyncio.to_thread(build_bundle, response, store)

    if not bundle.cards:
        await status.edit_text(t("bundle.nothing_found", topic=escape(topic)))
        return

    new_cards = await unsaved_cards(user, bundle.cards)
    await show_preview(status, context, language, bundle, new_cards, deck, new_list_name=bundle.title)


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    action, bundle_id, arg = _parse(query.data)
    all_pending = context.user_data.get(BUNDLES_KEY, {})
    pending: PendingBundle | None = all_pending.get(bundle_id)

    user = await _load_user(query.from_user.id)
    if pending is None or user is None or pending.deck != deck_snapshot(user, context.user_data):
        all_pending.pop(bundle_id, None)
        # Already handled, or the bot restarted since the preview
        await query.answer()
        await query.edit_message_reply_markup(reply_markup=None)
        await query.message.reply_text(t("bundle.expired"))
        return

    if action in {TOGGLE, PAGE, ALL, NONE, NOOP}:
        await query.answer()
        if action == TOGGLE and arg is not None and 0 <= arg < len(pending.cards):
            pending.selected ^= {arg}
        elif action == PAGE and arg is not None:
            pending.page = arg
        elif action == ALL:
            pending.selected = set(range(len(pending.cards)))
        elif action == NONE:
            pending.selected = set()
        else:
            return
        await _update_preview(query, context, bundle_id, pending)
        return

    # With no new words at all, Add only fills the list with the saved ones
    if action == ADD and not pending.selected and pending.cards:
        await query.answer(t("bundle.pick_some"), show_alert=True)
        return

    await query.answer()
    all_pending.pop(bundle_id)
    # The ticks stay, so it's clear which words went in
    text = pending.shown[-1].removesuffix(f"\n\n<i>{t('bundle.untick')}</i>")

    if action == CANCEL:
        await query.edit_message_text(f"{text}\n\n<i>{t('bundle.not_added')}</i>", parse_mode=ParseMode.HTML)
        return

    chosen = [card for index, card in enumerate(pending.cards) if index in pending.selected]
    added, total = await _add_all(user, chosen)
    lines = [text, ""]
    if chosen:
        lines.append(f"<i>{t('bundle.added_one', total=total) if added == 1 else t('bundle.added_many', count=added, total=total)}</i>")
    if pending.fills_list:
        lines.append(f"<i>{await _fill_list(user, pending, chosen)}</i>")
    elif added:
        lines.append(f"<i>{t('bundle.daily_limit', per_day=settings.new_cards_per_day)}</i>")
    await query.edit_message_text("\n".join(lines), parse_mode=ParseMode.HTML)


async def _fill_list(user: User, pending: PendingBundle, chosen: list[CardData]) -> str:
    """Put the chosen new words and the ones saved already in the list; the line saying so."""

    chosen_keys = {(card.lemma, card.part_of_speech) for card in chosen}
    # In the order of the preview
    keys = [
        (row.card.lemma, row.card.part_of_speech) for row in pending.rows
        if row.index is None or (row.card.lemma, row.card.part_of_speech) in chosen_keys
    ]
    async with SessionLocal() as session:
        words = WordRepository(session)
        word_ids = [
            word.id for lemma, part_of_speech in keys
            if (word := await words.find(user.id, user.study_language, lemma, part_of_speech)) is not None
        ]
        lists = WordListRepository(session)
        word_list = await lists.get(pending.list_id, user.id) if pending.list_id is not None else None
        if word_list is None:
            # A new list, or the one being filled was deleted meanwhile
            name = pending.new_list_name or pending.title
            word_list = await lists.create_with_free_name(user.id, user.study_language, name)
        await lists.add_words(word_list.id, word_ids)
        count = len(await lists.word_ids(word_list.id))
    return t("lists.filled", name=escape(word_list.name), count=count)


async def show_preview(
    status: Message,
    context: ContextTypes.DEFAULT_TYPE,
    language: LanguageProfile,
    bundle: Bundle,
    new_cards: list[CardData],
    deck: DeckSnapshot,
    list_id: int | None = None,
    new_list_name: str | None = None,
) -> None:
    """A checklist of the bundle's words: new ones ticked, with number keys to untick them.
    With `list_id` or `new_list_name`, adding also puts the words (new and saved) in that list."""

    if not same_deck_revision(deck, context.user_data):
        await status.edit_text(t("bundle.expired"))
        return
    new_keys = {(card.lemma, card.part_of_speech) for card in new_cards}
    # Saved new cards in preview order; the dictionary may give the same word twice
    cards = [card for card in bundle.cards if (card.lemma, card.part_of_speech) in new_keys]
    rows = []
    new_count = 0
    for card in bundle.cards:
        index = None
        if (card.lemma, card.part_of_speech) in new_keys:
            index, new_count = new_count, new_count + 1
        rows.append(Row(language.headword(card), card.translation, index, card))
    pending = PendingBundle(
        bundle.title, rows, cards, deck, selected=set(range(len(cards))), list_id=list_id, new_list_name=new_list_name,
    )

    chunks = split_lines(_preview_lines(pending))
    keyboard = None
    if cards or pending.fills_list:
        bundle_id = uuid.uuid4().hex[:8]
        all_pending = context.user_data.setdefault(BUNDLES_KEY, {})
        all_pending[bundle_id] = pending
        while len(all_pending) > MAX_PENDING:
            all_pending.pop(next(iter(all_pending)))
        keyboard = _keyboard(bundle_id, pending)
    else:
        chunks[-1] += f"\n\n<i>{t('bundle.have_all')}</i>"

    for chunk in chunks[:-1]:
        sent = await status.reply_text(chunk, parse_mode=ParseMode.HTML)
        pending.messages.append((sent.chat_id, sent.message_id))

    if len(chunks) == 1:
        await status.edit_text(chunks[0], parse_mode=ParseMode.HTML, reply_markup=keyboard)
        last = status
    else:
        await status.delete()
        last = await status.chat.send_message(chunks[-1], parse_mode=ParseMode.HTML, reply_markup=keyboard)
    pending.messages.append((last.chat_id, last.message_id))
    pending.shown = chunks


def _preview_lines(pending: PendingBundle) -> list[str]:
    lines = [f"📦 <b>{escape(pending.title)}</b> · {t('bundle.word_count', count=len(pending.rows))}", ""]
    for number, row in enumerate(pending.rows, start=1):
        word = f"{number}. <b>{escape(row.headword)}</b> — {escape(row.translation)}"
        if row.index is None:
            lines.append(f"✓ {word}")
        else:
            lines.append(f"{'✅' if row.index in pending.selected else '⬜'} {word}")

    if len(pending.cards) < len(pending.rows):
        lines += ["", f"<i>{t('bundle.already_saved')}</i>"]
    if pending.cards:
        lines += ["", f"<i>{t('bundle.untick')}</i>"]
    return lines


def _add_label(pending: PendingBundle) -> str:
    if not pending.cards:
        return t("button.save_list") if pending.list_id is None else t("button.add_to_list")
    return t("button.add_selected", count=len(pending.selected))


async def _update_preview(
    query: CallbackQuery,
    context: ContextTypes.DEFAULT_TYPE,
    bundle_id: str,
    pending: PendingBundle,
) -> None:
    """Redraw the ticks in whichever parts of the preview changed, and the keyboard."""

    # ✅ and ⬜ are the same length, so the parts split where they did before
    chunks = split_lines(_preview_lines(pending))
    for (chat_id, message_id), old, new in zip(pending.messages[:-1], pending.shown, chunks):
        if new != old:
            await context.bot.edit_message_text(new, chat_id=chat_id, message_id=message_id, parse_mode=ParseMode.HTML)

    keyboard = _keyboard(bundle_id, pending)
    if chunks[-1] != pending.shown[-1]:
        await query.edit_message_text(chunks[-1], parse_mode=ParseMode.HTML, reply_markup=keyboard)
    else:
        await query.edit_message_reply_markup(reply_markup=keyboard)
    pending.shown = chunks


def _keyboard(bundle_id: str, pending: PendingBundle) -> InlineKeyboardMarkup:
    """Number keys that tick and untick words, then paging, all/none, and Add/Cancel."""

    def button(text: str, action: str, arg: int | None = None) -> InlineKeyboardButton:
        data = f"{BUNDLE_PREFIX}{action}:{bundle_id}" + ("" if arg is None else f":{arg}")
        return InlineKeyboardButton(text, callback_data=data)

    new_rows = [(number, row) for number, row in enumerate(pending.rows, start=1) if row.index is not None]
    pages = max(1, (len(new_rows) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(pending.page, 0), pages - 1)
    shown = new_rows[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]

    keys = [button(str(number), TOGGLE, row.index) for number, row in shown]
    rows = [keys[i:i + KEYS_PER_ROW] for i in range(0, len(keys), KEYS_PER_ROW)]

    if pages > 1:
        rows.append([
            button("◀️", PAGE, (page - 1) % pages),
            button(f"{page + 1} / {pages}", NOOP),
            button("▶️", PAGE, (page + 1) % pages),
        ])
    if len(pending.cards) > 1:
        rows.append([button(t("button.select_all"), ALL), button(t("button.select_none"), NONE)])
    rows.append([
        button(_add_label(pending), ADD),
        button(t("button.cancel_bundle"), CANCEL),
    ])
    return InlineKeyboardMarkup(rows)


def _parse(data: str) -> tuple[str, str, int | None]:
    """"bundle:t:ab12cd34:3" -> ("t", "ab12cd34", 3)."""
    action, bundle_id, *rest = data.removeprefix(BUNDLE_PREFIX).split(":")
    return action, bundle_id, int(rest[0]) if rest else None


def split_lines(lines: list[str]) -> list[str]:
    """Join lines into messages that fit Telegram's limit."""
    chunks = [""]
    for line in lines:
        if chunks[-1] and len(chunks[-1]) + len(line) + 1 > MESSAGE_LIMIT:
            chunks.append("")
        chunks[-1] = f"{chunks[-1]}\n{line}" if chunks[-1] else line
    return chunks


async def unsaved_cards(user: User, cards: list[CardData]) -> list[CardData]:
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
    CommandHandler("bundle", bundle_command, block=False),
    CallbackQueryHandler(on_callback, pattern=f"^{BUNDLE_PREFIX}"),
]
