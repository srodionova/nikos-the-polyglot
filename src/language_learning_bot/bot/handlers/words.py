"""/list: browse, search, edit and delete saved words."""

from html import escape

from sqlalchemy.exc import IntegrityError
from telegram import InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import (
    ApplicationHandlerStop,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from language_learning_bot.bot.handlers.review import SESSION_KEY as REVIEW_SESSION_KEY
from language_learning_bot.bot.keyboards import words as kb
from language_learning_bot.db.session import SessionLocal
from language_learning_bot.db.types import utcnow
from language_learning_bot.languages import NATIVE_LANGUAGES, STUDY_LANGUAGES
from language_learning_bot.languages.base import InvalidEdit, LanguageProfile
from language_learning_bot.models.review import Direction
from language_learning_bot.models.user import User
from language_learning_bot.models.word import Word
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.repositories.words import WordRepository
from language_learning_bot.services.cards.models import CardData
from language_learning_bot.services.dictionary.normalize import normalize
from language_learning_bot.services.review.modes import short_translation
from language_learning_bot.services.review.scheduler import format_interval
from language_learning_bot.services.stats import word_stage

PAGE_SIZE = 10

QUERY_KEY = "list_query"         # in user_data: current /list search, or None
PAGE_KEY = "list_page"           # in user_data: page to return to
EDITING_KEY = "editing_saved"    # in user_data: (word_id, field key, prompt message id)
SEARCHING_KEY = "list_searching"  # in user_data: id of the "send a word" prompt message


async def list_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = await _load_user(update.effective_user.id)
    if user is None or not user.is_onboarded:
        await update.message.reply_text("Let's set up your languages first: /start")
        return

    context.user_data.pop(SEARCHING_KEY, None)
    context.user_data[QUERY_KEY] = " ".join(context.args).strip() or None
    context.user_data[PAGE_KEY] = 0

    html, keyboard = await _list_screen(context, user, page=0)
    await update.message.reply_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()

    action, word_id, arg = kb.parse_callback(query.data)
    user = await _load_user(query.from_user.id)
    language = STUDY_LANGUAGES[user.study_language]

    if action != kb.FIELD:
        # Any other button abandons a pending edit
        context.user_data.pop(EDITING_KEY, None)
    context.user_data.pop(SEARCHING_KEY, None)

    if action == kb.SEARCH:
        context.user_data[SEARCHING_KEY] = query.message.message_id
        await query.edit_message_text(
            f"🔎 Send a word to find, in {language.name} or as its translation. Any form works.",
            reply_markup=kb.cancel_search_keyboard(),
        )
        return

    if action == kb.SHOW_ALL:
        context.user_data[QUERY_KEY] = None
        context.user_data[PAGE_KEY] = 0
        html, keyboard = await _list_screen(context, user, page=0)
        await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)
        return

    if action == kb.PAGE:
        context.user_data[PAGE_KEY] = int(arg)
        html, keyboard = await _list_screen(context, user, page=int(arg))
        await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)
        return

    if action == kb.BACK_TO_LIST:
        html, keyboard = await _list_screen(context, user, page=context.user_data.get(PAGE_KEY, 0))
        await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)
        return

    async with SessionLocal() as session:
        repo = WordRepository(session)
        word = await repo.get(word_id, user.id)

        if word is None:
            html, keyboard = await _list_screen(context, user, page=0, notice="That word no longer exists.")
            await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)
            return

        card = CardData.from_word(word)

        match action:
            case kb.OPEN | kb.BACK_TO_WORD:
                html, keyboard = _word_screen(user, word)

            case kb.EDIT:
                html = language.render(card) + "\n\n✏️ <b>What do you want to edit?</b>"
                keyboard = kb.edit_menu_keyboard(word.id, language.editable_fields(card))

            case kb.FIELD:
                field = next((f for f in language.editable_fields(card) if f.key == arg), None)
                if field is None:
                    return
                context.user_data[EDITING_KEY] = (word.id, field.key, query.message.message_id)

                prompt = f"✏️ Send the new <b>{field.label.lower()}</b>."
                current = language.field_value(card, field.key)
                if current:
                    prompt += f"\nNow: <code>{escape(current)}</code>"
                if field.key != "translation":
                    prompt += "\nSend <code>-</code> to remove it."
                html = language.render(card) + "\n\n" + prompt
                keyboard = kb.back_to_word_keyboard(word.id)

            case kb.DELETE:
                html = (
                    f"🗑 Delete <b>{escape(language.headword(card))}</b>?\n"
                    "Its review progress will be lost."
                )
                keyboard = kb.confirm_delete_keyboard(word.id)

            case kb.CONFIRM_DELETE:
                headword = language.headword(card)
                await repo.delete(word)
                html, keyboard = await _list_screen(
                    context, user, page=context.user_data.get(PAGE_KEY, 0),
                    notice=f"🗑 Deleted <b>{escape(headword)}</b>.",
                )

            case _:
                return

    await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """A word to find in the list, or a new value for a saved word's field. Otherwise passes through."""

    if SEARCHING_KEY in context.user_data:
        await _search(update, context)

    editing = context.user_data.get(EDITING_KEY)
    if editing is None:
        return

    word_id, field_key, prompt_message_id = editing
    user = await _load_user(update.effective_user.id)
    language = STUDY_LANGUAGES[user.study_language]

    async with SessionLocal() as session:
        repo = WordRepository(session)
        word = await repo.get(word_id, user.id)
        if word is None:
            context.user_data.pop(EDITING_KEY, None)
            await update.message.reply_text("That word no longer exists.")
            raise ApplicationHandlerStop

        try:
            edited = language.apply_edit(CardData.from_word(word), field_key, update.message.text.strip())
        except InvalidEdit as error:
            # Keep waiting for a valid value
            await update.message.reply_text(f"⚠️ {error} Try again, or tap ↩️ Back.")
            raise ApplicationHandlerStop

        try:
            await repo.update(word, lemma=edited.lemma, translation=edited.translation, forms=edited.forms)
        except IntegrityError:
            await session.rollback()
            await update.message.reply_text(
                f"⚠️ <b>{escape(edited.lemma)}</b> is already in your list. Try another value, or tap ↩️ Back.",
                parse_mode=ParseMode.HTML,
            )
            raise ApplicationHandlerStop

        html, keyboard = _word_screen(user, word, notice="✅ Saved")

    context.user_data.pop(EDITING_KEY, None)
    try:
        await context.bot.edit_message_reply_markup(update.effective_chat.id, prompt_message_id, reply_markup=None)
    except TelegramError:
        pass

    await update.message.reply_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)
    # Handled: not a new word to add, not a quiz answer
    raise ApplicationHandlerStop


async def _search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    prompt_message_id = context.user_data.pop(SEARCHING_KEY)
    if context.user_data.get(REVIEW_SESSION_KEY) is not None:
        # /review or /practice started since the prompt: this text is an answer, not a search
        return

    context.user_data[QUERY_KEY] = update.message.text.strip()
    context.user_data[PAGE_KEY] = 0

    try:
        await context.bot.edit_message_reply_markup(update.effective_chat.id, prompt_message_id, reply_markup=None)
    except TelegramError:
        pass

    user = await _load_user(update.effective_user.id)
    html, keyboard = await _list_screen(context, user, page=0)
    await update.message.reply_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)
    # Handled: not a new word to add
    raise ApplicationHandlerStop


async def _list_screen(
    context: ContextTypes.DEFAULT_TYPE,
    user: User,
    page: int,
    notice: str | None = None,
) -> tuple[str, InlineKeyboardMarkup | None]:

    language = STUDY_LANGUAGES[user.study_language]
    search = context.user_data.get(QUERY_KEY)

    async with SessionLocal() as session:
        words = await WordRepository(session).list_all(user.id, language.code)

    if search:
        words = [word for word in words if _matches(word, search, language)]

    lines = [notice, ""] if notice else []

    if not words:
        if search:
            lines.append(f"🔎 Nothing found for «{escape(search)}».")
            return "\n".join(lines), kb.no_results_keyboard()
        lines.append("📭 Your list is empty. Send me a word to add it.")
        return "\n".join(lines), None

    pages = (len(words) + PAGE_SIZE - 1) // PAGE_SIZE
    page = min(max(page, 0), pages - 1)
    context.user_data[PAGE_KEY] = page
    shown = words[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]

    if search:
        lines.append(f"🔎 <b>«{escape(search)}»</b>: {len(words)} found")
    else:
        lines.append(f"📖 <b>Your words</b> ({len(words)})")
    if pages > 1:
        lines[-1] += f" · page {page + 1}/{pages}"
    lines.append("")

    for number, word in enumerate(shown, start=1):
        card = CardData.from_word(word)
        icon = word_stage(word.review_cards).icon
        lines.append(
            f"{number}. {icon} <b>{escape(language.headword(card))}</b>"
            f" — {escape(short_translation(card.translation))}"
        )

    lines += ["", "<i>Tap a number to open a word.</i>"]
    return "\n".join(lines), kb.list_keyboard([word.id for word in shown], page, pages, searching=bool(search))


def _word_screen(user: User, word: Word, notice: str | None = None) -> tuple[str, InlineKeyboardMarkup]:
    language = STUDY_LANGUAGES[user.study_language]
    native = NATIVE_LANGUAGES[user.native_language]
    now = utcnow()

    lines = [notice, ""] if notice else []
    lines.append(language.render(CardData.from_word(word)))
    lines.append("")

    for card in sorted(word.review_cards, key=lambda c: c.direction != Direction.RECOGNITION):
        if card.direction == Direction.RECOGNITION:
            label = f"{language.flag} → {native.flag}"
        else:
            label = f"{native.flag} → {language.flag}"

        if card.last_review is None:
            status = "not started"
        elif card.due <= now:
            status = "due now"
        else:
            status = f"next review in {format_interval(card.due - now)}"
        lines.append(f"<i>{label}: {status}</i>")

    return "\n".join(lines), kb.word_keyboard(word.id)


def _matches(word: Word, search: str, language: LanguageProfile) -> bool:
    needle = normalize(search)
    card = CardData.from_word(word)
    haystacks = [word.lemma, language.headword(card), word.translation, *_form_strings(word.forms)]
    return any(needle in normalize(text) for text in haystacks)


def _form_strings(forms: dict | str) -> list[str]:
    """Every form on a card, however nested (adjectives keep a table per gender)."""
    if isinstance(forms, dict):
        return [text for value in forms.values() for text in _form_strings(value)]
    return [forms] if isinstance(forms, str) else []


async def _load_user(telegram_id: int) -> User | None:
    async with SessionLocal() as session:
        return await UserRepository(session).get_by_telegram_id(telegram_id)


# Pending saved-word edits are checked before quiz answers and the add-word flow
TEXT_HANDLER_GROUP = -2

handlers = [
    CommandHandler("list", list_command),
    CallbackQueryHandler(on_callback, pattern=f"^{kb.WORDS_PREFIX}"),
]

text_handlers = [
    MessageHandler(filters.TEXT & ~filters.COMMAND, on_text),
]
