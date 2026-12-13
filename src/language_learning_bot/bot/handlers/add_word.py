"""Add-word flow: text message -> card preview -> Save / Other meaning / Edit / Discard.

A message with several words (one per line, or separated by commas) gets a preview for each.

Edit opens a menu of the card's editable fields (translation, verb forms); the user picks
one and sends the new value. With the agent generator, the menu also offers a free-text
change request that regenerates the card.

When the dictionary has nothing for a word, the user can ask the agent (fallback
generator) to describe it instead, or skip; the word stays in /missing until described.
A phrase the dictionary lacks goes to the agent straight away.
"""

import logging
import re
import uuid
from dataclasses import dataclass, field
from html import escape

from sqlalchemy.exc import IntegrityError
from telegram import Message, Update
from telegram.constants import ChatAction, ParseMode
from telegram.error import TelegramError
from telegram.ext import (
    CallbackQueryHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from language_learning_bot.bot.keyboards import add_word as kb
from language_learning_bot.bot.decks import DeckSnapshot, deck_snapshot, same_deck_revision
from language_learning_bot.bot.updates import get_update_user
from language_learning_bot.db.session import SessionLocal
from language_learning_bot.i18n import t
from language_learning_bot.languages import NATIVE_LANGUAGES, STUDY_LANGUAGES
from language_learning_bot.languages.base import InvalidEdit, InvalidInput
from language_learning_bot.models.user import User
from language_learning_bot.repositories.missing_words import MissingWordRepository
from language_learning_bot.repositories.words import WordRepository
from language_learning_bot.services.cards.generator import CardGenerationError, CardGenerator
from language_learning_bot.services.cards.models import CardData
from language_learning_bot.services.cards.openai_api import ai_allowed
from language_learning_bot.services.dictionary.generator import word_count

logger = logging.getLogger(__name__)

GENERATOR_KEY = "card_generator"     # in application.bot_data
FALLBACK_KEY = "fallback_generator"  # in application.bot_data; None when there's no fallback
DRAFTS_KEY = "drafts"             # in user_data: {draft_id: Draft}
# in user_data: (draft_id, prompt message_id, field key or None for a free-text change request)
EDITING_KEY = "editing_draft"

MAX_INPUT_LENGTH = 60
# Words sent in one message (one per line, or comma-separated) each get a card
MAX_WORDS_PER_MESSAGE = 10
MAX_DRAFTS = 30


@dataclass
class FailedGeneration:
    generator_key: str
    previous: CardData | None
    feedback: str | None


@dataclass
class Draft:
    """Unsaved candidate cards for one input. Lives in memory only; lost on bot restart."""

    text: str
    candidates: list[CardData]
    deck: DeckSnapshot
    position: int = 0
    # Shown above the preview, e.g. "closest match" for a typo; not part of the card
    notice: str | None = None
    # Positions already in the user's list: they can be viewed but not saved again
    saved: set[int] = field(default_factory=set)
    # Which generator made the cards (bot_data key): decides Regenerate / "Ask AI to change"
    generator_key: str = GENERATOR_KEY
    failure: FailedGeneration | None = None
    without_ai: bool = False
    missing_recorded: bool = False

    @property
    def card(self) -> CardData:
        return self.candidates[self.position]

    @card.setter
    def card(self, card: CardData) -> None:
        self.candidates[self.position] = card


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = update.message.text.strip()

    async with SessionLocal() as session:
        user = await get_update_user(session, update.effective_user.id)

    if user is None or not user.is_onboarded:
        await update.message.reply_text(t("common.setup_first"))
        return

    editing = context.user_data.pop(EDITING_KEY, None)
    if editing is not None:
        await _apply_edit(update, context, user, editing, text)
        return

    deck = deck_snapshot(user, context.user_data)
    words = split_words(text)
    if not words:
        await update.message.reply_text(t("add.too_long"))
        return

    words, rest = words[:MAX_WORDS_PER_MESSAGE], words[MAX_WORDS_PER_MESSAGE:]
    # All placeholders first, so the cards come in the order the words were typed
    statuses = [
        await update.message.reply_text(
            t("add.too_long") if len(word) > MAX_INPUT_LENGTH else t("add.looking_up", text=word),
        )
        for word in words
    ]
    if rest:
        await update.message.reply_text(
            t("add.too_many", max=MAX_WORDS_PER_MESSAGE, rest=", ".join(rest)),
        )

    for word, status in zip(words, statuses):
        if len(word) <= MAX_INPUT_LENGTH:
            await _generate_preview(status, context, user, word, deck)


def split_words(text: str) -> list[str]:
    """The words of a message, one per line or separated by commas or semicolons: each gets
    its own card. Spaces don't separate: "give up" and "το σπίτι" are one entry."""

    words = []
    for word in re.split(r"[\n,;]+", text):
        word = word.strip()
        if word and word not in words:
            words.append(word)
    return words


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()

    action, draft_id, arg = kb.parse_callback(query.data)
    draft: Draft | None = _drafts(context).get(draft_id)

    if draft is None:
        await query.message.reply_text(t("add.expired"))
        return

    async with SessionLocal() as session:
        user = await get_update_user(session, query.from_user.id)

    if user is None or draft.deck != deck_snapshot(user, context.user_data):
        _drafts(context).pop(draft_id, None)
        await query.message.reply_text(t("add.expired"))
        return
    language = STUDY_LANGUAGES[user.study_language]

    if draft.failure is not None:
        if action not in (kb.RETRY_GENERATION, kb.CONTINUE_WITHOUT_AI):
            return
        # Claim the recovery action before awaiting Telegram or the generator.
        if _drafts(context).get(draft_id) is not draft:
            return
        failure, draft.failure = draft.failure, None
        if action == kb.RETRY_GENERATION:
            await query.edit_message_text(t("add.retrying", text=draft.text))
            await _generate_preview(
                query.message, context, user, draft.text, draft.deck, draft_id=draft_id,
                previous=failure.previous, feedback=failure.feedback, generator_key=failure.generator_key,
            )
        elif draft.candidates:
            draft.without_ai = True
            await _show_preview(query.message, context, user, draft_id, draft)
        else:
            _drafts(context).pop(draft_id, None)
            if not draft.missing_recorded:
                async with SessionLocal() as session:
                    await MissingWordRepository(session).record(user.id, language.code, draft.text)
            await query.edit_message_text(t("add.skipped", text=escape(draft.text)), parse_mode=ParseMode.HTML)
        return

    match action:
        case kb.SAVE:
            await _save(query.message, context, user, draft_id, draft)

        case kb.NEXT_MEANING:
            draft.position = (draft.position + 1) % len(draft.candidates)
            await _show_preview(query.message, context, user, draft_id, draft)

        case kb.REGENERATE:
            await query.edit_message_text(t("add.regenerating", text=escape(draft.text)), parse_mode=ParseMode.HTML)
            await _generate_preview(
                query.message, context, user, draft.text, draft.deck, draft_id=draft_id, generator_key=draft.generator_key,
            )

        case kb.ASK_AGENT:
            if not _can_ask_agent(context, user):
                await query.message.reply_text(t("ai.not_allowed"))
                return
            await query.edit_message_text(
                t("add.asking_ai", text=escape(draft.text)), parse_mode=ParseMode.HTML,
            )
            await _generate_preview(
                query.message, context, user, draft.text, draft.deck, draft_id=draft_id, generator_key=FALLBACK_KEY,
            )

        case kb.SKIP_AGENT:
            _drafts(context).pop(draft_id, None)
            await query.edit_message_text(
                t("add.skipped", text=escape(draft.text)),
                parse_mode=ParseMode.HTML,
            )

        case kb.EDIT:
            context.user_data.pop(EDITING_KEY, None)
            await query.edit_message_text(
                language.render(draft.card) + "\n\n" + t("edit.what"),
                parse_mode=ParseMode.HTML,
                reply_markup=kb.edit_menu_keyboard(
                    draft_id,
                    language.editable_fields(draft.card),
                    can_describe_change=not draft.without_ai and _generator(context, draft.generator_key).supports_feedback,
                ),
            )

        case kb.EDIT_FIELD:
            field = next((f for f in language.editable_fields(draft.card) if f.key == arg), None)
            if field is None:
                return
            context.user_data[EDITING_KEY] = (draft_id, query.message.message_id, field.key)

            prompt = t("edit.send_new", field=t(f"field.{field.key}").lower())
            current = language.field_value(draft.card, field.key)
            if current:
                prompt += "\n" + t("edit.now", value=escape(current))
            if field.key != "translation":
                prompt += "\n" + t("edit.remove_hint")

            await query.edit_message_text(
                language.render(draft.card) + "\n\n" + prompt,
                parse_mode=ParseMode.HTML,
                reply_markup=kb.cancel_edit_keyboard(draft_id),
            )

        case kb.EDIT_FEEDBACK:
            context.user_data[EDITING_KEY] = (draft_id, query.message.message_id, None)
            await query.edit_message_text(
                language.render(draft.card)
                + "\n\n" + t("add.what_to_change"),
                parse_mode=ParseMode.HTML,
                reply_markup=kb.cancel_edit_keyboard(draft_id),
            )

        case kb.CANCEL_EDIT:
            context.user_data.pop(EDITING_KEY, None)
            await _show_preview(query.message, context, user, draft_id, draft)

        case kb.DISCARD:
            _drafts(context).pop(draft_id, None)
            await query.edit_message_text(
                language.render(draft.card) + f"\n\n<i>{t('add.discarded')}</i>",
                parse_mode=ParseMode.HTML,
            )


async def _apply_edit(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    user: User,
    editing: tuple[str, int, str | None],
    text: str,
) -> None:
    """Handle the message sent after picking a field (or "Ask AI to change…")."""

    draft_id, prompt_message_id, field_key = editing
    message = update.message

    draft: Draft | None = _drafts(context).get(draft_id)
    if draft is None or draft.deck != deck_snapshot(user, context.user_data):
        _drafts(context).pop(draft_id, None)
        await message.reply_text(t("add.expired"))
        return

    if field_key is not None:
        language = STUDY_LANGUAGES[user.study_language]
        try:
            edited = language.apply_edit(draft.card, field_key, text)
        except InvalidEdit as error:
            # Keep waiting for a valid value for the same field
            context.user_data[EDITING_KEY] = editing
            await message.reply_text(t("add.try_again", error=error))
            return

        # The lemma may have changed (edited present), so check for duplicates again
        draft.card = edited
        draft.saved.discard(draft.position)

    # The edit prompt no longer needs its button; the updated card comes as a new message
    await _remove_keyboard(context, update.effective_chat.id, prompt_message_id)
    status = await message.reply_text(t("add.updating"))

    if field_key is not None:
        await _show_preview(status, context, user, draft_id, draft)
    else:
        await _generate_preview(
            status, context, user, draft.text, draft.deck,
            draft_id=draft_id, previous=draft.card, feedback=text, generator_key=draft.generator_key,
        )


async def _generate_preview(
    status: Message,
    context: ContextTypes.DEFAULT_TYPE,
    user: User,
    text: str,
    deck: DeckSnapshot,
    draft_id: str | None = None,
    previous: CardData | None = None,
    feedback: str | None = None,
    generator_key: str = GENERATOR_KEY,
) -> None:
    """Find or generate cards for `text` and replace `status` with a preview (or an error)."""

    if not same_deck_revision(deck, context.user_data):
        await status.edit_text(t("add.expired"))
        return
    study, native_code, _ = deck
    language = STUDY_LANGUAGES[study]
    native = NATIVE_LANGUAGES[native_code]

    await status.chat.send_action(ChatAction.TYPING)

    generator = _generator(context, generator_key)
    try:
        lookup = await generator.generate(text, language, native, previous=previous, feedback=feedback)
    except InvalidInput as error:
        if not same_deck_revision(deck, context.user_data):
            await status.edit_text(t("add.expired"))
            return
        if generator_key == GENERATOR_KEY and word_count(text) > 1 and _can_ask_agent(context, user):
            # The dictionary has few set phrases (Greek ones especially): no point offering the button
            await status.edit_text(t("add.asking_ai", text=escape(text)), parse_mode=ParseMode.HTML)
            await _generate_preview(status, context, user, text, deck, draft_id=draft_id, generator_key=FALLBACK_KEY)
            return

        reply = f"🤔 {escape(error.message)}"
        if error.suggestions:
            reply += "\n\n" + t("add.did_you_mean", words=", ".join(f"<b>{escape(s)}</b>" for s in error.suggestions))
        keyboard = None
        if not generator.can_describe_unknown_words:
            async with SessionLocal() as session:
                await MissingWordRepository(session).record(user.id, language.code, text)
            reply += "\n\n" + t("add.saved_to_missing")

            if same_deck_revision(deck, context.user_data) and _can_ask_agent(context, user):
                # Offer the fallback; the pending draft remembers the text for the button
                draft_id = draft_id or uuid.uuid4().hex[:8]
                _store_draft(context, draft_id, Draft(
                    text=text, candidates=[], deck=deck, generator_key=FALLBACK_KEY, missing_recorded=True,
                ))
                reply += "\n" + t("add.ask_ai_now")
                keyboard = kb.not_found_keyboard(draft_id)

        await status.edit_text(reply, parse_mode=ParseMode.HTML, reply_markup=keyboard)
        return
    except CardGenerationError as error:
        if not same_deck_revision(deck, context.user_data):
            await status.edit_text(t("add.expired"))
            return
        if not error.message_key:
            logger.warning("Card generation failed (%s)", type(error).__name__)
        draft = _drafts(context).pop(draft_id, None) if draft_id is not None else None
        if draft is None:
            draft = Draft(text=text, candidates=[], deck=deck, generator_key=generator_key)
        draft.failure = FailedGeneration(generator_key, previous, feedback)
        # Give each failure fresh buttons so taps from an earlier attempt expire.
        failure_id = uuid.uuid4().hex[:8]
        _store_draft(context, failure_id, draft)
        await status.edit_text(t(error.message_key or "add.failed"), reply_markup=kb.generation_failed_keyboard(failure_id))
        return

    # Described now (dictionary rebuilt, or the agent did it): no longer missing
    async with SessionLocal() as session:
        await MissingWordRepository(session).resolve(user.id, language.code, text)

    if not same_deck_revision(deck, context.user_data):
        await status.edit_text(t("add.expired"))
        return
    draft_id = draft_id or uuid.uuid4().hex[:8]
    draft = Draft(text=text, candidates=lookup.cards, deck=deck, notice=lookup.notice, generator_key=generator_key)
    _store_draft(context, draft_id, draft)

    await _show_preview(status, context, user, draft_id, draft)


async def _show_preview(
    message: Message,
    context: ContextTypes.DEFAULT_TYPE,
    user: User,
    draft_id: str,
    draft: Draft,
) -> None:

    language = STUDY_LANGUAGES[user.study_language]
    card = draft.card

    if draft.position not in draft.saved:
        async with SessionLocal() as session:
            existing = await WordRepository(session).find(
                user.id, language.code, card.lemma, card.part_of_speech,
            )
        if existing is not None:
            draft.saved.add(draft.position)
            # Show what's actually saved, which may differ from the fresh lookup
            draft.card = CardData.from_word(existing)
            card = draft.card

    already_saved = draft.position in draft.saved
    html = language.render(card)
    if already_saved:
        html = f"<b>{t('add.already_saved')}</b>\n\n" + html
    if draft.notice:
        html = f"<i>{escape(draft.notice)}</i>\n\n" + html

    keyboard = kb.preview_keyboard(
        draft_id,
        position=draft.position,
        total=len(draft.candidates),
        can_save=not already_saved,
        can_regenerate=not draft.without_ai and _generator(context, draft.generator_key).supports_regenerate,
        # Any dictionary card may be the wrong word (a typo guess, or an accentless spelling
        # that matches another word); the AI can look up exactly what was typed
        can_ask_agent=(
            not draft.without_ai and draft.generator_key == GENERATOR_KEY
            and _can_ask_agent(context, user)
        ),
    )
    if keyboard is None:
        # Nothing left to do with this draft
        _drafts(context).pop(draft_id, None)

    await message.edit_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def _save(
    message: Message,
    context: ContextTypes.DEFAULT_TYPE,
    user: User,
    draft_id: str,
    draft: Draft,
) -> None:

    study, native, _ = draft.deck
    language = STUDY_LANGUAGES[study]
    card = draft.card

    async with SessionLocal() as session:
        repo = WordRepository(session)
        try:
            await repo.create(
                user_id=user.id,
                language=language.code,
                native_language=native,
                lemma=card.lemma,
                part_of_speech=card.part_of_speech,
                translation=card.translation,
                forms=card.forms,
                examples=[example.model_dump() for example in card.examples],
                notes=card.notes,
            )
        except IntegrityError:
            # Saved in the meantime, e.g. from another preview of the same word
            await session.rollback()
            status = t("add.already_saved")
        else:
            total = await repo.count(user.id, language.code)
            status = t("add.saved_one") if total == 1 else t("add.saved_many", total=total)

    _drafts(context).pop(draft_id, None)
    editing = context.user_data.get(EDITING_KEY)
    if editing is not None and editing[0] == draft_id:
        context.user_data.pop(EDITING_KEY)

    await message.edit_text(
        language.render(card) + f"\n\n<i>{status}</i>",
        parse_mode=ParseMode.HTML,
    )


async def _remove_keyboard(context: ContextTypes.DEFAULT_TYPE, chat_id: int, message_id: int) -> None:
    try:
        await context.bot.edit_message_reply_markup(chat_id, message_id, reply_markup=None)
    except TelegramError:
        # Message deleted or already without keyboard: nothing to clean up
        pass


def _generator(context: ContextTypes.DEFAULT_TYPE, key: str = GENERATOR_KEY) -> CardGenerator:
    return context.bot_data[key]


def _can_ask_agent(context: ContextTypes.DEFAULT_TYPE, user: User) -> bool:
    return context.bot_data.get(FALLBACK_KEY) is not None and ai_allowed(user.telegram_id)


def _drafts(context: ContextTypes.DEFAULT_TYPE) -> dict[str, Draft]:
    return context.user_data.setdefault(DRAFTS_KEY, {})


def _store_draft(context: ContextTypes.DEFAULT_TYPE, draft_id: str, draft: Draft) -> None:
    drafts = _drafts(context)
    drafts.pop(draft_id, None)
    drafts[draft_id] = draft

    # Forget the oldest previews so memory doesn't grow forever
    while len(drafts) > MAX_DRAFTS:
        drafts.pop(next(iter(drafts)))


# block=False: agent generation takes seconds and must not stall other users' updates
handlers = [
    MessageHandler(filters.TEXT & ~filters.COMMAND, on_text, block=False),
    CallbackQueryHandler(on_callback, pattern=f"^{kb.ADD_PREFIX}", block=False),
]
