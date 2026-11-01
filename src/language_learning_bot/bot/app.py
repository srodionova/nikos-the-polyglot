import logging

from telegram import BotCommand, Update
from telegram.error import TelegramError
from telegram.ext import Application, ContextTypes

from language_learning_bot.bot.handlers import (
    add_word,
    bundle,
    info,
    missing,
    reminders,
    review,
    start,
    stats,
    suggest,
    words,
)
from language_learning_bot.config import settings
from language_learning_bot.db.session import engine
from language_learning_bot.languages import STUDY_LANGUAGES
from language_learning_bot.services.bundles import AgentBundleSource
from language_learning_bot.services.cards.generator import AgentSdkCardGenerator, CardGenerator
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


async def _on_startup(application: Application) -> None:
    await application.bot.set_my_commands([
        BotCommand("review", "Review words that are due"),
        BotCommand("practice", "Quiz yourself in a mode you pick"),
        BotCommand("bundle", "Add words for a topic, e.g. /bundle top 50 slang words"),
        BotCommand("suggest", "Words for your level"),
        BotCommand("list", "Browse, search and edit your words"),
        BotCommand("stats", "Your progress"),
        BotCommand("missing", "Words the dictionary didn't have"),
        BotCommand("reminders", "Daily reminder and time zone"),
        BotCommand("settings", "Change languages"),
        BotCommand("info", "What can this bot do?"),
    ])


async def _on_shutdown(application: Application) -> None:
    await engine.dispose()


def build_application() -> Application:
    if not settings.bot_token:
        raise RuntimeError("BOT_TOKEN is not set. Add it to .env")

    application = (
        Application.builder()
        .token(settings.bot_token)
        .post_init(_on_startup)
        .post_shutdown(_on_shutdown)
        .build()
    )

    application.bot_data[add_word.GENERATOR_KEY] = _card_generator()
    use_fallback = settings.card_source == "dictionary" and settings.agent_fallback
    application.bot_data[add_word.FALLBACK_KEY] = AgentSdkCardGenerator() if use_fallback else None
    # The AI picks a bundle's words, so bundles need it on in either card source mode
    use_ai = settings.card_source == "agent" or settings.agent_fallback
    application.bot_data[bundle.SOURCE_KEY] = AgentBundleSource() if use_ai else None

    # Optional: without them /suggest says how to build them
    application.bot_data[suggest.LEVELS_KEY] = {
        code: LevelList(levels_path(code))
        for code in STUDY_LANGUAGES
        if levels_path(code).exists()
    }

    application.add_handlers(start.handlers)
    application.add_handlers(info.handlers)
    application.add_handlers(bundle.handlers)
    application.add_handlers(suggest.handlers)
    application.add_handlers(review.handlers)
    application.add_handlers(stats.handlers)
    application.add_handlers(words.handlers)
    application.add_handlers(reminders.handlers)
    application.add_handlers(missing.handlers)
    # Text routing, most specific first: a typed time zone, a saved-word edit, a quiz answer;
    # anything else falls through to the add-word flow
    application.add_handlers(reminders.text_handlers, group=reminders.TEXT_HANDLER_GROUP)
    application.add_handlers(words.text_handlers, group=words.TEXT_HANDLER_GROUP)
    application.add_handlers(review.text_handlers, group=review.TEXT_HANDLER_GROUP)
    # Last: catches any text message that isn't a command
    application.add_handlers(add_word.handlers)

    application.add_error_handler(_on_error)
    reminders.schedule_jobs(application)
    if use_ai:
        application.job_queue.run_repeating(
            _fill_memory_hooks, interval=HOOK_INTERVAL_SECONDS, first=20, data=AgentHookSource(),
        )
        application.job_queue.run_repeating(
            _help_with_leeches, interval=HOOK_INTERVAL_SECONDS, first=60, data=leeches.AgentLeechSource(),
        )
    application.job_queue.run_repeating(
        _fill_examples, interval=HOOK_INTERVAL_SECONDS, first=40, data=_example_finder(application, use_ai),
    )

    return application


def _card_generator() -> CardGenerator:
    match settings.card_source:
        case "agent":
            return AgentSdkCardGenerator()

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
    await context.job.data.fill_next_batch()


async def _help_with_leeches(context: ContextTypes.DEFAULT_TYPE) -> None:
    await leeches.fill_next_batch(context.job.data)


async def _fill_memory_hooks(context: ContextTypes.DEFAULT_TYPE) -> None:
    await fill_next_batch(context.job.data)


async def _on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log the failure and tell the learner, so a command never goes silently unanswered."""
    logger.error("Update %s failed", update, exc_info=context.error)
    if not isinstance(update, Update) or update.effective_chat is None:
        return
    try:
        await update.effective_chat.send_message("⚠️ Something went wrong. Please try again.")
    except TelegramError:
        logger.exception("Couldn't report the error to the chat")
