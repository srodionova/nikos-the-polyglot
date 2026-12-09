"""The command menu in Telegram, in the learner's language.

Telegram would pick a menu by the language of the learner's app, which may not be the one they
chose here, so each chat gets its own.
"""

import logging

from telegram import Bot, BotCommand, BotCommandScopeChat
from telegram.error import TelegramError

from language_learning_bot.i18n import DEFAULT_LANGUAGE, LOCALES, t

logger = logging.getLogger(__name__)

COMMANDS = ("review", "practice", "bundle", "suggest", "lists", "vocabulary", "stats", "missing", "reminders", "settings", "info")


def menu(ui: str) -> list[BotCommand]:
    return [BotCommand(name, t(f"command.{name}", ui=ui)) for name in COMMANDS]


async def set_default_menus(bot: Bot) -> None:
    """For people who haven't chosen a language yet: follows the language of their app."""
    await bot.set_my_commands(menu(DEFAULT_LANGUAGE))
    for code in LOCALES:
        if code != DEFAULT_LANGUAGE:
            await bot.set_my_commands(menu(code), language_code=code)


async def set_chat_menu(bot: Bot, chat_id: int, ui: str) -> None:
    try:
        await bot.set_my_commands(menu(ui), scope=BotCommandScopeChat(chat_id))
    except TelegramError:
        # The learner blocked the bot, or never opened this one (a new bot token): the menu can wait
        logger.warning("Couldn't set the command menu for chat %s", chat_id, exc_info=True)
