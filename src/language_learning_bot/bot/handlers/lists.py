"""/lists: named lists of words ("Travel", "Slang: top 50"), reviewed and practised on their own.

A list is made by hand (a name, then its words: typed, or picked from the saved ones), or from
/bundle, which saves each topic as one.
Its screen offers Review (the usual FSRS session, only this list's words, new ones without the
daily limit), Practice (the /practice menu for these words), adding words by hand or more on the
same topic from the AI, the word list itself, renaming and deleting. Words stay in the vocabulary
when they're taken out of a list or the list is deleted.
"""

import asyncio
import logging
import re
from dataclasses import dataclass, field
from html import escape

from sqlalchemy.exc import IntegrityError
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.constants import ChatAction, ParseMode
from telegram.error import TelegramError
from telegram.ext import (
    ApplicationHandlerStop,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from language_learning_bot.bot.decks import DeckSnapshot, deck_snapshot
from language_learning_bot.bot.handlers import bundle, review
from language_learning_bot.bot.handlers.add_word import FALLBACK_KEY, GENERATOR_KEY, split_words
from language_learning_bot.bot.keyboards.review import practice_menu_keyboard
from language_learning_bot.bot.updates import prepare_in_background
from language_learning_bot.db.session import SessionLocal
from language_learning_bot.db.types import utcnow
from language_learning_bot.i18n import t
from language_learning_bot.languages import NATIVE_LANGUAGES, STUDY_LANGUAGES
from language_learning_bot.languages.base import InvalidInput
from language_learning_bot.models.user import User
from language_learning_bot.models.word_list import WordList
from language_learning_bot.repositories.reviews import ReviewRepository
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.repositories.word_lists import WordListRepository
from language_learning_bot.repositories.words import WordRepository
from language_learning_bot.services.bundles import Bundle, BundleSource, build_bundle
from language_learning_bot.services.cards.generator import CardGenerationError
from language_learning_bot.services.cards.models import CardData
from language_learning_bot.services.dictionary.generator import DictionaryCardGenerator
from language_learning_bot.services.dictionary.normalize import normalize
from language_learning_bot.services.review.due import load_queue

logger = logging.getLogger(__name__)

LISTS_PREFIX = "lists:"
OPEN = "open"      # arg: list id
ALL = "all"        # back to all lists
NEW = "new"
REVIEW = "rev"
PRACTICE = "prac"
ADD = "add"        # asks how: TYPE or PICK
TYPE = "type"      # words typed by hand
PICK = "pick"      # words picked from the saved ones, on a checklist:
PICK_TOGGLE = "pt"  # arg: word id
PICK_PAGE = "pp"    # arg: page
PICK_SEARCH = "ps"
PICK_ALL = "pa"     # drop the search
PICK_ADD = "padd"
NOOP = "noop"
MORE = "more"      # more on the same topic, from the AI
WORDS = "words"
REMOVE = "rm"
RENAME = "ren"
DELETE = "del"
DELETE_SURE = "delok"
CANCEL = "cancel"  # arg: list id to go back to, or none for all lists

# in user_data: what the next text message is for, (kind, list id or None, prompt message id, extra)
INPUT_KEY = "lists_input"
_PREPARING_KEY = "list_preparing"
NAME, RENAMING, ADDING, REMOVING, SEARCHING = "name", "rename", "add", "remove", "search"
PICKER_KEY = "lists_picker"  # in user_data: the Picker on screen

PICK_PAGE_SIZE = 20
KEYS_PER_ROW = 5

MAX_NAME_LENGTH = 60
MAX_WORDS_PER_MESSAGE = 50
MORE_SIZE = 15
# Words of the list shown to the AI for "more like this"
TOPIC_SAMPLE = 40
MESSAGE_LIMIT = 3800


@dataclass
class Choice:
    word_id: int
    headword: str
    translation: str
    # What a search looks in: the word, its headword and translation, accents and case ignored
    haystack: str


@dataclass
class Picker:
    """Saved words not in the list yet, to tick and add; the search keeps the ticks."""
    list_id: int
    choices: list[Choice]  # newest first
    selected: set[int] = field(default_factory=set)  # word ids
    page: int = 0
    search: str | None = None

    @property
    def shown(self) -> list[Choice]:
        if not self.search:
            return self.choices
        needle = normalize(self.search)
        return [choice for choice in self.choices if needle in choice.haystack]


async def lists_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = await _load_user(update.effective_user.id)
    if user is None or not user.is_onboarded:
        await update.message.reply_text(t("common.setup_first"))
        return

    context.user_data.pop(INPUT_KEY, None)
    html, keyboard = await _all_lists_screen(user)
    await update.message.reply_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    action, list_id, arg = _parse(query.data)
    user = await _load_user(query.from_user.id)

    if action == NEW:
        await query.answer()
        context.user_data[INPUT_KEY] = (NAME, None, query.message.message_id, None)
        await query.edit_message_text(t("lists.send_name"), reply_markup=_cancel_keyboard(None))
        return

    if action in {ALL, CANCEL} and list_id is None:
        await query.answer()
        context.user_data.pop(INPUT_KEY, None)
        html, keyboard = await _all_lists_screen(user)
        await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)
        return

    async with SessionLocal() as session:
        word_list = await WordListRepository(session).get(list_id, user.id) if list_id is not None else None
    if word_list is None or word_list.language != user.study_language:
        await query.answer(t("lists.gone"), show_alert=True)
        html, keyboard = await _all_lists_screen(user)
        await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)
        return

    if action in {OPEN, CANCEL}:
        await query.answer()
        context.user_data.pop(INPUT_KEY, None)
        context.user_data.pop(PICKER_KEY, None)
        html, keyboard = await _list_screen(user, word_list)
        await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)
    elif action == REVIEW:
        await query.answer()
        await review.start_review(query.message, context, user, word_list)
    elif action == PRACTICE:
        await query.answer()
        await query.message.reply_text(
            f"📂 <b>{escape(word_list.name)}</b>\n\n{t('practice.menu')}",
            parse_mode=ParseMode.HTML,
            reply_markup=practice_menu_keyboard(word_list.id),
        )
    elif action == ADD:
        await query.answer()
        await query.edit_message_text(
            t("lists.how_to_fill", name=escape(word_list.name)),
            parse_mode=ParseMode.HTML,
            reply_markup=_fill_keyboard(word_list.id),
        )
    elif action == PICK:
        await _start_picker(query, context, user, word_list)
    elif action in {PICK_TOGGLE, PICK_PAGE, PICK_SEARCH, PICK_ALL, PICK_ADD, NOOP}:
        await _on_picker(query, context, user, word_list, action, arg)
    elif action == TYPE:
        await query.answer()
        context.user_data[INPUT_KEY] = (ADDING, word_list.id, query.message.message_id, None)
        await query.edit_message_text(
            t("lists.send_words", name=escape(word_list.name), max=MAX_WORDS_PER_MESSAGE),
            parse_mode=ParseMode.HTML,
            reply_markup=_cancel_keyboard(word_list.id),
        )
    elif action == MORE:
        source = context.bot_data.get(bundle.SOURCE_KEY)
        if source is None:
            await query.answer(t("bundle.needs_ai"), show_alert=True)
            return
        if context.user_data.get(_PREPARING_KEY):
            await query.answer(t("ai.busy"), show_alert=True)
            return
        await query.answer()
        deck = deck_snapshot(user, context.user_data)
        prepare_in_background(
            update, context, _PREPARING_KEY, _more_like_this(query, context, user, word_list, deck, source),
        )
    elif action == WORDS:
        await query.answer()
        await _send_words(query.message, user, word_list)
    elif action == REMOVE:
        await query.answer()
        async with SessionLocal() as session:
            words = await WordListRepository(session).words(word_list.id)
        prompt = await query.message.reply_text(
            t("lists.send_numbers", name=escape(word_list.name)),
            parse_mode=ParseMode.HTML,
            reply_markup=_cancel_keyboard(word_list.id),
        )
        # Numbered as on the screen just shown, even if the list changes meanwhile
        context.user_data[INPUT_KEY] = (REMOVING, word_list.id, prompt.message_id, [word.id for word in words])
    elif action == RENAME:
        await query.answer()
        context.user_data[INPUT_KEY] = (RENAMING, word_list.id, query.message.message_id, None)
        await query.edit_message_text(
            t("lists.send_new_name", name=escape(word_list.name)),
            parse_mode=ParseMode.HTML,
            reply_markup=_cancel_keyboard(word_list.id),
        )
    elif action == DELETE:
        await query.answer()
        await query.edit_message_text(
            t("lists.delete_sure", name=escape(word_list.name)),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[
                _button(t("button.delete_list"), DELETE_SURE, word_list.id),
                _button(t("button.cancel"), OPEN, word_list.id),
            ]]),
        )
    elif action == DELETE_SURE:
        await query.answer()
        async with SessionLocal() as session:
            await WordListRepository(session).delete(word_list)
        html, keyboard = await _all_lists_screen(user)
        deleted = t("lists.deleted", name=escape(word_list.name))
        await query.edit_message_text(f"<i>{deleted}</i>\n\n{html}", parse_mode=ParseMode.HTML, reply_markup=keyboard)
    else:
        await query.answer()


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """A list's name, its words, or the numbers of words to take out; passes through otherwise."""

    pending = context.user_data.pop(INPUT_KEY, None)
    if pending is None:
        return

    kind, list_id, prompt_id, extra = pending
    user = await _load_user(update.effective_user.id)
    text = update.message.text.strip()
    await _remove_keyboard(context, update.effective_chat.id, prompt_id)

    if kind in {NAME, RENAMING}:
        await _apply_name(update.message, context, user, pending, text)
        raise ApplicationHandlerStop

    async with SessionLocal() as session:
        word_list = await WordListRepository(session).get(list_id, user.id)
    if word_list is None or word_list.language != user.study_language:
        await update.message.reply_text(t("lists.gone"))
        raise ApplicationHandlerStop

    if kind == ADDING:
        if context.user_data.get(_PREPARING_KEY):
            context.user_data[INPUT_KEY] = pending
            await update.message.reply_text(t("ai.busy"))
        else:
            deck = deck_snapshot(user, context.user_data)
            prepare_in_background(
                update, context, _PREPARING_KEY, _add_typed_words(update.message, context, user, word_list, text, deck),
            )
    elif kind == SEARCHING:
        picker: Picker | None = context.user_data.get(PICKER_KEY)
        if picker is None or picker.list_id != word_list.id:
            await update.message.reply_text(t("lists.pick_expired"))
        else:
            picker.search, picker.page = " ".join(text.split()), 0
            html, keyboard = _picker_screen(word_list, picker)
            await update.message.reply_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)
    elif kind == REMOVING:
        await _remove_numbered(update.message, user, word_list, extra, text)
    raise ApplicationHandlerStop


async def _apply_name(message: Message, context: ContextTypes.DEFAULT_TYPE, user: User, pending: tuple, text: str) -> None:
    kind, list_id, _, _ = pending
    name = " ".join(text.split())

    if not name or len(name) > MAX_NAME_LENGTH:
        prompt = await message.reply_text(t("lists.name_length", max=MAX_NAME_LENGTH), reply_markup=_cancel_keyboard(list_id))
        context.user_data[INPUT_KEY] = (kind, list_id, prompt.message_id, None)
        return

    async with SessionLocal() as session:
        lists = WordListRepository(session)
        try:
            if kind == NAME:
                word_list = await lists.create(user.id, user.study_language, name)
            else:
                word_list = await lists.get(list_id, user.id)
                if word_list is None:
                    await message.reply_text(t("lists.gone"))
                    return
                await lists.rename(word_list, name)
        except IntegrityError:
            prompt = await message.reply_text(
                t("lists.name_taken", name=escape(name)), parse_mode=ParseMode.HTML, reply_markup=_cancel_keyboard(list_id),
            )
            context.user_data[INPUT_KEY] = (kind, list_id, prompt.message_id, None)
            return

    if kind == NAME:
        # Straight on to its words
        await message.reply_text(
            t("lists.created", name=escape(word_list.name)) + "\n\n" + t("lists.how_to_fill", name=escape(word_list.name)),
            parse_mode=ParseMode.HTML,
            reply_markup=_fill_keyboard(word_list.id),
        )
        return

    html, keyboard = await _list_screen(user, word_list)
    await message.reply_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def _start_picker(query, context: ContextTypes.DEFAULT_TYPE, user: User, word_list: WordList) -> None:
    language = STUDY_LANGUAGES[user.study_language]
    async with SessionLocal() as session:
        in_list = await WordListRepository(session).word_ids(word_list.id)
        saved = await WordRepository(session).list_all(user.id, user.study_language)

    choices = []
    for word in saved:
        if word.id in in_list:
            continue
        headword = language.headword(CardData.from_word(word))
        haystack = normalize(" ".join([word.lemma, headword, word.translation]))
        choices.append(Choice(word.id, headword, word.translation, haystack))

    if not choices:
        await query.answer(t("lists.pick_none"), show_alert=True)
        return

    await query.answer()
    picker = Picker(word_list.id, choices)
    context.user_data[PICKER_KEY] = picker
    html, keyboard = _picker_screen(word_list, picker)
    await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def _on_picker(
    query,
    context: ContextTypes.DEFAULT_TYPE,
    user: User,
    word_list: WordList,
    action: str,
    arg: int | None,
) -> None:
    picker: Picker | None = context.user_data.get(PICKER_KEY)
    if picker is None or picker.list_id != word_list.id:
        # The bot restarted, or another list's picker replaced this one
        await query.answer(t("lists.pick_expired"), show_alert=True)
        await query.edit_message_reply_markup(reply_markup=None)
        return

    if action == PICK_ADD:
        if not picker.selected:
            await query.answer(t("bundle.pick_some"), show_alert=True)
            return
        await query.answer()
        context.user_data.pop(PICKER_KEY)
        ordered = [choice.word_id for choice in picker.choices if choice.word_id in picker.selected]
        async with SessionLocal() as session:
            added = await WordListRepository(session).add_words(word_list.id, ordered)
        html, keyboard = await _list_screen(user, word_list)
        note = t("lists.added", count=added)
        await query.edit_message_text(f"<i>{note}</i>\n\n{html}", parse_mode=ParseMode.HTML, reply_markup=keyboard)
        return

    if action == PICK_SEARCH:
        await query.answer()
        prompt = await query.message.reply_text(t("lists.pick_search_prompt"), reply_markup=_cancel_search_keyboard(word_list.id))
        context.user_data[INPUT_KEY] = (SEARCHING, word_list.id, prompt.message_id, None)
        # The old checklist stays for reference; the search result comes as a new one
        await query.edit_message_reply_markup(reply_markup=None)
        return

    await query.answer()
    context.user_data.pop(INPUT_KEY, None)  # a search prompt's Cancel
    if action == PICK_TOGGLE and arg is not None:
        picker.selected ^= {arg}
    elif action == PICK_PAGE and arg is not None:
        picker.page = arg
    elif action == PICK_ALL:
        picker.search, picker.page = None, 0
    else:
        return
    html, keyboard = _picker_screen(word_list, picker)
    await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)


def _picker_screen(word_list: WordList, picker: Picker) -> tuple[str, InlineKeyboardMarkup]:
    shown = picker.shown
    pages = max(1, (len(shown) + PICK_PAGE_SIZE - 1) // PICK_PAGE_SIZE)
    page = min(max(picker.page, 0), pages - 1)
    first = page * PICK_PAGE_SIZE
    on_page = list(enumerate(shown[first:first + PICK_PAGE_SIZE], start=first + 1))

    lines = [f"📂 <b>{escape(word_list.name)}</b> · {t('lists.pick_title')}"]
    if picker.search:
        lines.append(f"🔎 <i>{escape(picker.search)}</i>")
    lines.append("")
    for number, choice in on_page:
        tick = "✅" if choice.word_id in picker.selected else "⬜"
        lines.append(f"{tick} {number}. <b>{escape(choice.headword)}</b> — {escape(choice.translation)}")
    if not on_page:
        lines.append(t("lists.pick_no_match"))
    lines += ["", f"<i>{t('lists.pick_hint')}</i>"]

    keys = [_button(str(number), PICK_TOGGLE, word_list.id, choice.word_id) for number, choice in on_page]
    rows = [keys[i:i + KEYS_PER_ROW] for i in range(0, len(keys), KEYS_PER_ROW)]
    if pages > 1:
        rows.append([
            _button("◀️", PICK_PAGE, word_list.id, (page - 1) % pages),
            _button(f"{page + 1} / {pages}", NOOP, word_list.id),
            _button("▶️", PICK_PAGE, word_list.id, (page + 1) % pages),
        ])
    search_row = [_button(t("button.search"), PICK_SEARCH, word_list.id)]
    if picker.search:
        search_row.append(_button(t("button.show_all"), PICK_ALL, word_list.id))
    rows.append(search_row)
    rows.append([
        _button(t("button.add_selected", count=len(picker.selected)), PICK_ADD, word_list.id),
        _button(t("button.cancel"), CANCEL, word_list.id),
    ])
    return "\n".join(lines), InlineKeyboardMarkup(rows)


async def _add_typed_words(
    message: Message,
    context: ContextTypes.DEFAULT_TYPE,
    user: User,
    word_list: WordList,
    text: str,
    deck: DeckSnapshot,
) -> None:
    """Cards for the typed words, as a checklist; adding puts them (and saved ones) in the list."""

    words = split_words(text)[:MAX_WORDS_PER_MESSAGE]
    language = STUDY_LANGUAGES[user.study_language]
    status = await message.reply_text(t("lists.looking_up", count=len(words)))
    await status.chat.send_action(ChatAction.TYPING)

    cards, not_found = await _look_up(context, user, words)
    if not cards:
        await status.edit_text(t("lists.nothing_found", words=escape(", ".join(not_found))), parse_mode=ParseMode.HTML)
        return

    new_cards = await bundle.unsaved_cards(user, cards)
    await bundle.show_preview(
        status, context, language, Bundle(word_list.name, cards), new_cards, deck, list_id=word_list.id,
    )
    if not_found:
        await message.reply_text(t("lists.not_found", words=escape(", ".join(not_found))), parse_mode=ParseMode.HTML)


async def _look_up(context: ContextTypes.DEFAULT_TYPE, user: User, words: list[str]) -> tuple[list[CardData], list[str]]:
    """The best card for each word, as adding it by hand would find (the AI when the dictionary
    has nothing); and the words neither knows."""

    language = STUDY_LANGUAGES[user.study_language]
    native = NATIVE_LANGUAGES[user.native_language]
    generators = [context.bot_data[GENERATOR_KEY], context.bot_data.get(FALLBACK_KEY)]

    cards: list[CardData] = []
    not_found = []
    for word in words:
        card = None
        for generator in filter(None, generators):
            try:
                card = (await generator.generate(word, language, native)).cards[0]
                break
            except InvalidInput:
                continue
            except CardGenerationError as error:
                logger.warning("List card generation failed (%s)", type(error).__name__)
                continue
        if card is None:
            not_found.append(word)
        elif (card.lemma, card.part_of_speech) not in {(c.lemma, c.part_of_speech) for c in cards}:
            cards.append(card)
    return cards, not_found


async def _remove_numbered(message: Message, user: User, word_list: WordList, word_ids: list[int], text: str) -> None:
    numbers = {int(number) for number in re.findall(r"\d+", text)}
    chosen = [word_ids[number - 1] for number in sorted(numbers) if 1 <= number <= len(word_ids)]

    async with SessionLocal() as session:
        await WordListRepository(session).remove_words(word_list.id, chosen)

    html, keyboard = await _list_screen(user, word_list)
    removed = t("lists.removed", count=len(chosen))
    await message.reply_text(f"<i>{removed}</i>\n\n{html}", parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def _more_like_this(
    query, context: ContextTypes.DEFAULT_TYPE, user: User, word_list: WordList,
    deck: DeckSnapshot, source: BundleSource,
) -> None:
    language = STUDY_LANGUAGES[user.study_language]
    native = NATIVE_LANGUAGES[user.native_language]
    async with SessionLocal() as session:
        words = await WordListRepository(session).words(word_list.id)
    lemmas = [word.lemma for word in words]

    topic = f"more words on the same topic as the learner's list «{word_list.name}»"
    if lemmas:
        topic += ", which has: " + ", ".join(lemmas[:TOPIC_SAMPLE])

    status = await query.message.reply_text(
        t("lists.picking_more", name=escape(word_list.name)), parse_mode=ParseMode.HTML,
    )
    await status.chat.send_action(ChatAction.TYPING)
    try:
        response = await source.word_list(topic, MORE_SIZE, language, native, lemmas)
    except CardGenerationError as error:
        logger.warning("List suggestions failed (%s)", type(error).__name__)
        await status.edit_text(t(error.message_key or "bundle.failed"))
        return

    generator = context.bot_data.get(GENERATOR_KEY)
    store = generator.dictionaries.get(language.code) if isinstance(generator, DictionaryCardGenerator) else None
    # Dictionary lookups are blocking SQLite calls
    more = await asyncio.to_thread(build_bundle, response, store)
    if not more.cards:
        await status.edit_text(t("bundle.failed"))
        return

    new_cards = await bundle.unsaved_cards(user, more.cards)
    await bundle.show_preview(
        status, context, language, Bundle(word_list.name, more.cards), new_cards, deck, list_id=word_list.id,
    )


async def _send_words(message: Message, user: User, word_list: WordList) -> None:
    language = STUDY_LANGUAGES[user.study_language]
    async with SessionLocal() as session:
        words = await WordListRepository(session).words(word_list.id)

    lines = [f"📂 <b>{escape(word_list.name)}</b> · {t('bundle.word_count', count=len(words))}", ""]
    for number, word in enumerate(words, start=1):
        card = CardData.from_word(word)
        lines.append(f"{number}. <b>{escape(language.headword(card))}</b> — {escape(word.translation)}")
    if not words:
        lines.append(t("lists.empty"))

    chunks = bundle.split_lines(lines)
    for chunk in chunks[:-1]:
        await message.reply_text(chunk, parse_mode=ParseMode.HTML)

    buttons = [_button(t("button.back"), OPEN, word_list.id)]
    if words:
        buttons.insert(0, _button(t("button.remove_words"), REMOVE, word_list.id))
    await message.reply_text(chunks[-1], parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup([buttons]))


async def _all_lists_screen(user: User) -> tuple[str, InlineKeyboardMarkup]:
    async with SessionLocal() as session:
        lists = await WordListRepository(session).with_counts(user.id, user.study_language)

    language = t(f"language.{user.study_language}")
    if not lists:
        html = t("lists.none", language=language)
    else:
        html = t("lists.title", language=language)
    rows = [
        [_button(f"📂 {word_list.name} · {count}", OPEN, word_list.id)]
        for word_list, count in lists
    ]
    rows.append([_button(t("button.new_list"), NEW)])
    return html, InlineKeyboardMarkup(rows)


async def _list_screen(user: User, word_list: WordList) -> tuple[str, InlineKeyboardMarkup]:
    async with SessionLocal() as session:
        word_ids = await WordListRepository(session).word_ids(word_list.id)
        _, queue = await load_queue(ReviewRepository(session), user, user.study_language, utcnow(), word_ids)

    # Learning cards shown early aren't really waiting
    ready = 0 if queue.early else len(queue.cards)
    lines = [
        f"📂 <b>{escape(word_list.name)}</b>",
        t("bundle.word_count", count=len(word_ids)).capitalize() + " · " + t("lists.ready", count=ready),
    ]
    if not word_ids:
        lines += ["", t("lists.empty")]

    rows = []
    if word_ids:
        rows.append([_button(t("button.review_list", count=ready), REVIEW, word_list.id),
                     _button(t("button.practice_list"), PRACTICE, word_list.id)])
    rows.append([_button(t("button.add_words"), ADD, word_list.id), _button(t("button.more_like_this"), MORE, word_list.id)])
    rows.append([
        _button(t("button.list_words"), WORDS, word_list.id),
        _button(t("button.rename"), RENAME, word_list.id),
        _button(t("button.delete_list"), DELETE, word_list.id),
    ])
    rows.append([_button(t("button.all_lists"), ALL)])
    return "\n".join(lines), InlineKeyboardMarkup(rows)


def _button(text: str, action: str, list_id: int | None = None, arg: int | None = None) -> InlineKeyboardButton:
    data = LISTS_PREFIX + ":".join(str(part) for part in (action, list_id, arg) if part is not None)
    return InlineKeyboardButton(text, callback_data=data)


def _cancel_keyboard(list_id: int | None) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[_button(t("button.cancel"), CANCEL, list_id)]])


def _cancel_search_keyboard(list_id: int) -> InlineKeyboardMarkup:
    """Back to the checklist, with all words and the ticks so far."""
    return InlineKeyboardMarkup([[_button(t("button.cancel"), PICK_ALL, list_id)]])


def _fill_keyboard(list_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [_button(t("button.type_words"), TYPE, list_id), _button(t("button.pick_words"), PICK, list_id)],
        [_button(t("button.back"), OPEN, list_id)],
    ])


def _parse(data: str) -> tuple[str, int | None, int | None]:
    """"lists:open:7" -> ("open", 7, None); "lists:pt:7:42" -> ("pt", 7, 42)."""
    action, *numbers = data.removeprefix(LISTS_PREFIX).split(":")
    list_id = int(numbers[0]) if numbers else None
    arg = int(numbers[1]) if len(numbers) > 1 else None
    return action, list_id, arg


async def _remove_keyboard(context: ContextTypes.DEFAULT_TYPE, chat_id: int, message_id: int) -> None:
    try:
        await context.bot.edit_message_reply_markup(chat_id, message_id, reply_markup=None)
    except TelegramError:
        # Deleted, or already without buttons
        pass


async def _load_user(telegram_id: int) -> User | None:
    async with SessionLocal() as session:
        return await UserRepository(session).get_by_telegram_id(telegram_id)


# A pending list name or word list comes before everything else typed
TEXT_HANDLER_GROUP = -4

handlers = [
    CommandHandler("lists", lists_command),
    CallbackQueryHandler(on_callback, pattern=f"^{LISTS_PREFIX}"),
]

text_handlers = [
    MessageHandler(filters.TEXT & ~filters.COMMAND, on_text),
]
