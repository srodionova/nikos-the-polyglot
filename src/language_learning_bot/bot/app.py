import logging
from traceback import extract_tb

from telegram import Update
from telegram.error import TelegramError
from telegram.ext import Application, ContextTypes, TypeHandler

from language_learning_bot.bot.handlers import (
    add_word,
    bundle,
    info,
    lists,
    missing,
    reminders,
    review,
    start,
    stats,
    suggest,
    words,
)
from language_learning_bot.bot.commands import set_chat_menu, set_default_menus
from language_learning_bot.bot.updates import LearnerUpdateProcessor, set_update_user
from language_learning_bot.config import settings
from language_learning_bot.db.session import SessionLocal, engine
from language_learning_bot.i18n import set_language, t
from language_learning_bot.languages import STUDY_LANGUAGES
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.services.bundles import AgentBundleSource
from language_learning_bot.services.cards.generator import CodexCardGenerator, CardGenerator
from language_learning_bot.services.cards.openai_api import ai_allowed, set_ai_actor
from language_learning_bot.services.dictionary.generator import DictionaryCardGenerator
from language_learning_bot.services.dictionary.importer import (
    dictionary_path,
    levels_path,
    sentences_path,
    translations_path,
)
from language_learning_bot.services.dictionary.levels import LevelList
from language_learning_bot.services.dictionary.sentences import SentenceIndex
from language_learning_bot.services.dictionary.store import DictionaryStore
from language_learning_bot.services.dictionary.translations import TranslationIndex
from language_learning_bot.services.examples import AgentExampleSource, ExampleFinder
from language_learning_bot.services import leeches
from language_learning_bot.services.memory_hooks import AgentHookSource, fill_next_batch

logger = logging.getLogger(__name__)

HOOK_INTERVAL_SECONDS = 60
LANGUAGE_HANDLER_GROUP = -100


async def _on_startup(application: Application) -> None:
    await set_default_menus(application.bot)
    async with SessionLocal() as session:
        learners = await UserRepository(session).with_native_language()
    for user in learners:
        await set_chat_menu(application.bot, user.telegram_id, user.native_language)


async def _on_shutdown(application: Application) -> None:
    await engine.dispose()


def build_application() -> Application:
    if not settings.bot_token:
        raise RuntimeError("BOT_TOKEN is not set. Add it to .env")

    application = (
        Application.builder()
        .token(settings.bot_token)
        .concurrent_updates(LearnerUpdateProcessor(settings.bot_concurrent_updates))
        .post_init(_on_startup)
        .post_shutdown(_on_shutdown)
        .build()
    )

    application.bot_data[add_word.GENERATOR_KEY] = _card_generator()
    use_fallback = settings.card_source == "dictionary" and settings.agent_fallback
    application.bot_data[add_word.FALLBACK_KEY] = CodexCardGenerator() if use_fallback else None
    # The AI picks a bundle's words, so bundles need it on in either card source mode
    use_ai = settings.card_source == "agent" or settings.agent_fallback
    use_background_ai = use_ai and settings.ai_backend == "codex" and ai_allowed(settings.ai_background_user_id)
    application.bot_data[bundle.SOURCE_KEY] = AgentBundleSource() if use_ai else None

    # Optional: without them /suggest says how to build them
    application.bot_data[suggest.LEVELS_KEY] = {
        code: LevelList(levels_path(code))
        for code in STUDY_LANGUAGES
        if levels_path(code).exists()
    }

    # First for every update: keyboards are built in the learner's language
    application.add_handler(TypeHandler(Update, _set_language), group=LANGUAGE_HANDLER_GROUP)
    application.add_handlers(start.handlers)
    application.add_handlers(info.handlers)
    application.add_handlers(bundle.handlers)
    application.add_handlers(suggest.handlers)
    application.add_handlers(review.handlers)
    application.add_handlers(stats.handlers)
    application.add_handlers(words.handlers)
    application.add_handlers(lists.handlers)
    application.add_handlers(reminders.handlers)
    application.add_handlers(missing.handlers)
    # Text routing, most specific first: a list's name or words, a typed time zone, a saved-word edit,
    # a quiz answer; anything else falls through to the add-word flow
    application.add_handlers(lists.text_handlers, group=lists.TEXT_HANDLER_GROUP)
    application.add_handlers(reminders.text_handlers, group=reminders.TEXT_HANDLER_GROUP)
    application.add_handlers(words.text_handlers, group=words.TEXT_HANDLER_GROUP)
    application.add_handlers(review.text_handlers, group=review.TEXT_HANDLER_GROUP)
    # Last: catches any text message that isn't a command
    application.add_handlers(add_word.handlers)

    application.add_error_handler(_on_error)
    reminders.schedule_jobs(application)
    if use_background_ai:
        application.job_queue.run_repeating(
            _fill_memory_hooks, interval=HOOK_INTERVAL_SECONDS, first=20, data=AgentHookSource(),
        )
        application.job_queue.run_repeating(
            _help_with_leeches, interval=HOOK_INTERVAL_SECONDS, first=60, data=leeches.AgentLeechSource(),
        )
    application.job_queue.run_repeating(
        _fill_examples, interval=HOOK_INTERVAL_SECONDS, first=40, data=_example_finder(application, use_background_ai),
    )

    return application


def _card_generator() -> CardGenerator:
    match settings.card_source:
        case "agent":
            return CodexCardGenerator()

        case "dictionary":
            dictionaries = {}
            for code in STUDY_LANGUAGES:
                path = dictionary_path(code)
                if path.exists():
                    dictionaries[code] = DictionaryStore(path, STUDY_LANGUAGES[code].sound_key)
                else:
                    # Learners of this language get the same hint when they add a word
                    logger.warning("No dictionary for '%s' at %s. Build it with: uv run import-dictionary %s",
                                   code, path, code)
            if not dictionaries:
                raise RuntimeError("No dictionaries found. Build one with: uv run import-dictionary el")
            # Optional: without it, words typed in English get a hint to download it
            translations = {
                code: TranslationIndex(translations_path(code))
                for code in STUDY_LANGUAGES
                if translations_path(code).exists()
            }
            return DictionaryCardGenerator(dictionaries, translations)

        case other:
            raise RuntimeError(f"Unknown CARD_SOURCE={other!r}; use 'dictionary' or 'agent'")


def _example_finder(application: Application, use_ai: bool) -> ExampleFinder:
    generator = application.bot_data[add_word.GENERATOR_KEY]
    return ExampleFinder(
        # Optional: without them the AI writes every example
        sentences={
            code: SentenceIndex(sentences_path(code))
            for code in STUDY_LANGUAGES
            if sentences_path(code).exists()
        },
        dictionaries=generator.dictionaries if isinstance(generator, DictionaryCardGenerator) else {},
        ai=AgentExampleSource() if use_ai else None,
    )


async def _fill_examples(context: ContextTypes.DEFAULT_TYPE) -> None:
    set_ai_actor(settings.ai_background_user_id or None)
    await context.job.data.fill_next_batch()


async def _set_language(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    set_ai_actor(update.effective_user.id if update.effective_user else None)
    if update.effective_user is None:
        set_update_user(None)
        set_language(None)
        return
    telegram_id = update.effective_user.id
    async with SessionLocal() as session:
        user = await UserRepository(session).get_by_telegram_id(telegram_id)
    set_update_user(telegram_id, user)
    set_language(user.native_language if user else None)


async def _help_with_leeches(context: ContextTypes.DEFAULT_TYPE) -> None:
    set_ai_actor(settings.ai_background_user_id or None)
    await leeches.fill_next_batch(context.job.data)


async def _fill_memory_hooks(context: ContextTypes.DEFAULT_TYPE) -> None:
    set_ai_actor(settings.ai_background_user_id or None)
    await fill_next_batch(context.job.data)


async def _on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log the failure and tell the learner, so a command never goes silently unanswered."""
    error = context.error
    frames = extract_tb(error.__traceback__) if error is not None else []
    origin = next((frame.name for frame in reversed(frames) if "/language_learning_bot/" in frame.filename), "unknown")
    logger.error(
        "Update %s failed in %s (%s)",
        update.update_id if isinstance(update, Update) else None,
        origin,
        type(error).__name__,
    )
    if not isinstance(update, Update) or update.effective_chat is None:
        return
    try:
        await update.effective_chat.send_message(t("common.error"))
    except TelegramError as error:
        logger.warning("Could not report the error to the chat (%s)", type(error).__name__)
