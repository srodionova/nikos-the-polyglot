"""/stats: progress overview."""

from datetime import timedelta

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import CommandHandler, ContextTypes

from language_learning_bot.db.session import SessionLocal
from language_learning_bot.db.types import utcnow
from language_learning_bot.i18n import t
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
            await update.message.reply_text(t("common.setup_first"))
            return

        language = STUDY_LANGUAGES[user.study_language]
        now = utcnow()
        repo = ReviewRepository(session)
        cards, queue = await load_queue(repo, user, language.code, now)
        reviews = await repo.reviews_since(user.id, language.code, now - timedelta(days=HISTORY_DAYS))
        leeches = await repo.count_leeches(user.id, language.code)
        sure_answers, sure_right = await repo.sure_answers(user.id, language.code)

    if not cards:
        await update.message.reply_text(t("common.empty_list"))
        return

    stats = compute_stats(cards, queue, reviews, now, user.tz)
    label = f"{language.flag} {t(f'language.{language.code}')}"
    html = render(stats, label, leeches, sure_answers, sure_right)
    await update.message.reply_text(html, parse_mode=ParseMode.HTML)


def render(stats: Stats, language_label: str, leeches: int = 0, sure_answers: int = 0, sure_right: int = 0) -> str:
    total = sum(stats.stages.values())

    lines = [
        t("stats.title", language=language_label),
        "",
        t("stats.words_one") if total == 1 else t("stats.words_many", count=total),
    ]
    for stage, label in [
        (Stage.MATURE, t("stats.mature")),
        (Stage.YOUNG, t("stats.young")),
        (Stage.LEARNING, t("stats.learning")),
        (Stage.NEW, t("stats.new")),
    ]:
        if stats.stages[stage]:
            lines.append(f"{stage.icon} {stats.stages[stage]} {label}")

    lines += [
        "",
        t("stats.due_now", count=stats.due_now) + (" · /review" if stats.due_now else ""),
        t("stats.due_tomorrow", count=stats.due_tomorrow),
        "",
        t("stats.today", activity=_activity(stats.reviews_today, stats.accuracy_today)),
        t("stats.week", activity=_activity(stats.reviews_week, stats.accuracy_week)),
    ]
    if stats.streak_days:
        lines.append(t("stats.streak_one") if stats.streak_days == 1 else t("stats.streak_many", count=stats.streak_days))

    if sure_answers:
        lines.append(t("stats.sure", share=f"{sure_right / sure_answers:.0%}", count=sure_answers))
    if leeches:
        lines.append(t("stats.leeches", count=leeches))

    return "\n".join(lines)


def _activity(count: int, accuracy: float | None) -> str:
    if not count:
        return t("stats.no_reviews")
    share = f"{accuracy:.0%}"
    return t("stats.activity_one", share=share) if count == 1 else t("stats.activity_many", count=count, share=share)


handlers = [
    CommandHandler("stats", stats_command),
]
