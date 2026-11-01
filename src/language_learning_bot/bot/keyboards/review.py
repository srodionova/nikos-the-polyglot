from datetime import timedelta

import fsrs
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from language_learning_bot.models.review import Confidence
from language_learning_bot.services.review.practice import PracticeMode
from language_learning_bot.services.review.scheduler import format_interval

REVIEW_PREFIX = "rev:"
PRACTICE_PREFIX = "prac:"  # + PracticeMode value

SHOW = "show"          # flashcard: reveal the answer; arg: Confidence
SKIP = "skip"          # flashcard: "I know it", rate without revealing the answer
RATE = "rate"          # flashcard: self-grade; arg: rating
CHOOSE = "pick"        # multiple choice; arg: option index
DONT_KNOW = "idk"      # any quiz mode: give up, counts as Again
NEXT = "next"          # after a wrong answer: accept Again and continue
I_WAS_RIGHT = "right"  # after a typed answer graded wrong: count it as Good
LISTEN = "listen"      # on an answer: send the word and example as a voice message
STOP = "stop"
MORE = "more"          # after a full session: start the next batch

# Buttons show only the emoji: four "Good · 10m"-style labels get truncated on Telegram Desktop
RATING_EMOJI = {
    fsrs.Rating.Again: "❌",
    fsrs.Rating.Hard: "😬",
    fsrs.Rating.Good: "🙂",
    fsrs.Rating.Easy: "😎",
}

CONFIDENCE_LABELS = {
    Confidence.SURE: "😎 Sure",
    Confidence.MAYBE: "🤔 Maybe",
    Confidence.NO_IDEA: "🤷 No idea",
}

RATING_LABELS = {
    fsrs.Rating.Again: "❌ Again",
    fsrs.Rating.Hard: "😬 Hard",
    fsrs.Rating.Good: "🙂 Good",
    fsrs.Rating.Easy: "😎 Easy",
}

RATING_LEGEND = "❌ forgot · 😬 hard · 🙂 good · 😎 easy"


def callback(action: str, card_id: int | None = None, arg: int | None = None) -> str:
    parts = [action]
    if card_id is not None:
        parts.append(str(card_id))
    if arg is not None:
        parts.append(str(arg))
    return REVIEW_PREFIX + ":".join(parts)


def parse_callback(data: str) -> tuple[str, int | None, int | None]:
    action, *rest = data.removeprefix(REVIEW_PREFIX).split(":")
    card_id = int(rest[0]) if rest else None
    arg = int(rest[1]) if len(rest) > 1 else None
    return action, card_id, arg


def _stop_row(listen_to: int | None = None) -> list[InlineKeyboardButton]:
    """`listen_to`: a card id, to add a Listen button."""
    row = [InlineKeyboardButton("⏹ Stop", callback_data=callback(STOP))]
    if listen_to is not None:
        row.insert(0, InlineKeyboardButton("🔊 Listen", callback_data=callback(LISTEN, listen_to)))
    return row


def next_batch_keyboard(size: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton(f"▶️ Next {size}", callback_data=callback(MORE))]])


def front_keyboard(card_id: int, skip_interval: timedelta) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(label, callback_data=callback(SHOW, card_id, confidence.value))
            for confidence, label in CONFIDENCE_LABELS.items()
        ],
        [
            InlineKeyboardButton(f"⏭ Skip · {format_interval(skip_interval)}", callback_data=callback(SKIP, card_id)),
            *_stop_row(),
        ],
    ])


def rating_keyboard(
    card_id: int,
    intervals: dict[fsrs.Rating, timedelta],
    *,
    listen: bool = False,
) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                f"{emoji} {format_interval(intervals[rating])}",
                callback_data=callback(RATE, card_id, rating.value),
            )
            for rating, emoji in RATING_EMOJI.items()
        ],
        _stop_row(card_id if listen else None),
    ])


def choice_keyboard(card_id: int, options: list[str]) -> InlineKeyboardMarkup:
    # One option per row: translations can be long
    rows = [
        [InlineKeyboardButton(option, callback_data=callback(CHOOSE, card_id, index))]
        for index, option in enumerate(options)
    ]
    rows.append([
        InlineKeyboardButton("🤷 Don't know", callback_data=callback(DONT_KNOW, card_id)),
        *_stop_row(),
    ])
    return InlineKeyboardMarkup(rows)


def typing_keyboard(card_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("🤷 Don't know", callback_data=callback(DONT_KNOW, card_id)),
        *_stop_row(),
    ]])


def after_mistake_keyboard(card_id: int, *, can_override: bool, listen: bool = False) -> InlineKeyboardMarkup:
    row = [InlineKeyboardButton("▶ Next", callback_data=callback(NEXT, card_id))]
    if can_override:
        row.append(InlineKeyboardButton("✋ I was right", callback_data=callback(I_WAS_RIGHT, card_id)))
    return InlineKeyboardMarkup([row, _stop_row(card_id if listen else None)])


def practice_menu_keyboard() -> InlineKeyboardMarkup:
    def button(label: str, mode: PracticeMode) -> InlineKeyboardButton:
        return InlineKeyboardButton(label, callback_data=PRACTICE_PREFIX + mode.value)

    return InlineKeyboardMarkup([
        [button("🔀 Mixed", PracticeMode.MIXED), button("🔤 Multiple choice", PracticeMode.MULTIPLE_CHOICE)],
        [button("📝 Fill the gap", PracticeMode.FILL_GAP), button("✍️ Typing", PracticeMode.TYPING)],
        [button("🧩 Forms", PracticeMode.FORMS), button("🎧 Dictation", PracticeMode.DICTATION)],
    ])
