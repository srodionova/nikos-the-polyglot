"""/reminders: daily "cards are due" reminder and the learner's time zone.

A repeating job checks every few minutes for users whose reminder hour has passed today
(in their time zone) and who haven't been reminded yet today. If the bot was offline at
the reminder time, the reminder is sent once it's back, still the same day.
"""

import logging
from datetime import date, datetime, timedelta
from html import escape
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from telegram import InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import Forbidden
from telegram.ext import (
    Application,
    ApplicationHandlerStop,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from language_learning_bot.bot.keyboards import reminders as kb
from language_learning_bot.db.session import SessionLocal
from language_learning_bot.db.types import utcnow
from language_learning_bot.i18n import t
from language_learning_bot.models.user import User
from language_learning_bot.repositories.reviews import ReviewRepository
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.services.review.due import load_queue

logger = logging.getLogger(__name__)

CHECK_INTERVAL = timedelta(minutes=5)

AWAITING_TIMEZONE_KEY = "awaiting_timezone"  # in user_data


async def reminders_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    async with SessionLocal() as session:
        user = await UserRepository(session).get_by_telegram_id(update.effective_user.id)

    if user is None or not user.is_onboarded:
        await update.message.reply_text(t("common.setup_first"))
        return

    html, keyboard = _settings_screen(user)
    await update.message.reply_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    action, arg = kb.parse_callback(query.data)
    context.user_data.pop(AWAITING_TIMEZONE_KEY, None)

    async with SessionLocal() as session:
        repo = UserRepository(session)
        user = await repo.get_by_telegram_id(query.from_user.id)
        notice = None

        match action:
            case kb.SET_HOUR:
                hour = int(arg)
                await repo.update(user, reminder_hour=hour, last_reminder_date=_first_reminder_skip(user, hour))
                notice = t("reminders.set", hour=f"{hour:02}")

            case kb.OFF:
                await repo.update(user, reminder_hour=None)
                notice = t("reminders.off")

            case kb.TIMEZONE_MENU:
                await query.edit_message_text(
                    t("reminders.your_zone", zone=escape(user.timezone)),
                    parse_mode=ParseMode.HTML,
                    reply_markup=kb.timezone_keyboard(),
                )
                return

            case kb.SET_TIMEZONE:
                await repo.update(user, timezone=arg)
                notice = t("reminders.zone_set", zone=arg)

            case kb.OTHER_TIMEZONE:
                context.user_data[AWAITING_TIMEZONE_KEY] = True
                await query.edit_message_text(
                    t("reminders.send_zone"),
                    parse_mode=ParseMode.HTML,
                )
                return

            case kb.BACK:
                pass

    html, keyboard = _settings_screen(user, notice)
    await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """A typed time zone after "Other…". Passes through otherwise."""

    if not context.user_data.get(AWAITING_TIMEZONE_KEY):
        return

    name = update.message.text.strip()
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        await update.message.reply_text(
            t("reminders.unknown_zone", zone=name),
        )
        raise ApplicationHandlerStop

    context.user_data.pop(AWAITING_TIMEZONE_KEY, None)
    async with SessionLocal() as session:
        repo = UserRepository(session)
        user = await repo.get_by_telegram_id(update.effective_user.id)
        await repo.update(user, timezone=name)

    html, keyboard = _settings_screen(user, t("reminders.zone_set", zone=name))
    await update.message.reply_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)
    raise ApplicationHandlerStop


def _settings_screen(user: User, notice: str | None = None) -> tuple[str, InlineKeyboardMarkup]:
    lines = [notice, ""] if notice else []
    lines.append(t("reminders.title"))
    if user.reminder_hour is None:
        lines.append(t("reminders.pick_time"))
    else:
        lines.append(t("reminders.every_day", hour=f"{user.reminder_hour:02}"))
    lines.append(t("reminders.time_zone", zone=escape(user.timezone)))
    return "\n".join(lines), kb.settings_keyboard(user.reminder_hour)


def _first_reminder_skip(user: User, hour: int) -> date | None:
    """If today's reminder time has already passed, start tomorrow instead of right away."""
    local_now = utcnow().astimezone(user.tz)
    return local_now.date() if local_now.hour >= hour else None


async def send_due_reminders(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Job: remind every user whose reminder hour has passed today and who has cards due."""

    now = utcnow()
    async with SessionLocal() as session:
        users = await UserRepository(session).with_reminders()

    for user in users:
        try:
            await _remind(context, user, now)
        except Exception:
            # One user's failure must not stop reminders for everyone else
            logger.exception("Reminder failed for user %s", user.id)


async def _remind(context: ContextTypes.DEFAULT_TYPE, user: User, now: datetime) -> None:
    local_now = now.astimezone(user.tz)
    if not user.is_onboarded or local_now.hour < user.reminder_hour or user.last_reminder_date == local_now.date():
        return

    async with SessionLocal() as session:
        # Loaded in another session; attach it so the updates below are saved
        user = await session.merge(user)
        _, queue = await load_queue(ReviewRepository(session), user, user.study_language, now)
        due = 0 if queue.early else len(queue.cards)

        if due:
            # Runs outside any update, so the language is the learner's, not the current one
            ui = user.native_language
            name = t(f"language.{user.study_language}", ui=ui)
            try:
                await context.bot.send_message(
                    user.telegram_id,
                    t("reminders.due_one", ui=ui, language=name) if due == 1
                    else t("reminders.due_many", ui=ui, language=name, count=due),
                )
            except Forbidden:
                # The user blocked the bot: stop trying
                logger.info("User %s blocked the bot; turning reminders off", user.id)
                await UserRepository(session).update(user, reminder_hour=None)
                return

        # Checked today, whether or not anything was due
        await UserRepository(session).update(user, last_reminder_date=local_now.date())


def schedule_jobs(application: Application) -> None:
    application.job_queue.run_repeating(send_due_reminders, interval=CHECK_INTERVAL, first=timedelta(seconds=30))


# A typed time zone is checked before quiz answers and the add-word flow
TEXT_HANDLER_GROUP = -3

handlers = [
    CommandHandler("reminders", reminders_command),
    CallbackQueryHandler(on_callback, pattern=f"^{kb.REMINDERS_PREFIX}"),
]

text_handlers = [
    MessageHandler(filters.TEXT & ~filters.COMMAND, on_text),
]
