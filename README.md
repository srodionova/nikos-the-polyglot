# Language Learning Bot

Telegram bot for memorizing foreign-language words with flashcards and spaced repetition:
Greek (translations in English) and English (translations in Russian). See [PLAN.md](PLAN.md) for the roadmap.

Audio (🔊 Listen, 🎧 Dictation) uses the macOS `say` voices Melina and Daniel; elsewhere it's left out.

To let learners use the bot in another language, copy `src/language_learning_bot/locales/en.json` to
`<language code>.json` and translate it; it then appears in onboarding and `/settings`.

## Setup

1. Create a bot with [@BotFather](https://t.me/BotFather) and copy its token.
2. Create a `.env` file in the project root:

   ```
   BOT_TOKEN=123456:ABC...
   DATABASE_URL=sqlite+aiosqlite:///bot.db

   # Optional (defaults shown)
   CARD_SOURCE=dictionary   # or "agent" to generate cards with Codex
   AGENT_FALLBACK=true      # dictionary mode: offer AI for words the dictionary lacks
   DICTIONARY_DIR=data
   NEW_CARDS_PER_DAY=20     # new cards introduced per day (UTC)
   REVIEW_SESSION_SIZE=50   # answers in one /review session
   BOT_CONCURRENT_UPDATES=4 # maximum Telegram updates processed at once
   HOOK_MODEL=gpt-6-luna  # writes each word's emoji and memory hook
   LEARN_AHEAD_MINUTES=20   # show cards in 1-10 min learning steps early
   CARD_MODEL=gpt-6-luna  # AI card generation, including dictionary fallback
   CARD_EFFORT=low
   CARD_TIMEOUT_SECONDS=120
   ```

   By default cards come from an offline dictionary built from Wiktionary. The bot offers Codex
   for missing words to allowlisted learners. With `CARD_SOURCE=agent`, Codex generates every card.

   The bot looks for `codex` on PATH, then in the ChatGPT app in `/Applications` on macOS. If you
   installed the [Codex CLI](https://learn.chatgpt.com/docs/cli) elsewhere, set `CODEX_EXECUTABLE`
   in `.env` to its absolute path. Sign in with ChatGPT as the same user who runs the bot.
   AI features count toward that account's Codex usage limits.

   For a server using the OpenAI API, keep dictionary mode and configure:

   ```dotenv
   CARD_SOURCE=dictionary
   AGENT_FALLBACK=true
   AI_BACKEND=openai
   OPENAI_API_KEY=your_project_key
   AI_ALLOWED_USER_IDS=123456789,987654321
   AI_DAILY_LIMIT=100
   AI_GLOBAL_DAILY_LIMIT=1000
   AI_CONCURRENCY=2
   ```

   The allowlist takes numeric Telegram user IDs. An empty list denies AI requests on both backends.
   Both backends allow one in-flight request per learner, cap concurrent requests for the
   bot process, and keep 90 days of daily request counts in `ai-usage.db` (override with `AI_USAGE_DB`).
   Quotas reset at midnight UTC. The bot reserves quota before starting a backend request, including requests that later fail.
   Set `AI_ALLOWED_USER_IDS` for Codex too. Optional Codex background jobs require
   `AI_BACKGROUND_USER_ID` set to an allowlisted ID and count toward that learner's quota.
   In API mode, AI runs on demand. Scheduled example lookups can still use the local dictionary data.

3. Build the offline dictionary for each language you want to study:

   ```
   uv run import-dictionary el   # Greek: ~25 MB download, ~15 s
   uv run import-dictionary en   # English: ~550 MB download (English Wiktionary is big), ~1 min
   ```

   Each also downloads a WikDict dictionary (12–20 MB) so words can be added by typing their
   translation (English for Greek, Russian for English), and Tatoeba sentences (up to 45 MB) for
   words without examples. Re-run with `--refresh` to pick up newer data.
   The bot starts with whichever dictionaries are built.

4. Run the bot:

   ```
   uv run language-learning-bot
   ```

Pending database migrations are applied automatically on startup.

## Commands

| Command | |
|---|---|
| *(any word)* | Look up a word in any form and add it to your list; accents are optional and typos are tolerated (closest match) |
| `/review` | Review cards that are due (flashcards, multiple choice, spelling, fill the gap, typing) |
| `/practice` | Practise saved words, time expressions, or ordinal numbers without changing the review schedule. The ordinal round covers 1–31. Choose a specific number up to 1,000 offline, or enter up to 30 digits with Codex enabled. Words that go together and recall from a definition also use Codex. |
| `/bundle <topic>` | Add words for a topic in one go (e.g. `/bundle top 50 slang words`): the AI picks the words, the dictionary adds forms; preview first |
| `/suggest` | Words for a CEFR level you pick (A1–C2), previewed like a bundle |
| `/vocabulary [search]` | Browse, search (🔎 button, any form or translation), edit and delete your words |
| `/stats` | Progress: word stages, due cards, accuracy, streak |
| `/missing` | Words the offline dictionary didn't have, kept to describe later (e.g. with the agent) |
| `/reminders` | Daily reminder time and your time zone |
| `/settings` | Study and translation languages |
| `/info` (or `/help`) | What can this bot do? Features and how reviews work |

## Development

Replay simultaneous dictionary lookups, `/review`, `/vocabulary`, and `/stats` against a temporary
database and a fake Telegram API with `uv run python scripts/benchmark_bot.py --users 4 25 50 100`.
Use an existing Greek dictionary. Pass `--words-per-user`, `--history` (reviews per started word),
and `--telegram-delay-ms` to vary deck size, review history, and simulated Telegram latency.

```
uv run pytest                                          # run tests
uv run alembic revision --autogenerate -m "describe"   # after changing a model
uv run alembic upgrade head                            # apply migrations manually
```

Review autogenerated migrations before committing — Alembic can miss renames.

## Project layout

```
src/language_learning_bot/
├── __init__.py          # main(): logging + start polling
├── config.py            # settings from .env
├── languages/           # supported languages; one module per study language (card schema, prompt, rendering)
├── bot/
│   ├── app.py           # Application setup, handler registration
│   ├── handlers/        # one module per feature (start, add word, review…)
│   └── keyboards/       # inline keyboards
├── db/                  # engine, session, Base, custom types, migration runner
├── migrations/          # Alembic migrations
├── models/              # SQLAlchemy models
├── repositories/        # DB access per model
└── services/
    ├── cards/           # card model + Codex CLI generator
    └── dictionary/      # offline Wiktionary dictionary: importer, SQLite store, generator
```

## Data sources

Dictionary data comes from [Wiktionary](https://en.wiktionary.org/) (CC BY-SA 4.0),
via the machine-readable extracts at [kaikki.org](https://kaikki.org/) (Wiktextract).
Verb forms missing from Wiktionary and broken or missing adjective tables are generated with
[modern-greek-inflexion](https://github.com/PicusZeus/modern-greek-inflexion) (MIT) when the
dictionary is built. English cards combine Russian Wiktionary (Russian meanings and translated examples)
with English Wiktionary (forms, pronunciation, more examples). Words typed as a translation are looked up in
[WikDict](https://www.wikdict.com/)'s English–Greek and Russian–English dictionaries (CC BY-SA, built from
Wiktionary's translation tables). Example sentences come from [Tatoeba](https://tatoeba.org/) (CC BY 2.0 FR).
Levels come from the [KELLY project](https://ssharoff.github.io/kelly/)'s lists. The Greek one (CC BY-NC-SA) has no
direct download: get it from [CLARIN:EL](https://inventory.clarin.gr/lcr/741) and put it in `data/KELLY_EL.xlsx`.
Without it, Greek levels are estimated from the [FrequencyWords](https://github.com/hermitdave/FrequencyWords)
subtitle list (CC BY-SA 4.0).
