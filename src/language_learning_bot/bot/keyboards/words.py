from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from language_learning_bot.i18n import t
from language_learning_bot.languages.base import EditableField
from language_learning_bot.services.stats import Stage

WORDS_PREFIX = "words:"

PAGE = "p"          # arg: page number
OPEN = "o"          # open a word
EDIT = "e"          # field menu
FIELD = "f"         # edit one field; arg: field key
DELETE = "d"        # ask for confirmation
CONFIRM_DELETE = "x"
BACK_TO_WORD = "w"  # cancel edit / delete
BACK_TO_LIST = "b"
SEARCH = "s"        # ask for a word to find
SHOW_ALL = "a"      # leave the search results
FOLDERS = "g"
STAGE = "l"         # arg: learning stage


def callback(action: str, word_id: int | None = None, arg: str | int | None = None) -> str:
    parts = [action]
    if word_id is not None:
        parts.append(str(word_id))
    if arg is not None:
        parts.append(str(arg))
    return WORDS_PREFIX + ":".join(parts)


def parse_callback(data: str) -> tuple[str, int | None, str | None]:
    """(action, word id, extra argument); PAGE and STAGE only carry an argument."""
    action, *rest = data.removeprefix(WORDS_PREFIX).split(":", 2)
    if action in (PAGE, STAGE):
        return action, None, rest[0]
    word_id = int(rest[0]) if rest else None
    return action, word_id, rest[1] if len(rest) > 1 else None


def _search_row(searching: bool) -> list[InlineKeyboardButton]:
    if searching:
        return [
            InlineKeyboardButton(t("button.new_search"), callback_data=callback(SEARCH)),
            InlineKeyboardButton(t("button.show_all"), callback_data=callback(SHOW_ALL)),
        ]
    return [InlineKeyboardButton(t("button.search"), callback_data=callback(SEARCH))]


def folders_keyboard(counts: dict[Stage, int]) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(
        f"{stage.icon} {t(f'words.stage.{stage}')} ({counts.get(stage, 0)})",
        callback_data=callback(STAGE, arg=stage),
    )] for stage in Stage]
    rows.append([
        InlineKeyboardButton(t("button.all_words"), callback_data=callback(SHOW_ALL)),
        *_search_row(searching=False),
    ])
    return InlineKeyboardMarkup(rows)


def list_keyboard(word_ids: list[int], page: int, pages: int, searching: bool = False) -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(str(number), callback_data=callback(OPEN, word_id))
        for number, word_id in enumerate(word_ids, start=1)
    ]
    rows = [buttons[i:i + 5] for i in range(0, len(buttons), 5)]

    navigation = []
    if page > 0:
        navigation.append(InlineKeyboardButton(t("button.previous_page"), callback_data=callback(PAGE, arg=page - 1)))
    if page < pages - 1:
        navigation.append(InlineKeyboardButton(t("button.next_page"), callback_data=callback(PAGE, arg=page + 1)))
    if navigation:
        rows.append(navigation)

    rows.append([
        *_search_row(searching),
        InlineKeyboardButton(t("button.folders"), callback_data=callback(FOLDERS)),
    ])
    return InlineKeyboardMarkup(rows)


def no_results_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([_search_row(searching=True)])


def cancel_search_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton(t("button.back_to_list"), callback_data=callback(BACK_TO_LIST))]])


def word_keyboard(word_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(t("button.edit"), callback_data=callback(EDIT, word_id)),
            InlineKeyboardButton(t("button.delete"), callback_data=callback(DELETE, word_id)),
        ],
        [InlineKeyboardButton(t("button.back_to_list"), callback_data=callback(BACK_TO_LIST))],
    ])


def edit_menu_keyboard(word_id: int, fields: list[EditableField]) -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(t(f"field.{field.key}"), callback_data=callback(FIELD, word_id, field.key))
        for field in fields
    ]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.append([InlineKeyboardButton(t("button.back"), callback_data=callback(BACK_TO_WORD, word_id))])
    return InlineKeyboardMarkup(rows)


def back_to_word_keyboard(word_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(t("button.back"), callback_data=callback(BACK_TO_WORD, word_id))],
    ])


def confirm_delete_keyboard(word_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(t("button.confirm_delete"), callback_data=callback(CONFIRM_DELETE, word_id)),
        InlineKeyboardButton(t("button.cancel"), callback_data=callback(BACK_TO_WORD, word_id)),
    ]])
