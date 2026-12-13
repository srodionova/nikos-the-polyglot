"""/review and /practice: quiz sessions.

/review follows the FSRS schedule: each due card is asked in a mode that fits how well it's
known (see services/review/modes.py) and the answer updates the schedule.
/practice quizzes random words in a mode the learner picks and records nothing.
Both can be limited to one of the learner's lists (/lists): see start_review and practice_menu_keyboard.

Button answers edit the session message in place; a typed answer gets the next card as a
new message.
"""

import logging
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum, auto
from html import escape
from secrets import randbits
from unicodedata import normalize as unicode_normalize

import fsrs
from telegram import CallbackQuery, InlineKeyboardMarkup, Message, Update
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import (
    ApplicationHandlerStop,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from language_learning_bot.bot.keyboards import review as kb
from language_learning_bot.bot.updates import get_update_user
from language_learning_bot.config import settings
from language_learning_bot.db.session import SessionLocal
from language_learning_bot.db.types import utcnow
from language_learning_bot.i18n import t
from language_learning_bot.languages import NATIVE_LANGUAGES, STUDY_LANGUAGES
from language_learning_bot.languages.base import LanguageProfile
from language_learning_bot.models.review import Confidence, Direction, QuizMode, ReviewCard
from language_learning_bot.models.user import User
from language_learning_bot.models.word import Word
from language_learning_bot.models.word_list import WordList
from language_learning_bot.repositories.reviews import ReviewRepository
from language_learning_bot.repositories.word_lists import WordListRepository
from language_learning_bot.repositories.words import WordRepository
from language_learning_bot.services import audio, memory_hooks
from language_learning_bot.services.cards.generator import CardGenerationError
from language_learning_bot.services.cards.models import CardData
from language_learning_bot.services.cards.openai_api import ai_allowed
from language_learning_bot.services.review import scheduler
from language_learning_bot.services.review.clues import Clue, generate_clues
from language_learning_bot.services.review.drills import (
    BUILTIN_ORDINAL_LIMIT,
    MAX_ORDINAL_DIGITS,
    DrillQuestion,
    large_ordinal_question,
    ordinal_question,
    ordinal_round,
    time_round,
)
from language_learning_bot.services.review.grading import Verdict, grade
from language_learning_bot.services.review.modes import (
    MULTIPLE_CHOICE_OPTIONS,
    choose_mode,
    gap_example,
    short_translation,
)
from language_learning_bot.services.review.practice import (
    GENERATED_MODES,
    SPELLING_MODES,
    NotEnoughWords,
    PracticeMode,
    SpellingPuzzle,
    plan_round,
    spelling_word,
)
from language_learning_bot.services.review.due import load_queue

logger = logging.getLogger(__name__)

SESSION_KEY = "review_session"  # in user_data

TYPED_MODES = {QuizMode.TYPING, QuizMode.FILL_GAP, QuizMode.FORM, QuizMode.DICTATION, QuizMode.DEFINITION}

_random = random.Random()
DRILL_BUILDERS = {PracticeMode.TIME: time_round, PracticeMode.ORDINALS: ordinal_round}


class Phase(Enum):
    QUESTION = auto()          # waiting for an answer
    ANSWER = auto()            # a flashcard answer is visible and can be rated
    MISTAKE_PENDING = auto()   # typed answer graded wrong; Again not recorded until Next / I was right
    MISTAKE_RECORDED = auto()  # wrong answer recorded; waiting for Next


@dataclass
class Challenge:
    """The card currently on screen and what counts as the right answer."""

    card_id: int
    mode: QuizMode
    shown_at: datetime
    phase: Phase = Phase.QUESTION
    presentation_id: int = field(default_factory=lambda: randbits(63))
    options: list[str] = field(default_factory=list)  # multiple choice
    correct_option: int | None = None
    expected: str | None = None                       # typing / fill the gap
    lemma: str | None = None                          # fill the gap: the dictionary form
    skip_rating: fsrs.Rating | None = None            # flashcard: what "Skip" counts as
    confidence: Confidence | None = None              # flashcard: how sure the learner felt
    translation: str | None = None                    # dictation / definition: shown after a right answer
    hints: tuple[str, ...] = ()
    hints_used: int = 0
    unhinted_html: str | None = None
    spelling: SpellingPuzzle | None = None
    spelling_header: str = ""
    drill_solution: str | None = None


@dataclass
class Practice:
    """A practice round: a fixed list of questions, nothing written to the schedule."""

    items: list[tuple[int, QuizMode]]  # (review card id, quiz mode), asked in order
    total: int
    correct: int = 0
    clues: dict[int, Clue] = field(default_factory=dict)
    drill: list[DrillQuestion] | None = None


@dataclass
class ReviewSession:
    reviewed: int = 0
    again: int = 0
    challenge: Challenge | None = None
    practice: Practice | None = None  # set for /practice rounds
    # Set when reviewing one list: only its words are asked
    list_id: int | None = None
    list_name: str | None = None
    # The message showing the session; its buttons are removed when a typed answer moves on
    chat_id: int | None = None
    message_id: int | None = None
    # The voice message for the current card; deleted on moving on, since the session message stays above it
    voice_message_id: int | None = None
    custom_ordinal: bool = False


async def review_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = await _load_user(update.effective_user.id)

    if user is None or not user.is_onboarded:
        await update.message.reply_text(t("common.setup_first"))
        return

    await start_review(update.message, context, user)


async def start_review(
    message: Message,
    context: ContextTypes.DEFAULT_TYPE,
    user: User,
    word_list: WordList | None = None,
) -> None:
    """A review session in reply to `message`: all due cards, or only those of `word_list`."""

    await _end_previous_session(context)
    review_session = ReviewSession(
        list_id=word_list.id if word_list else None,
        list_name=word_list.name if word_list else None,
    )
    context.user_data[SESSION_KEY] = review_session

    html, keyboard = await _next_screen(context, user)
    await _send(message, review_session, html, keyboard)


async def practice_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = await _load_user(update.effective_user.id)

    if user is None or not user.is_onboarded:
        await update.message.reply_text(t("common.setup_first"))
        return

    async with SessionLocal() as session:
        word_count = await WordRepository(session).count(user.id, user.study_language)
    await update.message.reply_text(
        t("practice.menu"),
        parse_mode=ParseMode.HTML,
        reply_markup=kb.practice_menu_keyboard(has_words=bool(word_count)),
    )


async def on_practice_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    mode, list_id = kb.parse_practice_callback(query.data)
    user = await _load_user(query.from_user.id)
    language = STUDY_LANGUAGES[user.study_language]

    if mode is PracticeMode.CUSTOM_ORDINAL:
        await query.answer()
        await _end_previous_session(context)
        context.user_data[SESSION_KEY] = ReviewSession(
            chat_id=query.message.chat_id, message_id=query.message.message_id, custom_ordinal=True,
        )
        await query.edit_message_text(
            t("practice.ordinal_input", digits=MAX_ORDINAL_DIGITS), reply_markup=kb.stop_keyboard(),
        )
        return

    if mode in DRILL_BUILDERS:
        await query.answer()
        await _end_previous_session(context)
        questions = DRILL_BUILDERS[mode](language.code, _random)
        review_session = ReviewSession(
            practice=Practice(items=[], total=len(questions), drill=questions),
            chat_id=query.message.chat_id,
            message_id=query.message.message_id,
        )
        context.user_data[SESSION_KEY] = review_session
        html, keyboard = await _next_screen(context, user)
        await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)
        return

    word_list = None
    async with SessionLocal() as session:
        cards = await ReviewRepository(session).all_cards(user.id, language.code)
        if list_id is not None:
            lists = WordListRepository(session)
            word_list = await lists.get(list_id, user.id)
            word_ids = await lists.word_ids(list_id) if word_list else set()

    if list_id is not None and not word_ids:
        await query.answer(t("lists.empty"), show_alert=True)
        return

    try:
        items = plan_round(cards, mode, language, _random, word_ids=word_ids if list_id is not None else None)
    except NotEnoughWords as error:
        # A pop-up rather than an edit: a second tap would leave the text unchanged and Telegram rejects that
        await query.answer(f"🤷 {error.message}", show_alert=True)
        return

    if mode is PracticeMode.DICTATION and not audio.available(language):
        await query.answer(t("practice.no_audio"), show_alert=True)
        return

    quiz_mode = items[0][1]
    if quiz_mode in GENERATED_MODES and settings.card_source != "agent" and not settings.agent_fallback:
        await query.answer(t("practice.clues_need_ai"), show_alert=True)
        return
    if quiz_mode in GENERATED_MODES and not ai_allowed(user.telegram_id):
        await query.answer(t("ai.not_allowed"), show_alert=True)
        return

    await query.answer()

    if quiz_mode in GENERATED_MODES:
        current = context.user_data.get(SESSION_KEY)
        if (
            current and current.challenge is None
            and (current.chat_id, current.message_id) == (query.message.chat_id, query.message.message_id)
        ):
            return

    await _end_previous_session(context)
    if quiz_mode in GENERATED_MODES and SESSION_KEY in context.user_data:
        return
    review_session = ReviewSession(
        practice=Practice(items=[(card.id, quiz_mode) for card, quiz_mode in items], total=len(items)),
        list_name=word_list.name if word_list else None,
        chat_id=query.message.chat_id,
        message_id=query.message.message_id,
    )
    context.user_data[SESSION_KEY] = review_session

    if quiz_mode in GENERATED_MODES:
        await query.edit_message_text(t("practice.preparing_clues"))
        failure_key = "practice.clues_unavailable"
        try:
            clues = await generate_clues([card.word for card, _ in items], language, quiz_mode)
        except CardGenerationError as error:
            if error.message_key:
                failure_key = error.message_key
            else:
                logger.warning("Could not prepare %s practice (%s)", quiz_mode, type(error).__name__)
            clues = {}
        if context.user_data.get(SESSION_KEY) is not review_session:
            return
        if not clues:
            context.user_data.pop(SESSION_KEY, None)
            await query.edit_message_text(t(failure_key), reply_markup=kb.practice_menu_keyboard(list_id))
            return
        practice = review_session.practice
        practice.clues = clues
        practice.items = [(card.id, mode) for card, mode in items if card.word_id in clues]
        practice.total = len(practice.items)

    html, keyboard = await _next_screen(context, user)
    await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def _end_previous_session(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Only one session at a time: a new /review or practice round replaces the old one."""
    old_session: ReviewSession | None = context.user_data.pop(SESSION_KEY, None)
    if old_session is not None:
        await _remove_keyboard(context, old_session)
        await _clear_voice(context, old_session)


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    action, button_id, arg = kb.parse_callback(query.data)
    review_session: ReviewSession | None = context.user_data.get(SESSION_KEY)

    if action == kb.STOP:
        await query.answer()
        context.user_data.pop(SESSION_KEY, None)
        if review_session is not None:
            await _clear_voice(context, review_session)
        await query.edit_message_text(_summary(review_session, None, stopped=True), parse_mode=ParseMode.HTML)
        return

    if action == kb.MORE:
        await query.answer()
        await _end_previous_session(context)
        user = await _load_user(query.from_user.id)
        # The list, if the finished session was of one
        word_list = None
        if button_id is not None:
            async with SessionLocal() as session:
                word_list = await WordListRepository(session).get(button_id, user.id)
        next_session = ReviewSession(
            list_id=button_id,
            list_name=word_list.name if word_list else None,
            chat_id=query.message.chat_id,
            message_id=query.message.message_id,
        )
        context.user_data[SESSION_KEY] = next_session
        html, keyboard = await _next_screen(context, user)
        await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)
        return

    challenge = review_session.challenge if review_session else None
    if challenge is None or challenge.presentation_id != button_id or not _accepts(challenge, action):
        await query.answer(t("review.card_inactive"))
        return

    if action == kb.HINT and (
        query.message.message_id != review_session.message_id
        or arg != challenge.hints_used + 1
        or arg > len(challenge.hints)
    ):
        await query.answer(t("review.card_inactive"))
        return

    if action in kb.SPELL_ACTIONS and (
        query.message.message_id != review_session.message_id or query.message.chat_id != review_session.chat_id
    ):
        await query.answer(t("review.card_inactive"))
        return

    card_id = challenge.card_id
    await query.answer()
    review_session.message_id = query.message.message_id
    user = await _load_user(query.from_user.id)

    if challenge.drill_solution is not None:
        await _answer_drill(query, context, user, review_session, action, arg)
        return

    if not await _card_exists(user, card_id):
        # The word was deleted (/vocabulary) while its card was on screen
        review_session.challenge = None
        html, keyboard = await _next_screen(context, user, f"<i>{t('review.word_deleted')}</i>")
        await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)
        return

    if action == kb.LISTEN:
        await _listen(context, user, review_session, card_id)
        return

    if action == kb.BAD_HOOK:
        await _reject_hook(query, user, card_id)
        return

    await _clear_voice(context, review_session)

    match action:
        case kb.SPELL_LETTER | kb.SPELL_UNDO | kb.SPELL_CHECK:
            await _spell(query, user, context, review_session, action, arg)
            return

        case kb.HINT:
            if challenge.unhinted_html is None:
                challenge.unhinted_html = query.message.text_html
            pattern = escape(challenge.hints[arg - 1])
            html = f"{challenge.unhinted_html}\n\n{t('review.typing_hint', pattern=pattern)}"
            next_hint = arg + 1 if arg < len(challenge.hints) else None
            keyboard = kb.typing_keyboard(challenge.presentation_id, next_hint=next_hint)
            await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)
            challenge.hints_used = arg
            return

        case kb.SHOW:
            challenge.confidence = Confidence(arg) if arg else None
            html, keyboard = await _flashcard_answer_screen(user, challenge)
            await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)
            challenge.phase = Phase.ANSWER
            return

        case kb.SKIP:
            interval = await _record(user, review_session, challenge.skip_rating)
            result = _result_line(t("review.skipped"), interval)
            html, keyboard = await _next_screen(context, user, result)

        case kb.RATE:
            rating = fsrs.Rating(arg)
            interval = await _record(user, review_session, rating)
            result = _result_line(t(kb.RATING_KEYS[rating]), interval)
            if rating == fsrs.Rating.Again and challenge.confidence == Confidence.SURE:
                # Mistakes made with confidence are the ones most worth a second look
                result += f"\n<i>{t('review.sure_mistake')}</i>"
            html, keyboard = await _next_screen(context, user, result)

        case kb.CHOOSE:
            if arg == challenge.correct_option:
                interval = await _record(user, review_session, fsrs.Rating.Good)
                label = t("verdict.correct")
                if challenge.mode is QuizMode.COLLOCATION:
                    label += f" · {escape(challenge.expected)}"
                result = _result_line(label, interval)
                html, keyboard = await _next_screen(context, user, result)
            else:
                await _record(user, review_session, fsrs.Rating.Again, keep_challenge=True)
                chosen = challenge.options[arg]
                html, keyboard = await _mistake_screen(user, review_session, t("review.you_chose", answer=escape(chosen)))

        case kb.DONT_KNOW:
            await _record(user, review_session, fsrs.Rating.Again, keep_challenge=True)
            html, keyboard = await _mistake_screen(user, review_session, None)

        case kb.NEXT:
            if challenge.phase is Phase.MISTAKE_PENDING:
                await _record(user, review_session, fsrs.Rating.Again)
            review_session.challenge = None
            html, keyboard = await _next_screen(context, user)

        case kb.I_WAS_RIGHT:
            rating = fsrs.Rating.Hard if challenge.hints_used else fsrs.Rating.Good
            interval = await _record(user, review_session, rating)
            result = _result_line(_with_translation(challenge, t("review.counted_correct")), interval)
            html, keyboard = await _next_screen(context, user, result)

        case _:
            return

    await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def _spell(
    query: CallbackQuery,
    user: User,
    context: ContextTypes.DEFAULT_TYPE,
    review_session: ReviewSession,
    action: str,
    index: int | None,
) -> None:
    challenge = review_session.challenge
    puzzle = challenge.spelling
    length = len(challenge.expected)
    if action == kb.SPELL_CHECK:
        if len(puzzle.selected) != length:
            return
        if puzzle.answer == challenge.expected:
            interval = await _record(user, review_session, fsrs.Rating.Good)
            html, keyboard = await _next_screen(context, user, _result_line(t("verdict.correct"), interval))
        else:
            await _record(user, review_session, fsrs.Rating.Again, keep_challenge=True)
            html, keyboard = await _mistake_screen(
                user, review_session, t("review.you_wrote", answer=escape(puzzle.answer)),
            )
    else:
        if action == kb.SPELL_UNDO:
            if not puzzle.selected:
                return
            puzzle.selected.pop()
        else:
            if (
                index is None or not 0 <= index < len(puzzle.letters)
                or index in puzzle.selected or len(puzzle.selected) >= length
            ):
                return
            puzzle.selected.append(index)
        html, keyboard = _spelling_screen(challenge)

    await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)


def _spelling_screen(challenge: Challenge) -> tuple[str, InlineKeyboardMarkup]:
    puzzle = challenge.spelling
    length = len(challenge.expected)
    slots = " ".join(list(puzzle.answer) + ["_"] * (length - len(puzzle.selected)))
    html = f"{challenge.spelling_header}\n\n<b>{escape(slots)}</b>"
    return html, kb.spelling_keyboard(challenge.presentation_id, puzzle.letters, puzzle.selected, length)


async def _answer_drill(
    query: CallbackQuery,
    context: ContextTypes.DEFAULT_TYPE,
    user: User,
    session: ReviewSession,
    action: str,
    option: int | None,
) -> None:
    challenge = session.challenge
    solution = escape(challenge.drill_solution)
    if action == kb.NEXT:
        html, keyboard = await _next_screen(context, user)
    elif action == kb.CHOOSE and option == challenge.correct_option:
        await _record(user, session, fsrs.Rating.Good)
        html, keyboard = await _next_screen(context, user, f"{t('verdict.correct')} · <b>{solution}</b>")
    else:
        await _record(user, session, fsrs.Rating.Again, keep_challenge=True)
        html = t("review.correct_answer", answer=solution)
        keyboard = kb.after_mistake_keyboard(challenge.presentation_id, can_override=False)
    await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Typed answers. Runs before the add-word handler; passes through unless a typed answer is expected."""

    review_session: ReviewSession | None = context.user_data.get(SESSION_KEY)
    challenge = review_session.challenge if review_session else None
    if review_session is not None and review_session.custom_ordinal and challenge is None:
        await _custom_ordinal_input(update, context, review_session)
        raise ApplicationHandlerStop
    if challenge is None or challenge.mode not in TYPED_MODES or challenge.phase is not Phase.QUESTION:
        return

    user = await _load_user(update.effective_user.id)
    language = STUDY_LANGUAGES[user.study_language]
    answer = update.message.text.strip()
    result = grade(answer, challenge.expected, language, lemma=challenge.lemma)

    await _remove_keyboard(context, review_session)
    await _clear_voice(context, review_session)

    if not await _card_exists(user, challenge.card_id):
        review_session.challenge = None
        html, keyboard = await _next_screen(context, user, f"<i>{t('review.word_deleted')}</i>")
        await _send(update.message, review_session, html, keyboard)
        raise ApplicationHandlerStop

    if result.verdict is Verdict.WRONG:
        challenge.phase = Phase.MISTAKE_PENDING
        html, keyboard = await _mistake_screen(user, review_session, t("review.you_wrote", answer=escape(answer)))
    else:
        rating = fsrs.Rating.Hard if challenge.hints_used else result.rating
        interval = await _record(user, review_session, rating)
        line = _with_translation(challenge, _verdict_line(result.verdict, challenge.expected))
        html, keyboard = await _next_screen(context, user, _result_line(line, interval))

    await _send(update.message, review_session, html, keyboard)
    # Handled: don't let the add-word flow treat the answer as a new word
    raise ApplicationHandlerStop


async def _custom_ordinal_input(update: Update, context: ContextTypes.DEFAULT_TYPE, session: ReviewSession) -> None:
    if session.practice is not None:
        await update.message.reply_text(t("practice.preparing_clues"))
        return
    text = update.message.text.strip()
    if not (text.isascii() and text.isdecimal() and len(text) <= MAX_ORDINAL_DIGITS and int(text) > 0):
        await update.message.reply_text(t("practice.ordinal_input", digits=MAX_ORDINAL_DIGITS))
        return

    number = int(text)
    if number > BUILTIN_ORDINAL_LIMIT and settings.card_source != "agent" and not settings.agent_fallback:
        await update.message.reply_text(t("practice.ordinal_requires_ai", limit=BUILTIN_ORDINAL_LIMIT))
        return
    if number > BUILTIN_ORDINAL_LIMIT and not ai_allowed(update.effective_user.id):
        await update.message.reply_text(t("ai.not_allowed"))
        return

    session.practice = Practice(items=[], total=1, drill=[])
    user = await _load_user(update.effective_user.id)
    await _remove_keyboard(context, session)
    if number <= BUILTIN_ORDINAL_LIMIT:
        await _show_custom_ordinal(update.message, context, session, user, number)
    else:
        status = await update.message.reply_text(t("practice.preparing_clues"))
        context.application.create_task(
            _show_custom_ordinal(status, context, session, user, number), update=update,
        )


async def _show_custom_ordinal(
    message: Message, context: ContextTypes.DEFAULT_TYPE, session: ReviewSession, user: User, number: int,
) -> None:
    language = STUDY_LANGUAGES[user.study_language]
    builtin = number <= BUILTIN_ORDINAL_LIMIT
    try:
        question = (
            ordinal_question(language.code, number, _random)
            if builtin else await large_ordinal_question(language, number)
        )
    except CardGenerationError as error:
        if context.user_data.get(SESSION_KEY) is session:
            session.practice = None
            await message.edit_text(t(error.message_key or "practice.ordinal_unavailable"), reply_markup=kb.stop_keyboard())
            session.chat_id, session.message_id = message.chat_id, message.message_id
        return
    if context.user_data.get(SESSION_KEY) is not session:
        return
    session.practice.drill.append(question)
    html, keyboard = await _next_screen(context, user)
    if builtin:
        await _send(message, session, html, keyboard)
    else:
        session.chat_id, session.message_id = message.chat_id, message.message_id
        await message.edit_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)


# Buttons that are valid while a question is on screen, per mode
QUESTION_ACTIONS = {
    QuizMode.FLASHCARD: {kb.SHOW, kb.SKIP},
    QuizMode.MULTIPLE_CHOICE: {kb.CHOOSE, kb.DONT_KNOW},
    QuizMode.FILL_GAP: {kb.DONT_KNOW},
    QuizMode.TYPING: {kb.DONT_KNOW, kb.HINT},
    QuizMode.FORM: {kb.DONT_KNOW},
    QuizMode.DICTATION: {kb.DONT_KNOW},
    QuizMode.COLLOCATION: {kb.CHOOSE, kb.DONT_KNOW},
    QuizMode.DEFINITION: {kb.DONT_KNOW},
    QuizMode.SPELLING: {kb.DONT_KNOW, *kb.SPELL_ACTIONS},
    QuizMode.SPELLING_HARD: {kb.DONT_KNOW, *kb.SPELL_ACTIONS},
}


def _accepts(challenge: Challenge, action: str) -> bool:
    if challenge.drill_solution is not None and challenge.phase is Phase.MISTAKE_RECORDED:
        return action == kb.NEXT
    if challenge.phase is Phase.QUESTION:
        return action in QUESTION_ACTIONS[challenge.mode]
    if challenge.phase is Phase.ANSWER:
        return action in {kb.RATE, kb.LISTEN, kb.BAD_HOOK}
    if challenge.phase is Phase.MISTAKE_PENDING:
        return action in {kb.NEXT, kb.I_WAS_RIGHT, kb.LISTEN, kb.BAD_HOOK}
    return action in {kb.NEXT, kb.LISTEN, kb.BAD_HOOK}


def _result_line(label: str, interval: timedelta | None) -> str:
    """"✅ Correct · next in 3d" for reviews; just the label in practice (no schedule)."""
    if interval is None:
        return f"<i>{label}</i>"
    return f"<i>{label} · {t('review.next_in', interval=scheduler.format_interval(interval))}</i>"


def _with_translation(challenge: Challenge, line: str) -> str:
    """Reveal the translation if the prompt kept it hidden."""
    return f"{line} · {escape(challenge.translation)}" if challenge.translation else line


def _verdict_line(verdict: Verdict, expected: str) -> str:
    answer = f"<b>{escape(expected)}</b>"
    return {
        Verdict.CORRECT: t("verdict.correct"),
        Verdict.ACCENT: t("verdict.accent", answer=answer),
        Verdict.ARTICLE: t("verdict.article", answer=answer),
        Verdict.FORM: t("verdict.form", answer=answer),
        Verdict.TYPO: t("verdict.typo", answer=answer),
    }[verdict]


async def _record(
    user: User,
    review_session: ReviewSession,
    rating: fsrs.Rating,
    keep_challenge: bool = False,
) -> timedelta | None:
    """Apply the rating to the current card and log it; returns the interval until it's due again.

    In practice rounds only the score is kept and None is returned.
    """

    challenge = review_session.challenge
    now = utcnow()
    interval = None

    if review_session.practice is not None:
        review_session.practice.correct += rating != fsrs.Rating.Again
    else:
        async with SessionLocal() as session:
            repo = ReviewRepository(session)
            card = await repo.get(challenge.card_id, user.id)
            interval = scheduler.review(card, rating, now)
            duration_ms = int((now - challenge.shown_at).total_seconds() * 1000)
            await repo.record(card, rating.value, challenge.mode, now, duration_ms, challenge.confidence)

    review_session.reviewed += 1
    review_session.again += rating == fsrs.Rating.Again

    if keep_challenge:
        challenge.phase = Phase.MISTAKE_RECORDED
    else:
        review_session.challenge = None

    return interval


async def _next_screen(
    context: ContextTypes.DEFAULT_TYPE,
    user: User,
    result_line: str | None = None,
) -> tuple[str, InlineKeyboardMarkup | None]:
    """Question for the next card, or the session summary when nothing is left."""

    review_session: ReviewSession = context.user_data[SESSION_KEY]
    language = STUDY_LANGUAGES[user.study_language]
    now = utcnow()
    if review_session.practice is not None:
        if review_session.practice.drill is not None:
            return _next_drill_screen(context, review_session, result_line)
        html, keyboard = await _next_practice_screen(context, user, language, now, result_line)
        if SESSION_KEY in context.user_data and review_session.challenge.mode == QuizMode.DICTATION:
            if not await _send_voice(context, review_session, review_session.challenge.expected, language):
                context.user_data.pop(SESSION_KEY, None)
                lines = [result_line, t("review.no_audio")] if result_line else [t("review.no_audio")]
                return "\n\n".join(lines), kb.practice_menu_keyboard(review_session.list_id)
        return html, keyboard

    word_ids = None
    left_in_session = settings.review_session_size - review_session.reviewed
    async with SessionLocal() as session:
        repo = ReviewRepository(session)
        if review_session.list_id is not None:
            word_ids = await WordListRepository(session).word_ids(review_session.list_id)
        cards, queue = await load_queue(repo, user, language.code, now, word_ids)
        card = None
        while queue.cards and left_in_session > 0 and card is None:
            card = await repo.get(queue.cards[0].id, user.id)
            if card is None:  # removed since the queue was read
                queue.cards.pop(0)

    if word_ids is not None and not word_ids:
        context.user_data.pop(SESSION_KEY, None)
        return t("lists.empty"), None

    if not cards:
        context.user_data.pop(SESSION_KEY, None)
        return t("common.empty_list"), None

    if not queue.cards:
        context.user_data.pop(SESSION_KEY, None)
        html = _summary(review_session, queue.next_available, stopped=False)
        return (f"{result_line}\n\n{html}" if result_line else html), None

    if left_in_session <= 0:
        context.user_data.pop(SESSION_KEY, None)
        # Cards shown early aren't really waiting: they come back on their own in a few minutes
        waiting = 0 if queue.early else len(queue.cards)
        html = _summary(review_session, None, stopped=False, waiting=waiting)
        keyboard = (
            kb.next_batch_keyboard(min(waiting, settings.review_session_size), review_session.list_id)
            if waiting else None
        )
        return (f"{result_line}\n\n{html}" if result_line else html), keyboard

    question, keyboard, challenge = await _question(language, card, user.id, now)
    review_session.challenge = challenge

    lines = []
    if result_line:
        lines.append(result_line)
    if queue.early:
        lines.append(f"<i>{t('review.early')}</i>")
    if lines:
        lines.append("")
    left = min(len(queue.cards), left_in_session)
    lines += [_direction_label(user, card), "", question, "", _progress_line(review_session, t("review.left", count=left))]

    return _question_screen(challenge, lines, keyboard)


def _next_drill_screen(
    context: ContextTypes.DEFAULT_TYPE, session: ReviewSession, result_line: str | None,
) -> tuple[str, InlineKeyboardMarkup | None]:
    practice = session.practice
    lines = [result_line, ""] if result_line else []
    if not practice.drill:
        context.user_data.pop(SESSION_KEY, None)
        keyboard = kb.custom_ordinal_keyboard() if session.custom_ordinal else None
        return "\n".join([*lines, _summary(session, None, stopped=False)]), keyboard

    question = practice.drill.pop(0)
    options = [question.answer, *question.distractors]
    _random.shuffle(options)
    challenge = Challenge(
        card_id=-_random.randrange(1, 2**31), mode=QuizMode.MULTIPLE_CHOICE, shown_at=utcnow(),
        options=options, correct_option=options.index(question.answer), drill_solution=question.solution,
    )
    session.challenge = challenge
    progress = t("review.practice_progress", number=practice.total - len(practice.drill), total=practice.total)
    lines += [t(question.instruction_key), "", f"<b>{escape(question.prompt)}</b>"]
    labels = options
    if any(len(option) > 30 for option in options):
        labels = [str(index) for index in range(1, len(options) + 1)]
        lines += ["", *(f"{label}. {escape(option)}" for label, option in zip(labels, options, strict=True))]
    lines += ["", _progress_line(session, progress)]
    return "\n".join(lines), kb.choice_keyboard(challenge.presentation_id, labels)


async def _next_practice_screen(
    context: ContextTypes.DEFAULT_TYPE,
    user: User,
    language: LanguageProfile,
    now: datetime,
    result_line: str | None,
) -> tuple[str, InlineKeyboardMarkup | None]:

    review_session: ReviewSession = context.user_data[SESSION_KEY]
    practice = review_session.practice
    card = None
    if practice.items:
        async with SessionLocal() as session:
            repo = ReviewRepository(session)
            while practice.items:
                card_id, quiz_mode = practice.items.pop(0)
                card = await repo.get(card_id, user.id)
                if card is not None and card.word.language == language.code:
                    break
                card = None
                practice.total -= 1

    if card is None:
        context.user_data.pop(SESSION_KEY, None)
        html = _summary(review_session, None, stopped=False)
        return (f"{result_line}\n\n{html}" if result_line else html), None

    if quiz_mode in GENERATED_MODES:
        question, keyboard, challenge = _clue_question(card, quiz_mode, practice.clues[card.word_id], now)
    else:
        question, keyboard, challenge = await _question(language, card, user.id, now, forced_mode=quiz_mode)
    review_session.challenge = challenge

    number = practice.total - len(practice.items)
    lines = [result_line, ""] if result_line else []
    label = t(PRACTICE_LABELS[challenge.mode]) if challenge.mode in PRACTICE_LABELS else _direction_label(user, card)
    progress = t("review.practice_progress", number=number, total=practice.total)
    lines += [label, "", question, "", _progress_line(review_session, progress)]
    return _question_screen(challenge, lines, keyboard)


def _question_screen(
    challenge: Challenge, lines: list[str], keyboard: InlineKeyboardMarkup | None,
) -> tuple[str, InlineKeyboardMarkup | None]:
    html = "\n".join(lines)
    if challenge.spelling is not None:
        challenge.spelling_header = html
        return _spelling_screen(challenge)
    return html, keyboard


def _progress_line(review_session: ReviewSession, progress: str) -> str:
    """"12 left", and the list's name when the session is of one."""
    if review_session.list_name:
        progress += f" · 📂 {escape(review_session.list_name)}"
    return f"<i>{progress}</i>"


PRACTICE_LABELS = {
    QuizMode.FORM: "practice.forms",
    QuizMode.DICTATION: "practice.dictation",
    QuizMode.COLLOCATION: "practice.collocation",
    QuizMode.DEFINITION: "practice.definition",
}


def _clue_question(
    card: ReviewCard, mode: QuizMode, clue: Clue, now: datetime,
) -> tuple[str, InlineKeyboardMarkup, Challenge]:
    challenge = Challenge(card_id=card.id, mode=mode, shown_at=now)
    prompt = f"<b>{escape(clue.prompt)}</b>"
    if mode is QuizMode.COLLOCATION:
        challenge.expected = clue.options[0]
        challenge.options = clue.options.copy()
        _random.shuffle(challenge.options)
        challenge.correct_option = challenge.options.index(challenge.expected)
        keyboard = kb.choice_keyboard(challenge.presentation_id, challenge.options)
        return f"{prompt}\n\n{t('question.collocation')}", keyboard, challenge

    challenge.expected = card.word.lemma
    challenge.translation = short_translation(card.word.translation)
    return f"{prompt}\n\n{t('question.definition')}", kb.typing_keyboard(challenge.presentation_id), challenge


async def _question(
    language: LanguageProfile,
    card: ReviewCard,
    user_id: int,
    now: datetime,
    forced_mode: QuizMode | None = None,
) -> tuple[str, InlineKeyboardMarkup | None, Challenge]:
    """Question screen for `card`; the mode follows the schedule unless `forced_mode` (practice)."""

    data = CardData.from_word(card.word)
    recall = card.direction == Direction.RECALL
    pos = f"<i>{t(f'pos.{data.part_of_speech.value}')}</i>"

    example = gap_example(data)
    spelling = spelling_word(data.lemma)

    if forced_mode is None:
        mode = choose_mode(
            card, can_multiple_choice=True, can_fill_gap=example is not None,
            can_spell=spelling is not None,
        )
    elif forced_mode == QuizMode.FILL_GAP and example is None:
        mode = QuizMode.TYPING  # example removed since the round was planned
    else:
        mode = forced_mode
    if mode == QuizMode.MULTIPLE_CHOICE:
        correct = language.headword(data) if recall else short_translation(data.translation)
        async with SessionLocal() as session:
            other_words = await WordRepository(session).distractor_words(user_id, language.code, card.word_id)
        distractors = _distractors(language, other_words, data, correct, recall)
        if len(distractors) < MULTIPLE_CHOICE_OPTIONS - 1:
            mode = QuizMode.TYPING if forced_mode is not None and recall else QuizMode.FLASHCARD
    if mode == QuizMode.FORM and not (forms := language.form_questions(data)):
        mode = QuizMode.TYPING  # forms removed since the round was planned, or since the queue was built
    if mode in SPELLING_MODES and spelling is None:
        mode = QuizMode.TYPING  # the word was edited since the round was planned
    challenge = Challenge(card_id=card.id, mode=mode, shown_at=now)

    match mode:
        case QuizMode.SPELLING | QuizMode.SPELLING_HARD:
            challenge.expected = spelling
            hard = mode is QuizMode.SPELLING_HARD
            challenge.spelling = SpellingPuzzle.build(spelling, language.code, hard, _random)
            prompt = t("question.spelling_hard" if hard else "question.spelling")
            return f"<b>{escape(data.translation)}</b> · {pos}\n\n{prompt}", None, challenge

        case QuizMode.MULTIPLE_CHOICE:
            options = distractors + [correct]
            _random.shuffle(options)
            challenge.options = options
            challenge.correct_option = options.index(correct)

            if recall:
                question = f"<b>{escape(data.translation)}</b> · {pos}\n\n{t('question.which_word')}"
            else:
                question = f"<b>{escape(language.headword(data))}</b> · {pos}\n\n{t('question.what_means')}"
            return question, kb.choice_keyboard(challenge.presentation_id, options), challenge

        case QuizMode.FILL_GAP:
            challenge.expected = example.word_form
            challenge.lemma = data.lemma
            start = example.text.index(example.word_form)
            gapped = (
                escape(example.text[:start]) + "＿＿＿" + escape(example.text[start + len(example.word_form):])
            )
            hint = f"\n     <i>{escape(example.translation)}</i>" if example.translation else ""
            question = (
                f"📝 {gapped}{hint}\n\n"
                f"{t('question.missing', word=escape(short_translation(data.translation)), pos=pos)}\n"
                f"{t('question.type_missing')}"
            )
            return question, kb.typing_keyboard(challenge.presentation_id), challenge

        case QuizMode.FORM:
            form = _random.choice(forms)
            challenge.expected = form.answer
            # The lemma, not the headword: a noun's headword carries the article, which may be the question
            question = (
                f"<b>{escape(data.lemma)}</b> · {escape(short_translation(data.translation))}\n\n"
                f"🧩 {escape(form.label)}?\n"
                f"{t('question.type_it')}"
            )
            return question, kb.typing_keyboard(challenge.presentation_id), challenge

        case QuizMode.DICTATION:
            challenge.expected = data.lemma
            challenge.translation = short_translation(data.translation)
            return t("question.dictation"), kb.typing_keyboard(challenge.presentation_id), challenge

        case QuizMode.TYPING:
            challenge.expected = language.headword(data)
            article, headword = language.split_article(challenge.expected)
            hint = t("question.article_optional") if article else ""
            challenge.hints = _typing_hints(headword)
            name = t(f"language.{language.code}")
            question = f"<b>{escape(data.translation)}</b> · {pos}\n\n{t('question.type_word', language=name, hint=hint)}"
            keyboard = kb.typing_keyboard(challenge.presentation_id, next_hint=1 if challenge.hints else None)
            return question, keyboard, challenge

        case _:
            # "Skip" = "I know it": a word known before it was ever reviewed skips the learning
            # steps (Easy); otherwise it's a normal successful recall (Good)
            challenge.skip_rating = fsrs.Rating.Easy if card.last_review is None else fsrs.Rating.Good
            skip_interval = scheduler.preview(card, now)[challenge.skip_rating]
            keyboard = kb.front_keyboard(challenge.presentation_id, skip_interval)
            front = language.render_front(data, recall=recall)
            return f"{front}\n\n<i>{t('question.do_you_know')}</i>", keyboard, challenge


def _typing_hints(headword: str) -> tuple[str, ...]:
    """Keep word boundaries visible and always leave at least one letter hidden."""
    characters = list(unicode_normalize("NFC", headword))
    letter_positions = [index for index, character in enumerate(characters) if character.isalpha()]
    masked = characters.copy()
    for index in letter_positions:
        masked[index] = "_"
    patterns = []
    for index in letter_positions[:min(2, len(letter_positions) - 1)]:
        masked[index] = characters[index]
        patterns.append(" ".join(masked))
    return tuple(patterns)


def _distractors(
    language: LanguageProfile, words: list[Word], current: CardData, correct: str, recall: bool,
) -> list[str]:
    """Up to 3 wrong options from the learner's other words, same part of speech first."""

    same_pos = [word for word in words if word.part_of_speech == current.part_of_speech]
    other_pos = [word for word in words if word.part_of_speech != current.part_of_speech]
    _random.shuffle(same_pos)
    _random.shuffle(other_pos)

    labels: list[str] = []
    for word in same_pos + other_pos:
        label = language.headword(CardData.from_word_summary(word)) if recall else short_translation(word.translation)
        if label != correct and label not in labels:
            labels.append(label)
        if len(labels) == MULTIPLE_CHOICE_OPTIONS - 1:
            break

    return labels


async def _flashcard_answer_screen(user: User, challenge: Challenge) -> tuple[str, InlineKeyboardMarkup]:
    async with SessionLocal() as session:
        card = await ReviewRepository(session).get(challenge.card_id, user.id)

    html = "\n".join([
        _render_answer(user, card),
        "",
        f"<i>{t('review.how_well')}</i>",
        f"<i>{t('rating.legend')}</i>",
    ])

    listen = audio.available(STUDY_LANGUAGES[user.study_language])
    keyboard = kb.rating_keyboard(
        challenge.presentation_id, scheduler.preview(card, utcnow()),
        listen=listen, hook=bool(card.word.memory_hook),
    )
    return html, keyboard


async def _mistake_screen(
    user: User,
    review_session: ReviewSession,
    detail: str | None,
) -> tuple[str, InlineKeyboardMarkup]:
    """The full card after a wrong answer or "Don't know", so the learner sees what was right."""

    challenge = review_session.challenge

    async with SessionLocal() as session:
        card = await ReviewRepository(session).get(challenge.card_id, user.id)

    lines = [t("review.not_quite") if detail else t("review.here_is_answer")]
    if detail:
        lines.append(detail)
    if challenge.expected:
        lines.append(t("review.correct_answer", answer=escape(challenge.expected)))
    lines += ["", _render_answer(user, card)]

    keyboard = kb.after_mistake_keyboard(
        challenge.presentation_id,
        can_override=challenge.phase is Phase.MISTAKE_PENDING,
        listen=audio.available(STUDY_LANGUAGES[user.study_language]),
        hook=bool(card.word.memory_hook),
    )
    return "\n".join(lines), keyboard


async def _reject_hook(query: CallbackQuery, user: User, card_id: int) -> None:
    """Swap the 🧠 line for a thank-you and drop the 👎; a new hook comes with the word's next review."""

    async with SessionLocal() as session:
        card = await ReviewRepository(session).get(card_id, user.id)
        memory_hooks.reject(card.word)
        await session.commit()

    html = "\n".join(
        f"<i>{t('review.hook_rejected')}</i>" if line.startswith("🧠 ") else line
        for line in query.message.text_html.split("\n")
    )
    keyboard = InlineKeyboardMarkup([
        [button for button in row if button.callback_data != query.data]
        for row in query.message.reply_markup.inline_keyboard
    ])
    await query.edit_message_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)


def _render_answer(user: User, card: ReviewCard) -> str:
    language = STUDY_LANGUAGES[user.study_language]
    recall = card.direction == Direction.RECALL
    return language.render_answer(CardData.from_word(card.word), recall, NATIVE_LANGUAGES[user.native_language])


def _direction_label(user: User, card: ReviewCard) -> str:
    study = STUDY_LANGUAGES[user.study_language].flag
    native = NATIVE_LANGUAGES[user.native_language].flag
    if card.direction == Direction.FORMS:
        return f"{study} {t('practice.forms')}"
    if card.direction == Direction.RECALL:
        return f"{native} → {study}"
    return f"{study} → {native}"


def _summary(
    review_session: ReviewSession | None,
    next_available: datetime | None,
    stopped: bool,
    waiting: int = 0,
) -> str:
    """`waiting`: due words left after a full session."""
    if review_session is not None and review_session.practice is not None:
        return _practice_summary(review_session, stopped)

    reviewed = review_session.reviewed if review_session else 0
    again = review_session.again if review_session else 0

    if reviewed == 0 and not stopped:
        title = t("summary.nothing")
    elif stopped:
        title = t("summary.stopped")
    elif waiting:
        title = t("summary.good_session")
    else:
        title = t("summary.all_done")

    lines = [f"<b>{title}</b>"]
    if reviewed:
        lines.append(t("summary.reviewed", count=reviewed) + (t("summary.again", count=again) if again else ""))
    if next_available is not None:
        lines.append(t("summary.next_card", interval=scheduler.format_interval(next_available - utcnow())))
    if waiting:
        lines.append(t("summary.waiting_one") if waiting == 1 else t("summary.waiting_many", count=waiting))
    if stopped:
        lines.append(t("summary.continue"))

    return "\n".join(lines)


def _practice_summary(review_session: ReviewSession, stopped: bool) -> str:
    practice = review_session.practice
    answered = review_session.reviewed

    title = t("summary.practice_stopped") if stopped else t("summary.practice_done")
    lines = [f"<b>{title}</b>"]
    if answered:
        lines.append(t("summary.correct", correct=practice.correct, total=answered))
    lines.append(t("summary.another_round"))
    return "\n".join(lines)


async def _card_exists(user: User, card_id: int) -> bool:
    async with SessionLocal() as session:
        return await ReviewRepository(session).exists(card_id, user.id)


async def _load_user(telegram_id: int) -> User | None:
    async with SessionLocal() as session:
        return await get_update_user(session, telegram_id)


async def _send(
    message: Message,
    review_session: ReviewSession,
    html: str,
    keyboard: InlineKeyboardMarkup | None,
) -> None:
    sent = await message.reply_text(html, parse_mode=ParseMode.HTML, reply_markup=keyboard)
    review_session.chat_id = sent.chat_id
    review_session.message_id = sent.message_id


async def _listen(
    context: ContextTypes.DEFAULT_TYPE,
    user: User,
    review_session: ReviewSession,
    card_id: int,
) -> None:
    """The word, then its first example, as a voice message below the card."""

    language = STUDY_LANGUAGES[user.study_language]
    async with SessionLocal() as session:
        card = await ReviewRepository(session).get(card_id, user.id)

    data = CardData.from_word(card.word)
    text = language.headword(data)
    if data.examples:
        text += f". {data.examples[0].text}"

    if not await _send_voice(context, review_session, text, language):
        await context.bot.send_message(review_session.chat_id, t("review.no_audio"))


async def _send_voice(
    context: ContextTypes.DEFAULT_TYPE,
    review_session: ReviewSession,
    text: str,
    language: LanguageProfile,
) -> bool:
    """Replaces the session's voice message, if any; False if the audio couldn't be made."""

    await _clear_voice(context, review_session)
    try:
        path = await audio.speech(text, language)
        sent = await context.bot.send_voice(review_session.chat_id, path)
    except (audio.AudioError, TelegramError, OSError) as error:
        logger.warning("Voice message unavailable (%s)", type(error).__name__)
        return False

    review_session.voice_message_id = sent.message_id
    return True


async def _clear_voice(context: ContextTypes.DEFAULT_TYPE, review_session: ReviewSession) -> None:
    if review_session.voice_message_id is None:
        return
    voice_message_id, review_session.voice_message_id = review_session.voice_message_id, None
    try:
        await context.bot.delete_message(review_session.chat_id, voice_message_id)
    except TelegramError:
        # Deleted by hand, or too old to delete
        pass


async def _remove_keyboard(context: ContextTypes.DEFAULT_TYPE, review_session: ReviewSession) -> None:
    if review_session.message_id is None:
        return
    try:
        await context.bot.edit_message_reply_markup(
            review_session.chat_id, review_session.message_id, reply_markup=None,
        )
    except TelegramError:
        # Message deleted or already without buttons
        pass


# Typed answers must be checked before the add-word handler sees the text
TEXT_HANDLER_GROUP = -1

handlers = [
    CommandHandler("review", review_command),
    CommandHandler("practice", practice_command),
    CallbackQueryHandler(on_callback, pattern=f"^{kb.REVIEW_PREFIX}"),
    CallbackQueryHandler(
        on_practice_callback,
        pattern=f"^{kb.PRACTICE_PREFIX}(?:{PracticeMode.COLLOCATION}|{PracticeMode.DEFINITION})(?=:|$)",
        block=False,
    ),
    CallbackQueryHandler(on_practice_callback, pattern=f"^{kb.PRACTICE_PREFIX}"),
]

text_handlers = [
    MessageHandler(filters.TEXT & ~filters.COMMAND, on_text),
]
