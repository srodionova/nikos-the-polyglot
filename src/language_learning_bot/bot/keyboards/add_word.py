from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from language_learning_bot.languages.base import EditableField

ADD_PREFIX = "add:"

SAVE = "save"
NEXT_MEANING = "next"
REGENERATE = "regen"
EDIT = "edit"            # open the "what to edit" menu
EDIT_FIELD = "field"     # edit one field; arg: field key
EDIT_FEEDBACK = "ask"    # describe a change for the generator (agent mode)
DISCARD = "discard"
CANCEL_EDIT = "keep"


def callback(action: str, draft_id: str, arg: str | None = None) -> str:
    data = f"{ADD_PREFIX}{action}:{draft_id}"
    return f"{data}:{arg}" if arg else data


def parse_callback(data: str) -> tuple[str, str, str | None]:
    action, draft_id, *rest = data.removeprefix(ADD_PREFIX).split(":", 2)
    return action, draft_id, rest[0] if rest else None


def preview_keyboard(
    draft_id: str,
    *,
    position: int,
    total: int,
    can_save: bool,
    can_regenerate: bool,
) -> InlineKeyboardMarkup | None:
    """Buttons under a card preview. `position`/`total`: which of several meanings is shown."""

    rows = []

    if can_save:
        top = [InlineKeyboardButton("✅ Save", callback_data=callback(SAVE, draft_id))]
        if can_regenerate:
            top.append(InlineKeyboardButton("🔄 Regenerate", callback_data=callback(REGENERATE, draft_id)))
        rows.append(top)

    if total > 1:
        rows.append([InlineKeyboardButton(
            f"🔀 Other meaning ({position + 1}/{total})",
            callback_data=callback(NEXT_MEANING, draft_id),
        )])

    if can_save:
        rows.append([
            InlineKeyboardButton("✏️ Edit", callback_data=callback(EDIT, draft_id)),
            InlineKeyboardButton("🗑 Discard", callback_data=callback(DISCARD, draft_id)),
        ])

    return InlineKeyboardMarkup(rows) if rows else None


def edit_menu_keyboard(
    draft_id: str,
    fields: list[EditableField],
    *,
    can_describe_change: bool,
) -> InlineKeyboardMarkup:

    buttons = [
        InlineKeyboardButton(field.label, callback_data=callback(EDIT_FIELD, draft_id, field.key))
        for field in fields
    ]
    # Two fields per row
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]

    if can_describe_change:
        rows.append([InlineKeyboardButton("💬 Ask Claude to change…", callback_data=callback(EDIT_FEEDBACK, draft_id))])

    rows.append([InlineKeyboardButton("↩️ Back to card", callback_data=callback(CANCEL_EDIT, draft_id))])
    return InlineKeyboardMarkup(rows)


def cancel_edit_keyboard(draft_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("↩️ Back to card", callback_data=callback(CANCEL_EDIT, draft_id))],
    ])
