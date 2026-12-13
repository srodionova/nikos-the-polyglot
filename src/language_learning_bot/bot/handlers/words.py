"""/vocabulary: browse, search, edit and delete saved words."""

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
from language_learning_bot.bot.updates import get_update_user
from language_learning_bot.db.session import SessionLocal
from language_learning_bot.db.types import utcnow
from language_learning_bot.i18n import t
from language_learning_bot.languages import NATIVE_LANGUAGES, STUDY_LANGUAGES
from language_learning_bot.languages.base import InvalidEdit, LanguageProfile
from language_learning_bot.models.review import Direction
from language_learning_bot.models.user import User
from language_learning_bot.models.word import Word
from language_learning_bot.repositories.words import WordRepository
from language_learning_bot.services.cards.models import CardData
from language_learning_bot.services.dictionary.normalize import normalize
from language_learning_bot.services.review.modes import short_translation
from language_learning_bot.services.review.scheduler import format_interval
from language_learning_bot.services.stats import Stage, word_stage

PAGE_SIZE = 10

QUERY_KEY = "list_query"         # in user_data: current /vocabulary search, or None
FOLDER_KEY = "list_folder"       # a Stage, "all", or absent on the folder menu
PAGE_KEY = "list_page"           # in user_data: page to return to
EDITING_KEY = "editing_saved"    # in user_data: (word_id, field key, prompt message id)
SEARCHING_KEY = "list_searching"  # in user_data: id of the "send a word" prompt message


async def list_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = await _load_user(update.effective_user.id)
    if user is None or not user.is_onboarded:
        await update.message.reply_text(t("common.setup_first"))
        return

    context.user_data.pop(SEARCHING_KEY, None)
    context.user_data.pop(FOLDER_KEY, None)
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
            t("words.search_prompt", language=t(f"language.{language.code}")),
            reply_markup=kb.cancel_search_keyboard(),
        )
        return

    if action in (kb.SHOW_ALL, kb.FOLDERS, kb.STAGE):
        context.user_data.pop(FOLDER_KEY, None)
        if action == kb.STAGE:
            context.user_data[FOLDER_KEY] = Stage(arg)
        elif action == kb.SHOW_ALL:
            context.user_data[FOLDER_KEY] = "all"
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
            html, keyboard = await _list_screen(context, user, page=0, notice=t("words.gone"))
            await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)
            return

        card = CardData.from_word(word)

        match action:
            case kb.OPEN | kb.BACK_TO_WORD:
                html, keyboard = _word_screen(user, word)

            case kb.EDIT:
                html = language.render(card) + "\n\n" + t("edit.what")
                keyboard = kb.edit_menu_keyboard(word.id, language.editable_fields(card))

            case kb.FIELD:
                field = next((f for f in language.editable_fields(card) if f.key == arg), None)
                if field is None:
                    return
                context.user_data[EDITING_KEY] = (word.id, field.key, query.message.message_id)

                prompt = t("edit.send_new", field=t(f"field.{field.key}").lower())
                current = language.field_value(card, field.key)
                if current:
                    prompt += "\n" + t("edit.now", value=escape(current))
                if field.key != "translation":
                    prompt += "\n" + t("edit.remove_hint")
                html = language.render(card) + "\n\n" + prompt
                keyboard = kb.back_to_word_keyboard(word.id)

            case kb.DELETE:
                html = t("words.confirm_delete", word=escape(language.headword(card)))
                keyboard = kb.confirm_delete_keyboard(word.id)

            case kb.CONFIRM_DELETE:
                headword = language.headword(card)
                await repo.delete(word)
                html, keyboard = await _list_screen(
                    context, user, page=context.user_data.get(PAGE_KEY, 0),
                    notice=t("words.deleted", word=escape(headword)),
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
            await update.message.reply_text(t("words.gone"))
            raise ApplicationHandlerStop

        try:
            edited = language.apply_edit(CardData.from_word(word), field_key, update.message.text.strip())
        except InvalidEdit as error:
            # Keep waiting for a valid value
            await update.message.reply_text(t("words.try_again", error=error))
            raise ApplicationHandlerStop

        try:
            await repo.update(word, lemma=edited.lemma, translation=edited.translation, forms=edited.forms)
        except IntegrityError:
            await session.rollback()
            await update.message.reply_text(
                t("words.duplicate", word=escape(edited.lemma)),
                parse_mode=ParseMode.HTML,
            )
            raise ApplicationHandlerStop

        html, keyboard = _word_screen(user, word, notice=t("words.saved"))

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
    folder = context.user_data.get(FOLDER_KEY)

    lines = [notice, ""] if notice else []
    async with SessionLocal() as session:
        repo = WordRepository(session)
        if search:
            words = await repo.vocabulary_rows(user.id, language.code)
            needle = normalize(search)
            matches = [word for word in words if _matches(word, needle, language)]
            count = len(matches)
            page, pages = _page_bounds(count, page)
            shown = [(word, word_stage(word.review_cards)) for word in matches[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]]
        elif folder is None:
            counts = await repo.vocabulary_stage_counts(user.id, language.code)
            lines.append(t("words.title", count=sum(counts.values())))
            if not counts:
                lines.extend(["", t("common.empty_list")])
            return "\n".join(lines), kb.folders_keyboard(counts)
        elif isinstance(folder, Stage):
            count, page, words = await repo.vocabulary_stage_page(user.id, language.code, folder, page, PAGE_SIZE)
            _, pages = _page_bounds(count, page)
            shown = [(word, folder) for word in words]
        else:
            count = await repo.count(user.id, language.code)
            page, pages = _page_bounds(count, page)
            words = await repo.vocabulary_rows(user.id, language.code, offset=page * PAGE_SIZE, limit=PAGE_SIZE)
            shown = [(word, word_stage(word.review_cards)) for word in words]

    if not count:
        if search:
            lines.append(t("words.nothing_found", search=escape(search)))
            return "\n".join(lines), kb.no_results_keyboard()
        if isinstance(folder, Stage):
            lines.append(t("words.empty_folder", stage=t(f"words.stage.{folder}")))
        else:
            lines.append(t("common.empty_list"))
        context.user_data[PAGE_KEY] = 0
        return "\n".join(lines), kb.list_keyboard([], 0, 1)

    context.user_data[PAGE_KEY] = page

    if search:
        lines.append(t("words.found", search=escape(search), count=count))
    elif isinstance(folder, Stage):
        lines.append(f"{folder.icon} <b>{t(f'words.stage.{folder}')}</b> ({count})")
    else:
        lines.append(t("words.title", count=count))
    if pages > 1:
        lines[-1] += " · " + t("words.page", page=page + 1, pages=pages)
    lines.append("")

    for number, (word, stage) in enumerate(shown, start=1):
        card = CardData.from_word_summary(word)
        lines.append(
            f"{number}. {stage.icon} <b>{escape(language.headword(card))}</b>"
            f" — {escape(short_translation(card.translation))}"
        )

    lines += ["", f"<i>{t('words.tap_number')}</i>"]
    return "\n".join(lines), kb.list_keyboard([word.id for word, _ in shown], page, pages, searching=bool(search))


def _word_screen(user: User, word: Word, notice: str | None = None) -> tuple[str, InlineKeyboardMarkup]:
    language = STUDY_LANGUAGES[user.study_language]
    native = NATIVE_LANGUAGES[user.native_language]
    now = utcnow()

    lines = [notice, ""] if notice else []
    lines.append(language.render(CardData.from_word(word)))
    lines.append("")

    has_forms = bool(language.form_questions(CardData.from_word(word)))
    order = list(Direction)
    for card in sorted(word.review_cards, key=lambda c: order.index(c.direction)):
        if card.direction == Direction.RECOGNITION:
            label = f"{language.flag} → {native.flag}"
        elif card.direction == Direction.RECALL:
            label = f"{native.flag} → {language.flag}"
        elif has_forms:
            label = t("practice.forms")
        else:
            continue

        if card.last_review is None:
            status = t("words.not_started")
        elif card.due <= now:
            status = t("words.due_now")
        else:
            status = t("words.next_review", interval=format_interval(card.due - now))
        lines.append(f"<i>{label}: {status}</i>")

    return "\n".join(lines), kb.word_keyboard(word.id)


def _page_bounds(count: int, page: int) -> tuple[int, int]:
    pages = max(1, (count + PAGE_SIZE - 1) // PAGE_SIZE)
    return min(max(page, 0), pages - 1), pages


def _matches(word: Word, needle: str, language: LanguageProfile) -> bool:
    card = CardData.from_word_summary(word)
    haystacks = [word.lemma, language.headword(card), word.translation, *_form_strings(word.forms)]
    return any(needle in normalize(text) for text in haystacks)


def _form_strings(forms: dict | str) -> list[str]:
    """Every form on a card, however nested (adjectives keep a table per gender)."""
    if isinstance(forms, dict):
        return [text for value in forms.values() for text in _form_strings(value)]
    return [forms] if isinstance(forms, str) else []


async def _load_user(telegram_id: int) -> User | None:
    async with SessionLocal() as session:
        return await get_update_user(session, telegram_id)


# Pending saved-word edits are checked before quiz answers and the add-word flow
TEXT_HANDLER_GROUP = -2

handlers = [
    CommandHandler("vocabulary", list_command),
    CallbackQueryHandler(on_callback, pattern=f"^{kb.WORDS_PREFIX}"),
]

text_handlers = [
    MessageHandler(filters.TEXT & ~filters.COMMAND, on_text),
]
