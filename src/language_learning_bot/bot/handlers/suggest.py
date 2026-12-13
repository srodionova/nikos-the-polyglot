"""/suggest: words for the learner's level, added after the same preview as /bundle.

Words come from the frequency lists (KELLY). Those have hardly any set phrases, so
🗣 Phrases asks the AI for collocations and idioms of a level instead.
"""

import asyncio
import logging
import random

from telegram import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.ext import CallbackQueryHandler, CommandHandler, ContextTypes

from language_learning_bot.bot.decks import DeckSnapshot, deck_snapshot
from language_learning_bot.bot.handlers.add_word import GENERATOR_KEY
from language_learning_bot.bot.handlers.bundle import SOURCE_KEY, show_preview, unsaved_cards
from language_learning_bot.bot.updates import prepare_in_background
from language_learning_bot.db.session import SessionLocal
from language_learning_bot.i18n import t
from language_learning_bot.languages import NATIVE_LANGUAGES, STUDY_LANGUAGES
from language_learning_bot.models.user import User
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.repositories.words import WordRepository
from language_learning_bot.services.bundles import Bundle, BundleSource, build_bundle, dictionary_card
from language_learning_bot.services.cards.generator import CardGenerationError
from language_learning_bot.services.cards.models import CardData
from language_learning_bot.services.dictionary.generator import DictionaryCardGenerator
from language_learning_bot.services.dictionary.levels import LEVELS, LevelList, LevelWord
from language_learning_bot.services.dictionary.store import DictionaryStore

logger = logging.getLogger(__name__)

LEVELS_KEY = "level_lists"  # in bot_data: language code -> LevelList

SUGGEST_PREFIX = "suggest:"
PHRASES = "phrases"  # suggest:phrases opens the level choice, suggest:phrases:B1 picks them
_PREPARING_KEY = "suggest_phrases_preparing"

SUGGESTION_SIZE = 15
# Picked at random from the next words of the level, so a repeat offers something else
POOL_SIZE = 60

# Saved phrases the AI is told to leave out, most recent first
MAX_AVOID = 300
PHRASES_TOPIC = (
    "the most useful fixed expressions for a learner at CEFR level {level}: everyday set phrases, "
    "collocations (verb + noun and the like) and common idioms. Not single words"
)

_random = random.Random()


async def suggest_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = await _load_user(update.effective_user.id)
    if user is None or not user.is_onboarded:
        await update.message.reply_text(t("common.setup_first"))
        return

    rows = _level_rows(SUGGEST_PREFIX)
    if context.bot_data.get(SOURCE_KEY) is not None:
        rows.append([InlineKeyboardButton(t("button.phrases"), callback_data=SUGGEST_PREFIX + PHRASES)])
    await update.message.reply_text(
        t("suggest.choose_level", language=_language_name(user.study_language)),
        reply_markup=InlineKeyboardMarkup(rows),
    )


def _level_rows(prefix: str) -> list[list[InlineKeyboardButton]]:
    return [
        [InlineKeyboardButton(level, callback_data=prefix + level) for level in LEVELS[i:i + 3]]
        for i in range(0, len(LEVELS), 3)
    ]


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    choice = query.data.removeprefix(SUGGEST_PREFIX)
    phrase_request = choice.startswith(f"{PHRASES}:")
    if phrase_request and context.user_data.get(_PREPARING_KEY):
        await query.answer(t("ai.busy"), show_alert=True)
        return
    await query.answer()

    user = await _load_user(query.from_user.id)
    deck = deck_snapshot(user, context.user_data)
    language = STUDY_LANGUAGES[user.study_language]

    if choice == PHRASES:
        await query.edit_message_text(
            t("suggest.choose_phrase_level", language=_language_name(language.code)),
            reply_markup=InlineKeyboardMarkup(_level_rows(f"{SUGGEST_PREFIX}{PHRASES}:")),
        )
        return
    if phrase_request:
        source = context.bot_data.get(SOURCE_KEY)
        if source is None:
            await query.edit_message_text(t("bundle.needs_ai"))
            return
        level = choice.removeprefix(f"{PHRASES}:")
        await query.edit_message_text(t("suggest.picking_phrases", level=level))
        prepare_in_background(
            update, context, _PREPARING_KEY, _suggest_phrases(query, context, user, level, deck, source),
        )
        return

    level = choice

    level_list: LevelList | None = context.bot_data.get(LEVELS_KEY, {}).get(language.code)
    generator = context.bot_data.get(GENERATOR_KEY)
    store = generator.dictionaries.get(language.code) if isinstance(generator, DictionaryCardGenerator) else None
    if level_list is None or store is None:
        await query.edit_message_text(
            t("suggest.not_installed", language=_language_name(language.code), code=language.code)
        )
        return

    async with SessionLocal() as session:
        saved = await WordRepository(session).list_all(user.id, language.code)
    known = {word.lemma for word in saved}

    waiting = [word for word in level_list.words(level) if word.lemma not in known][:POOL_SIZE]
    if not waiting:
        await query.edit_message_text(t("suggest.level_done", level=level))
        return

    # Dictionary lookups are blocking SQLite calls
    cards = await asyncio.to_thread(_cards, _random.sample(waiting, len(waiting)), store)
    if not cards:
        await query.edit_message_text(t("suggest.no_cards", level=level))
        return

    bundle = Bundle(t("suggest.title", language=_language_name(language.code), level=level), cards)
    await show_preview(query.message, context, language, bundle, cards, deck)


async def _suggest_phrases(
    query: CallbackQuery, context: ContextTypes.DEFAULT_TYPE, user: User, level: str,
    deck: DeckSnapshot, source: BundleSource,
) -> None:
    language = STUDY_LANGUAGES[user.study_language]
    native = NATIVE_LANGUAGES[user.native_language]
    await query.message.chat.send_action(ChatAction.TYPING)

    async with SessionLocal() as session:
        saved = await WordRepository(session).list_all(user.id, language.code)
    # Most recent first; single words don't need excluding, as the list is of phrases
    avoid = [word.lemma for word in saved if " " in word.lemma.strip()][:MAX_AVOID]

    try:
        response = await source.word_list(PHRASES_TOPIC.format(level=level), SUGGESTION_SIZE, language, native, avoid)
    except CardGenerationError as error:
        logger.warning("Phrase suggestions failed (%s)", type(error).__name__)
        await query.edit_message_text(t(error.message_key or "bundle.failed"))
        return

    generator = context.bot_data.get(GENERATOR_KEY)
    store = generator.dictionaries.get(language.code) if isinstance(generator, DictionaryCardGenerator) else None
    # Dictionary lookups are blocking SQLite calls
    bundle = await asyncio.to_thread(build_bundle, response, store)
    if not bundle.cards:
        await query.edit_message_text(t("bundle.failed"))
        return

    bundle.title = t("suggest.phrases_title", language=_language_name(language.code), level=level)
    await show_preview(query.message, context, language, bundle, await unsaved_cards(user, bundle.cards), deck)


def _language_name(code: str) -> str:
    return t(f"language.{code}")


def _cards(words: list[LevelWord], store: DictionaryStore) -> list[CardData]:
    """The first SUGGESTION_SIZE words the dictionary has."""

    cards = []
    for word in words:
        card = dictionary_card(store, word.lemma, word.part_of_speech)
        if card is not None:
            cards.append(card)
        if len(cards) == SUGGESTION_SIZE:
            break
    return cards


async def _load_user(telegram_id: int) -> User | None:
    async with SessionLocal() as session:
        return await UserRepository(session).get_by_telegram_id(telegram_id)


handlers = [
    CommandHandler("suggest", suggest_command),
    CallbackQueryHandler(on_callback, pattern=f"^{SUGGEST_PREFIX}"),
]
