"""/review: flashcard sessions with FSRS spaced repetition.

One message per session, edited in place: card front -> answer with rating buttons ->
next card front -> ... -> summary.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

import fsrs
from telegram import InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import CallbackQueryHandler, CommandHandler, ContextTypes

from language_learning_bot.bot.keyboards import review as kb
from language_learning_bot.config import settings
from language_learning_bot.db.session import SessionLocal
from language_learning_bot.db.types import utcnow
from language_learning_bot.languages import NATIVE_LANGUAGES, STUDY_LANGUAGES
from language_learning_bot.models.review import Direction, QuizMode, ReviewCard
from language_learning_bot.models.user import User
from language_learning_bot.repositories.reviews import ReviewRepository
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.services.cards.models import CardData
from language_learning_bot.services.review import scheduler
from language_learning_bot.services.review.queue import build_queue, day_start

SESSION_KEY = "review_session"  # in user_data


@dataclass
class ReviewSession:
    reviewed: int = 0
    again: int = 0
    # The card currently on screen; answers for any other card are stale button taps
    current_card_id: int | None = None
    shown_at: datetime | None = None


async def review_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    async with SessionLocal() as session:
        user = await UserRepository(session).get_by_telegram_id(update.effective_user.id)

    if user is None or not user.is_onboarded:
        await update.message.reply_text("Let's set up your languages first: /start")
        return

    context.user_data[SESSION_KEY] = ReviewSession()
    html, keyboard = await _next_screen(context, user)
    await update.message.reply_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    action, card_id, rating = kb.parse_callback(query.data)

    async with SessionLocal() as session:
        user = await UserRepository(session).get_by_telegram_id(query.from_user.id)

    review_session: ReviewSession | None = context.user_data.get(SESSION_KEY)

    if action == kb.STOP:
        await query.answer()
        html = _summary(review_session, next_available=None, stopped=True)
        context.user_data.pop(SESSION_KEY, None)
        await query.edit_message_text(html, parse_mode=ParseMode.HTML)
        return

    if review_session is None or review_session.current_card_id != card_id:
        # Double tap, an old message, or the bot restarted mid-session
        await query.answer("This card is no longer active. Send /review to continue.")
        await query.edit_message_reply_markup(reply_markup=None)
        return

    await query.answer()

    match action:
        case kb.SHOW:
            html, keyboard = await _answer_screen(user, card_id)
            await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)

        case kb.RATE:
            result_line = await _rate(user, review_session, card_id, rating)
            html, keyboard = await _next_screen(context, user, result_line)
            await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def _rate(user: User, review_session: ReviewSession, card_id: int, rating: fsrs.Rating) -> str:
    now = utcnow()

    async with SessionLocal() as session:
        repo = ReviewRepository(session)
        card = await repo.get(card_id, user.id)
        interval = scheduler.review(card, rating, now)

        duration_ms = None
        if review_session.shown_at is not None:
            duration_ms = int((now - review_session.shown_at).total_seconds() * 1000)

        await repo.record(card, rating.value, QuizMode.FLASHCARD, now, duration_ms)

    review_session.reviewed += 1
    review_session.again += rating == fsrs.Rating.Again
    review_session.current_card_id = None

    return f"<i>{kb.RATING_LABELS[rating]} · next in {scheduler.format_interval(interval)}</i>"


async def _next_screen(
    context: ContextTypes.DEFAULT_TYPE,
    user: User,
    result_line: str | None = None,
) -> tuple[str, InlineKeyboardMarkup | None]:
    """Front of the next card, or the session summary when nothing is left."""

    review_session: ReviewSession = context.user_data[SESSION_KEY]
    language = STUDY_LANGUAGES[user.study_language]
    now = utcnow()

    async with SessionLocal() as session:
        repo = ReviewRepository(session)
        cards = await repo.all_cards(user.id, language.code)
        introduced_today = await repo.count_new_introduced_since(user.id, language.code, day_start(now))

    if not cards:
        context.user_data.pop(SESSION_KEY, None)
        return "📭 Your list is empty. Send me a word to add it.", None

    queue = build_queue(
        cards,
        now,
        new_allowance=settings.new_cards_per_day - introduced_today,
        learn_ahead=timedelta(minutes=settings.learn_ahead_minutes),
    )

    if not queue.cards:
        context.user_data.pop(SESSION_KEY, None)
        html = _summary(review_session, queue.next_available, stopped=False)
        return (f"{result_line}\n\n{html}" if result_line else html), None

    card = queue.cards[0]
    review_session.current_card_id = card.id
    review_session.shown_at = now

    lines = []
    if result_line:
        lines.append(result_line)
    if queue.early:
        lines.append("<i>⏩ Nothing else is due, so this one comes back early.</i>")
    if lines:
        lines.append("")
    lines += [
        _direction_label(user, card),
        "",
        language.render_front(CardData.from_word(card.word), recall=card.direction == Direction.RECALL),
        "",
        f"<i>{len(queue.cards)} left</i>",
    ]

    return "\n".join(lines), kb.front_keyboard(card.id)


async def _answer_screen(user: User, card_id: int) -> tuple[str, InlineKeyboardMarkup]:
    language = STUDY_LANGUAGES[user.study_language]
    now = utcnow()

    async with SessionLocal() as session:
        card = await ReviewRepository(session).get(card_id, user.id)

    html = "\n".join([
        _direction_label(user, card),
        "",
        language.render(CardData.from_word(card.word)),
        "",
        "<i>How well did you remember?</i>",
    ])

    return html, kb.rating_keyboard(card.id, scheduler.preview(card, now))


def _direction_label(user: User, card: ReviewCard) -> str:
    study = STUDY_LANGUAGES[user.study_language].flag
    native = NATIVE_LANGUAGES[user.native_language].flag
    if card.direction == Direction.RECALL:
        return f"{native} → {study}"
    return f"{study} → {native}"


def _summary(review_session: ReviewSession | None, next_available: datetime | None, stopped: bool) -> str:
    reviewed = review_session.reviewed if review_session else 0
    again = review_session.again if review_session else 0

    if reviewed == 0 and not stopped:
        title = "✅ Nothing to review right now."
    elif stopped:
        title = "⏹ Session stopped."
    else:
        title = "🎉 All done for now!"

    lines = [f"<b>{title}</b>"]
    if reviewed:
        lines.append(f"Reviewed: {reviewed}" + (f" · again: {again}" if again else ""))
    if next_available is not None:
        lines.append(f"Next card in {scheduler.format_interval(next_available - utcnow())}.")
    if stopped:
        lines.append("Send /review to continue.")

    return "\n".join(lines)


handlers = [
    CommandHandler("review", review_command),
    CallbackQueryHandler(on_callback, pattern=f"^{kb.REVIEW_PREFIX}"),
]
