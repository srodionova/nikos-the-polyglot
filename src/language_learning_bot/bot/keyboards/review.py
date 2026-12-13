from datetime import timedelta

import fsrs
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from language_learning_bot.i18n import t
from language_learning_bot.models.review import Confidence
from language_learning_bot.services.review.practice import PracticeMode
from language_learning_bot.services.review.scheduler import format_interval

REVIEW_PREFIX = "rev:"
PRACTICE_PREFIX = "prac:"  # + PracticeMode value, then ":" + list id for a list's words

SHOW = "show"          # flashcard: reveal the answer; arg: Confidence
SKIP = "skip"          # flashcard: "I know it", rate without revealing the answer
RATE = "rate"          # flashcard: self-grade; arg: rating
CHOOSE = "pick"        # multiple choice; arg: option index
DONT_KNOW = "idk"      # any quiz mode: give up, counts as Again
HINT = "hint"          # typing: reveal the next letter; arg: hint number
SPELL_LETTER = "letter"
SPELL_UNDO = "undo"
SPELL_CHECK = "check"
SPELL_ACTIONS = {SPELL_LETTER, SPELL_UNDO, SPELL_CHECK}
STRIKETHROUGH = "\u0336"
NEXT = "next"          # after a wrong answer: accept Again and continue
I_WAS_RIGHT = "right"  # after a typed answer graded wrong: count it as Good
LISTEN = "listen"      # on an answer: send the word and example as a voice message
BAD_HOOK = "hook"      # on an answer: the memory hook doesn't help, write another
STOP = "stop"
MORE = "more"          # after a full session: start the next batch; card id slot: the list id, if any

# Buttons show only the emoji: four "Good · 10m"-style labels get truncated on Telegram Desktop
RATING_EMOJI = {
    fsrs.Rating.Again: "❌",
    fsrs.Rating.Hard: "😬",
    fsrs.Rating.Good: "🙂",
    fsrs.Rating.Easy: "😎",
}

CONFIDENCE_KEYS = {
    Confidence.SURE: "confidence.sure",
    Confidence.MAYBE: "confidence.maybe",
    Confidence.NO_IDEA: "confidence.no_idea",
}

RATING_KEYS = {
    fsrs.Rating.Again: "rating.again",
    fsrs.Rating.Hard: "rating.hard",
    fsrs.Rating.Good: "rating.good",
    fsrs.Rating.Easy: "rating.easy",
}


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


def _stop_row(listen_to: int | None = None, hook_of: int | None = None) -> list[InlineKeyboardButton]:
    """`listen_to`: a card id, to add a Listen button; `hook_of`: a card id, to add a 👎 for its memory hook."""
    row = []
    if listen_to is not None:
        row.append(InlineKeyboardButton(t("button.listen"), callback_data=callback(LISTEN, listen_to)))
    if hook_of is not None:
        row.append(InlineKeyboardButton(t("button.bad_hook"), callback_data=callback(BAD_HOOK, hook_of)))
    row.append(InlineKeyboardButton(t("button.stop"), callback_data=callback(STOP)))
    return row


def next_batch_keyboard(size: int, list_id: int | None = None) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(t("button.next_batch", size=size), callback_data=callback(MORE, list_id))],
    ])


def front_keyboard(presentation_id: int, skip_interval: timedelta) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(t(key), callback_data=callback(SHOW, presentation_id, confidence.value))
            for confidence, key in CONFIDENCE_KEYS.items()
        ],
        [
            InlineKeyboardButton(
                t("button.skip_interval", interval=format_interval(skip_interval)),
                callback_data=callback(SKIP, presentation_id),
            ),
            *_stop_row(),
        ],
    ])


def rating_keyboard(
    presentation_id: int,
    intervals: dict[fsrs.Rating, timedelta],
    *,
    listen: bool = False,
    hook: bool = False,
) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                f"{emoji} {format_interval(intervals[rating])}",
                callback_data=callback(RATE, presentation_id, rating.value),
            )
            for rating, emoji in RATING_EMOJI.items()
        ],
        _stop_row(presentation_id if listen else None, presentation_id if hook else None),
    ])


def choice_keyboard(presentation_id: int, options: list[str]) -> InlineKeyboardMarkup:
    # One option per row: translations can be long
    rows = [
        [InlineKeyboardButton(option, callback_data=callback(CHOOSE, presentation_id, index))]
        for index, option in enumerate(options)
    ]
    rows.append([
        InlineKeyboardButton(t("button.dont_know"), callback_data=callback(DONT_KNOW, presentation_id)),
        *_stop_row(),
    ])
    return InlineKeyboardMarkup(rows)


def typing_keyboard(presentation_id: int, next_hint: int | None = None) -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(t("button.dont_know"), callback_data=callback(DONT_KNOW, presentation_id)),
        *_stop_row(),
    ]
    if next_hint is not None:
        key = "button.hint" if next_hint == 1 else "button.more_hint"
        buttons.insert(0, InlineKeyboardButton(t(key), callback_data=callback(HINT, presentation_id, next_hint)))
    return InlineKeyboardMarkup([buttons])


def spelling_keyboard(presentation_id: int, letters: list[str], selected: list[int], length: int) -> InlineKeyboardMarkup:
    full = len(selected) == length
    tiles = [
        InlineKeyboardButton(
            f"{letter}{STRIKETHROUGH}" if index in selected else letter,
            callback_data=callback(SPELL_LETTER, presentation_id, index),
            style=None if full or index in selected else "primary",
        )
        for index, letter in enumerate(letters)
    ]
    rows = [tiles[index:index + 6] for index in range(0, len(tiles), 6)]
    controls = []
    if selected:
        controls.append(InlineKeyboardButton(t("button.spell_undo"), callback_data=callback(SPELL_UNDO, presentation_id)))
    if full:
        controls.append(InlineKeyboardButton(t("button.spell_check"), callback_data=callback(SPELL_CHECK, presentation_id)))
    if controls:
        rows.append(controls)
    rows.append([
        InlineKeyboardButton(t("button.dont_know"), callback_data=callback(DONT_KNOW, presentation_id)),
        *_stop_row(),
    ])
    return InlineKeyboardMarkup(rows)


def after_mistake_keyboard(
    presentation_id: int,
    *,
    can_override: bool,
    listen: bool = False,
    hook: bool = False,
) -> InlineKeyboardMarkup:
    row = [InlineKeyboardButton(t("button.next"), callback_data=callback(NEXT, presentation_id))]
    if can_override:
        row.append(InlineKeyboardButton(t("button.i_was_right"), callback_data=callback(I_WAS_RIGHT, presentation_id)))
    return InlineKeyboardMarkup([row, _stop_row(presentation_id if listen else None, presentation_id if hook else None)])


def practice_menu_keyboard(list_id: int | None = None, *, has_words: bool = True) -> InlineKeyboardMarkup:
    """`list_id`: practice only the words of that list."""

    def button(key: str, mode: PracticeMode) -> InlineKeyboardButton:
        data = PRACTICE_PREFIX + mode.value + ("" if list_id is None else f":{list_id}")
        return InlineKeyboardButton(t(key), callback_data=data)

    rows = [
        [button("practice.mixed", PracticeMode.MIXED), button("practice.mc", PracticeMode.MULTIPLE_CHOICE)],
        [button("practice.gap", PracticeMode.FILL_GAP), button("practice.typing", PracticeMode.TYPING)],
        [button("practice.forms", PracticeMode.FORMS), button("practice.dictation", PracticeMode.DICTATION)],
        [button("practice.spelling", PracticeMode.SPELLING), button("practice.spelling_hard", PracticeMode.SPELLING_HARD)],
        [button("practice.collocation", PracticeMode.COLLOCATION)],
        [button("practice.definition", PracticeMode.DEFINITION)],
    ] if has_words else []
    if list_id is None:
        rows.append([button("practice.time", PracticeMode.TIME), button("practice.ordinals", PracticeMode.ORDINALS)])
        rows.append([button("practice.custom_ordinal", PracticeMode.CUSTOM_ORDINAL)])
    return InlineKeyboardMarkup(rows)


def custom_ordinal_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(t("practice.custom_ordinal"), callback_data=PRACTICE_PREFIX + PracticeMode.CUSTOM_ORDINAL),
    ]])


def stop_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([_stop_row()])


def parse_practice_callback(data: str) -> tuple[PracticeMode, int | None]:
    """"prac:mc" -> (MULTIPLE_CHOICE, None); "prac:mc:7" -> (MULTIPLE_CHOICE, 7)."""
    mode, _, list_id = data.removeprefix(PRACTICE_PREFIX).partition(":")
    return PracticeMode(mode), int(list_id) if list_id else None
