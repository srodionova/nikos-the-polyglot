from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from language_learning_bot.i18n import t

REMINDERS_PREFIX = "rem:"

SET_HOUR = "h"         # arg: hour 0-23
OFF = "off"
TIMEZONE_MENU = "tz"
SET_TIMEZONE = "z"     # arg: IANA name
OTHER_TIMEZONE = "other"
BACK = "back"

PRESET_HOURS = [8, 10, 12, 18, 20, 22]

COMMON_TIMEZONES = [
    ("zone.athens", "Europe/Athens"),
    ("zone.moscow", "Europe/Moscow"),
    ("zone.berlin", "Europe/Berlin"),
    ("zone.london", "Europe/London"),
    ("zone.new_york", "America/New_York"),
    ("zone.utc", "UTC"),
]


def callback(action: str, arg: str | int | None = None) -> str:
    return REMINDERS_PREFIX + action + (f":{arg}" if arg is not None else "")


def parse_callback(data: str) -> tuple[str, str | None]:
    action, _, arg = data.removeprefix(REMINDERS_PREFIX).partition(":")
    return action, arg or None


def settings_keyboard(current_hour: int | None) -> InlineKeyboardMarkup:
    def hour_button(hour: int) -> InlineKeyboardButton:
        mark = "✅ " if hour == current_hour else ""
        return InlineKeyboardButton(f"{mark}{hour:02}:00", callback_data=callback(SET_HOUR, hour))

    hours = [hour_button(hour) for hour in PRESET_HOURS]
    off_mark = "✅ " if current_hour is None else ""
    return InlineKeyboardMarkup([
        hours[:3],
        hours[3:],
        [
            InlineKeyboardButton(f"{off_mark}{t('button.off')}", callback_data=callback(OFF)),
            InlineKeyboardButton(t("button.time_zone"), callback_data=callback(TIMEZONE_MENU)),
        ],
    ])


def timezone_keyboard() -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(t(key), callback_data=callback(SET_TIMEZONE, name))
        for key, name in COMMON_TIMEZONES
    ]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.append([
        InlineKeyboardButton(t("button.other_zone"), callback_data=callback(OTHER_TIMEZONE)),
        InlineKeyboardButton(t("button.back"), callback_data=callback(BACK)),
    ])
    return InlineKeyboardMarkup(rows)
