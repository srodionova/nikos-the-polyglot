"""/info (and /help): what the bot can do and how reviews work."""

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import CommandHandler, ContextTypes

from language_learning_bot.bot.handlers.add_word import FALLBACK_KEY
from language_learning_bot.config import settings
from language_learning_bot.services.review.modes import FILL_GAP_FROM_DAYS, TYPING_FROM_DAYS


def info_text(ask_ai: bool) -> str:
    adding = [
        "➕ <b>Adding words</b>",
        "Send me any word, in any form: <i>έγραψα</i> finds <b>γράφω</b>. "
        "Accents and small typos are fine. You can also type it in English: <i>sea</i> → <b>θάλασσα</b>.",
        "You get a card with the translation, grammar (verb tenses, noun article, adjective forms) and "
        "examples. Check it, edit it if needed, and save.",
    ]
    if ask_ai:
        adding.append(
            "🤖 <b>Ask AI</b> describes a word the dictionary doesn't have, or gets a better card "
            "when the dictionary picks the wrong word."
        )

    return "\n".join([
        "📖 <b>What can this bot do?</b>",
        "",
        *adding,
        "",
        "🔁 <b>Reviewing</b> · /review",
        "Words come back just before you'd forget them (spaced repetition), in both directions: "
        "Greek → translation and translation → Greek.",
        "New words start as flashcards, then multiple choice. As you remember a word longer, it gets "
        f"harder: fill it into a sentence (once it sticks for ~{FILL_GAP_FROM_DAYS} days), then type it "
        f"from memory (~{TYPING_FROM_DAYS} days).",
        f"Up to {settings.new_cards_per_day} new words a day; each word's two directions are never asked on the same day.",
        "",
        "🏋️ <b>Practice</b> · /practice",
        "Quiz yourself on random words in any mode, as often as you like. It doesn't change your schedule.",
        "",
        "🗂 <b>Your words</b>",
        "/list — browse, search, edit and delete",
        "/stats — progress, accuracy and streak",
        "/missing — words the dictionary didn't have",
        "",
        "⚙️ <b>Settings</b>",
        "/reminders — a daily reminder when words are due",
        "/settings — study and translation languages",
    ])


async def info(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    ask_ai = context.bot_data.get(FALLBACK_KEY) is not None
    await update.message.reply_text(info_text(ask_ai), parse_mode=ParseMode.HTML)


handlers = [
    CommandHandler(["info", "help"], info),
]
