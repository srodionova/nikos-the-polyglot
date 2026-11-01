"""/info (and /help): what the bot can do and how reviews work."""

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import CommandHandler, ContextTypes

from language_learning_bot.bot.handlers.add_word import FALLBACK_KEY
from language_learning_bot.config import settings
from language_learning_bot.db.session import SessionLocal
from language_learning_bot.languages import STUDY_LANGUAGES
from language_learning_bot.languages.base import LanguageProfile
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.services.review.modes import FILL_GAP_FROM_DAYS, TYPING_FROM_DAYS


def info_text(language: LanguageProfile, ask_ai: bool) -> str:
    form, lemma = language.form_example
    translation, word = language.translation_example
    adding = [
        "➕ <b>Adding words</b>",
        f"Send me any word, in any form: <i>{form}</i> finds <b>{lemma}</b>. Small typos are fine. "
        f"You can also type its translation: <i>{translation}</i> → <b>{word}</b>.",
        "You get a card with the translation, grammar (verb tenses and other forms worth learning) and "
        "examples. Check it, edit it if needed, and save.",
        "📦 /bundle adds a whole topic at once, e.g. <i>/bundle top 50 slang words</i>.",
    ]
    if ask_ai:
        adding.append("🧠 The AI gives each word an emoji and a memory hook, shown on the review answer.")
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
        f"{language.name} → translation and translation → {language.name}.",
        "New words start as flashcards, then multiple choice. As you remember a word longer, it gets "
        f"harder: fill it into a sentence (once it sticks for ~{FILL_GAP_FROM_DAYS} days), then type it "
        f"from memory (~{TYPING_FROM_DAYS} days).",
        f"Up to {settings.new_cards_per_day} new words a day; each word's two directions are never asked on the same day.",
        f"A session stops after {settings.review_session_size} words; if more are waiting, tap ▶️ Next for another batch.",
        "",
        "🏋️ <b>Practice</b> · /practice",
        "Quiz yourself on random words in any mode, drill 🧩 Forms (past, plural, article…) or try 🎧 Dictation. "
        "It doesn't change your schedule.",
        "🔊 <b>Listen</b> on an answer plays the word and its example.",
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
    async with SessionLocal() as session:
        user = await UserRepository(session).get_by_telegram_id(update.effective_user.id)
    # Before /start: the first language on offer
    language = STUDY_LANGUAGES[user.study_language] if user else next(iter(STUDY_LANGUAGES.values()))

    ask_ai = context.bot_data.get(FALLBACK_KEY) is not None
    await update.message.reply_text(info_text(language, ask_ai), parse_mode=ParseMode.HTML)


handlers = [
    CommandHandler(["info", "help"], info),
]
