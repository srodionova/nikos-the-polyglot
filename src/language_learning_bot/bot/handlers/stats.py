"""/stats: progress overview."""

from datetime import timedelta

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import CommandHandler, ContextTypes

from language_learning_bot.db.session import SessionLocal
from language_learning_bot.db.types import utcnow
from language_learning_bot.languages import STUDY_LANGUAGES
from language_learning_bot.repositories.reviews import ReviewRepository
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.services.review.due import load_queue
from language_learning_bot.services.stats import Stage, Stats, compute_stats

# How far back to look for the streak
HISTORY_DAYS = 400


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    async with SessionLocal() as session:
        user = await UserRepository(session).get_by_telegram_id(update.effective_user.id)

        if user is None or not user.is_onboarded:
            await update.message.reply_text("Let's set up your languages first: /start")
            return

        language = STUDY_LANGUAGES[user.study_language]
        now = utcnow()
        repo = ReviewRepository(session)
        cards, queue = await load_queue(repo, user, language.code, now)
        reviews = await repo.reviews_since(user.id, language.code, now - timedelta(days=HISTORY_DAYS))
        leeches = await repo.count_leeches(user.id, language.code)
        sure_answers, sure_right = await repo.sure_answers(user.id, language.code)

    if not cards:
        await update.message.reply_text("📭 Your list is empty. Send me a word to add it.")
        return

    stats = compute_stats(cards, queue, reviews, now, user.tz)
    html = render(stats, language.label, leeches, sure_answers, sure_right)
    await update.message.reply_text(html, parse_mode=ParseMode.HTML)


def render(stats: Stats, language_label: str, leeches: int = 0, sure_answers: int = 0, sure_right: int = 0) -> str:
    total = sum(stats.stages.values())

    lines = [
        f"📊 <b>Your {language_label}</b>",
        "",
        f"<b>{total}</b> {'word' if total == 1 else 'words'}",
    ]
    for stage, label in [
        (Stage.MATURE, "well known (3+ weeks)"),
        (Stage.YOUNG, "in review"),
        (Stage.LEARNING, "learning"),
        (Stage.NEW, "not started"),
    ]:
        if stats.stages[stage]:
            lines.append(f"{stage.icon} {stats.stages[stage]} {label}")

    lines += [
        "",
        f"📚 Due now: <b>{stats.due_now}</b>" + (" · /review" if stats.due_now else ""),
        f"📅 Due tomorrow: {stats.due_tomorrow}",
        "",
        f"Today: {_activity(stats.reviews_today, stats.accuracy_today)}",
        f"Last 7 days: {_activity(stats.reviews_week, stats.accuracy_week)}",
    ]
    if stats.streak_days:
        lines.append(f"🔥 Streak: {stats.streak_days} {'day' if stats.streak_days == 1 else 'days'}")

    if sure_answers:
        lines.append(f"🎯 When you felt sure: {sure_right / sure_answers:.0%} right ({sure_answers})")
    if leeches:
        lines.append(f"🩹 Tricky words with extra help: {leeches}")

    return "\n".join(lines)


def _activity(count: int, accuracy: float | None) -> str:
    if not count:
        return "no reviews"
    return f"{count} {'answer' if count == 1 else 'answers'}, {accuracy:.0%} correct"


handlers = [
    CommandHandler("stats", stats_command),
]
