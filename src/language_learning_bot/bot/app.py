from telegram import BotCommand
from telegram.ext import Application

from language_learning_bot.bot.handlers import start
from language_learning_bot.config import settings
from language_learning_bot.db.session import engine


async def _on_startup(application: Application) -> None:
    await application.bot.set_my_commands([
        BotCommand("settings", "Change languages"),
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

    application.add_handlers(start.handlers)

    return application
