"""/suggest: words for the learner's level, added after the same preview as /bundle."""

import asyncio
import random

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import CallbackQueryHandler, CommandHandler, ContextTypes

from language_learning_bot.bot.handlers.add_word import GENERATOR_KEY
from language_learning_bot.bot.handlers.bundle import show_preview
from language_learning_bot.db.session import SessionLocal
from language_learning_bot.i18n import t
from language_learning_bot.languages import STUDY_LANGUAGES
from language_learning_bot.models.user import User
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.repositories.words import WordRepository
from language_learning_bot.services.bundles import Bundle, dictionary_card
from language_learning_bot.services.cards.models import CardData
from language_learning_bot.services.dictionary.generator import DictionaryCardGenerator
from language_learning_bot.services.dictionary.levels import LEVELS, LevelList, LevelWord
from language_learning_bot.services.dictionary.store import DictionaryStore

LEVELS_KEY = "level_lists"  # in bot_data: language code -> LevelList

SUGGEST_PREFIX = "suggest:"

SUGGESTION_SIZE = 15
# Picked at random from the next words of the level, so a repeat offers something else
POOL_SIZE = 60

_random = random.Random()


async def suggest_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = await _load_user(update.effective_user.id)
    if user is None or not user.is_onboarded:
        await update.message.reply_text("Let's set up your languages first: /start")
        return

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton(level, callback_data=SUGGEST_PREFIX + level) for level in LEVELS[i:i + 3]]
        for i in range(0, len(LEVELS), 3)
    ])
    await update.message.reply_text(
        t("suggest.choose_level", language=_language_name(user.study_language)),
        reply_markup=keyboard,
    )


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()

    level = query.data.removeprefix(SUGGEST_PREFIX)
    user = await _load_user(query.from_user.id)
    language = STUDY_LANGUAGES[user.study_language]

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
    await show_preview(query.message, context, language, bundle, cards)


def _language_name(code: str) -> str:
    return t(f"language.{code}")


def _cards(words: list[LevelWord], store: DictionaryStore) -> list[CardData]:
    """The first SUGGESTION_SIZE words the dictionary has."""

    cards = []
    for word in words:
        card = dictionary_card(store, word.lemma, word.part_of_speech)
        if card is not None:
            cards.append(card.model_copy(update={"notes": None}))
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
