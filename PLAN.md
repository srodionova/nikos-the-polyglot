# Language Learning Bot — Plan

Telegram bot for memorizing foreign-language words. Greek first, other languages later.

## Decisions

| Topic | Decision |
|---|---|
| Card generation | Offline dictionary from English Wiktionary (kaikki.org) by default: free and instant, English translations only. Claude Agent SDK available via `CARD_SOURCE=agent`; both behind the `CardGenerator` interface. Possible later: agent as fallback for missing words / non-English translations / examples. |
| Scheduling | Spaced repetition with FSRS (`fsrs` package), ratings Again / Hard / Good / Easy. |
| Review directions | Both: target → native and native → target, tracked as separate review items. |
| Quiz modes | Flashcard + self-grade, multiple choice, fill the gap, type the answer. Mode picked by card maturity. |
| Translation language | Per user, chosen at `/start`, changeable via `/settings`. |
| Hosting | Long polling on a Mac for now. |

### Quiz modes → FSRS rating

| Mode | Used when | Rating |
|---|---|---|
| Flashcard + self-grade | New cards | User taps Again / Hard / Good / Easy |
| Multiple choice | Early learning | Correct → Good, wrong → Again |
| Fill the gap | Intermediate | Correct → Good, wrong → Again |
| Type the answer | Mature cards | Exact → Good, accent/typo/article/wrong form → Hard, wrong → Again ("I was right" → Good) |

## Greek card templates

Modern Greek has no infinitive; the dictionary form is the 1st person singular present.

- **Verb:** present (γράφω) + aorist (έγραψα) + future (θα γράψω). Translation. Example.
- **Noun:** article + nominative, genitive singular, plural (ο δρόμος, του δρόμου, οι δρόμοι). Translation. Example.
- **Adjective:** masculine / feminine / neuter × singular / plural, nominative + accusative (shown as a table). Translation. Example.

## Milestones

- [x] **1. Cleanup & skeleton** — single package in `src/`, `.env` gitignored, bot startup, `/start` onboarding, `/settings`.
- [x] **2. Data model** — `Word` (lemma, part of speech, translation, examples, forms as JSON), `ReviewCard` (FSRS state per word × direction), `ReviewLog` (answer history). Alembic migrations run on startup.
- [x] **3. Add-word flow** — send any form (or a native-language word) → Agent SDK builds the card → preview with Save / Regenerate / Edit (free-text correction) / Discard → duplicate check by lemma + part of speech.
- [x] **4. Review v1** — `/review` with flashcard mode + FSRS scheduling; rating buttons show the next interval; daily new-card limit; recall direction unlocks the day after recognition; siblings never shown on the same day.
- [x] **5. Review v2** — multiple choice, fill the gap, type the answer; mode picked by FSRS stability and direction (recognition stays multiple choice); forgiving grading (accents/typo/article/form → Hard) with an "I was right" override.
- [x] **5b. Practice** — `/practice`: rounds of 10 random words in a chosen mode (mixed, multiple choice, fill the gap, typing); scored, never touches the schedule.
- [x] **6. Polish** — `/stats` (stages, due counts, accuracy, streak), `/vocabulary` (browse, accent-insensitive search, edit and delete saved words), `/reminders` (daily reminder at a chosen hour, per-user time zone that also defines review days).

## After milestone 6

- [x] **Offline dictionary as the default card source** — English Wiktionary via kaikki.org (`uv run import-dictionary el` → `data/dictionary-el.db`); any inflected form finds its dictionary form; ambiguous forms cycle with "Other meaning". English translations only.
- [x] **Future tense derivation** — for verb pages without a conjugation table, the future is derived from the aorist (>99% correct when it answers; irregular patterns left blank).
- [x] **modern-greek-inflexion (MIT)** — at build time fills missing verb past/future (only for pages without any table, so imperfective-only verbs like ξέρω stay as they are) and repairs broken or missing adjective tables; Latin-letter typos and imperfects mislabeled as "past" are discarded. Verbs with past + future: 3,026 → 3,312.
- [x] **Edit fields** — ✏️ Edit menu (translation, present, past, future) on previews and on saved words (`/vocabulary`).
- [x] **Typo tolerance** — no exact match → closest match by sound (ο/ω, ι/η/υ/ει/οι, ε/αι, double consonants), then 1–2 letter differences (rapidfuzz, ~15 ms).
- [x] **`/missing`** — words the dictionary doesn't have are kept per user; removed once found or described by AI.
- [x] **AI fallback** — "🤖 Ask AI" on every dictionary card and on "not found" replies (with "⏭ Skip"); nothing is sent to the AI until tapped. `AGENT_FALLBACK=false` turns it off; `CARD_SOURCE=agent` uses the AI for everything.
- [x] **UI details** — flashcard rating buttons as emoji + interval (fit on Telegram Desktop); "⏭ Skip" on flashcards (Easy for new words, Good otherwise).
- [x] **Review answer layout** — the back of a review card (and the screen after a mistake) is no longer a dictionary entry: the side to recall comes first, bold on its own 👉 line (a quote block was tried, but Telegram shows those in a smaller font), the stressed letter is underlined, forms fit on one 📚 line, examples follow with their translation. The add-word preview and /vocabulary keep the full dictionary view.
- [x] **Add words in English** — text without Greek letters is looked up in WikDict's English–Greek dictionary (Wiktionary translation tables, downloaded by `import-dictionary`); each Greek translation the offline dictionary has becomes a candidate card, best first. Translations it lacks are offered as "Did you mean" plus 🤖 Ask AI. A home-made reverse index from Greek glosses (ranked by a word-frequency list) was tried first and dropped in favour of the curated dictionary.
- [x] **English for Russian speakers** — second study language. Cards merge Russian Wiktionary (meanings in
  Russian, main one first; translated examples) with English Wiktionary (irregular forms, IPA, English examples):
  English-edition translation tables alone miss even "dog → собака". Russian input finds English words via
  WikDict ru–en. The translation language can't be the studied one. Missing dictionaries no longer stop startup.
- [x] **/bundle <topic>** — "top 50 slang words", "kitchen": the AI picks the words (one call, translation and
  example for the topic's meaning), the offline dictionary adds forms/IPA. The preview message is the checklist:
  ✅/⬜ before every new word (all ticked at first), small number keys underneath to untick and tick, ✅ All /
  ⬜ None, then "➕ Add N" (words already saved are marked ✓ and left out). Word-per-button labels looked
  cluttered, and Telegram's own checklists are for business accounts only. Long lists span several messages,
  all redrawn on a tap; 40 number keys a page. The daily new-card limit spreads the words over days. /suggest
  uses the same checklist.
- [x] **Shorter review sessions** — a /review session stops after 50 answers (`REVIEW_SESSION_SIZE`); if more words are due, the summary offers "▶️ Next N" for another batch.
- [x] **No 💡 notes** — they were mostly "form of word" remarks nobody reads. First dropped from review answers, then no longer made at all: new cards have no 💡 section, and old notes aren't shown.
- [x] **A card that sticks** — the review answer shows an emoji beside the answer and a 🧠 one-line association, then the examples, with forms last so the sentences get read. A background job writes the hooks (20 words a minute, newest first), for old words too, so reviews never wait for the AI and every way of adding a word is covered.
- [x] **Form drills** — /practice gets 🧩 Forms: "γράφω → Past?", "δρόμος → Article?", typed and graded with the usual forgiveness. Regular English forms (worked, dogs) are skipped. Mixed rounds include them too. Practice only: forms have no spaced-repetition schedule of their own.
- [x] **Examples for every word** — a background job gives each word without examples two sentences: from Tatoeba when a short translated sentence uses one of its forms (exact spelling, so homographs rarely slip in), otherwise written by the AI. Runs a minute after a word is saved, so the add preview doesn't show them yet.
- [x] **Audio** — 🔊 Listen on answer cards sends the word and first example as a voice message (M4A from macOS `say`, kept in `data/audio`), deleted on moving on so it doesn't pile up under the session message. A button rather than sending it every time: Telegram doesn't autoplay, and most cards don't need it. /practice gets 🎧 Dictation, not part of Mixed since it needs sound.
- [x] **Search in /vocabulary** — a 🔎 button next to the list, on top of `/vocabulary word`; inflected forms are found too.
- [x] **Leech handling** — a word failed on 3 different days (not 3 times in its first session) gets reworked by a background job: a new memory hook, a very simple example and, if the learner has a look-alike, a 🩹 contrast line. After 3 more failed days it gets another go. /stats counts them.
- [x] **Confidence check** — flashcards swap "Show answer" for 😎 Sure / 🤔 Maybe / 🤷 No idea, which also reveal the answer, so it adds no extra tap. Logged per answer; a confident mistake gets a note, and /stats shows how often "sure" was right. Doesn't affect scheduling.
- [x] **/suggest** — pick a CEFR level, get 15 words you don't have, previewed like a bundle. Both languages use KELLY lists. The Greek one has no direct download (CLARIN:EL), so it's a file in `data/`; without it, Greek levels are estimated from a subtitle frequency list counted per dictionary word and cut into KELLY-sized levels.
- [x] **Instructions in your language** — onboarding and /settings ask for your own language first, then which to study (without your own). The whole bot follows that language, command menu included: English or Russian. Grammar descriptions from Wiktionary ("first-person singular simple past") stay in English, and so do cards' dictionary content. Each language is one file in `locales/`: adding a file adds the language.
- [x] **Translation after dictation** — a right answer in 🎧 Dictation ends with the word's translation, since the mode never shows its meaning.
- [x] **Better memory hooks** — the AI looks for a real shared root or international word first, then a sound-alike of most of the word, and leaves the hook out rather than force a pun. 🧠 👎 on an answer clears a bad hook; the background job writes another that avoids the turned-down ideas, and after 3 the word goes without.
- [x] **Forms in /review** — each word has a third, 🧩 Forms card with its own FSRS schedule, so a forgotten past tense doesn't set back the meaning. It starts once the recall card is in regular review, asks one of the word's forms at random (the same questions as the /practice drill), and has its own daily limit (`NEW_FORMS_PER_DAY`, 10) on top of new words. Words without forms (adverbs, regular English words) never show it. Like the meaning cards, it's never asked the same day as another card of the word. Leech help and word stages (/vocabulary, /stats) only look at the meaning cards.
- [x] **Several words in one message** — one per line, or separated by commas or semicolons (not spaces: "give up" is one entry). Each gets its own preview, as if sent separately, in the order typed; up to 10 per message (the rest are named back to resend). A too-long entry gets the usual hint without stopping the others.
- [x] **Phrases and idioms** — a phrase typed in another form finds its dictionary entry by the dictionary forms of its words (took part → take part, kicked the bucket → kick the bucket), and an article in front is ignored (το σπίτι, a dog). A phrase is never taken for a typo of a single word (πήρα μέρος used to give πειράζω). A phrase the dictionary lacks (most Greek collocations) goes to the AI straight away, without the 🤖 button. Cards say "phrase" or "idiom" instead of "other", and idioms from the AI (typed, /bundle, /suggest) carry their word-for-word meaning (🔍 literally: …, stored as `forms["literal"]`). /suggest has a 🗣 Phrases and idioms button (AI only): pick a level, get 15 set phrases, collocations and idioms in the usual checklist, leaving out the phrases already saved.
- [x] **Word lists (/lists)** — named lists of saved words (tables `word_lists`, `word_list_items`; a word can be in several, deleting a list keeps its words, deleting a word takes it out). Made by hand (➕ New list: a name, then a choice: ✍️ Type words, one per line or comma-separated, looked up like typed words with the AI for what the dictionary lacks, then the usual checklist, words saved already going in too; or 📚 From my words, a checklist of saved words not in the list yet, newest first, 20 a page, with 🔎 search by word or translation that keeps the ticks) or by /bundle, which saves every added topic as a list named after it ("Kitchen (2)" if the name is taken). A list's screen: 🔁 Review (the usual FSRS session over the list's words only; its new words skip the daily limit but still count towards the day's), 🏋️ Practice (the /practice menu for these words), ➕ Add words, ✨ More like this (the AI suggests more on the same topic, as a checklist), 📋 Words with ✂️ Take words out (by number), ✏️ Rename, 🗑 Delete. Sessions of a list show its name next to the progress, and ▶️ Next batch stays in the list.

### Sources checked and rejected

- Ancient Greek dictionary (DjVu scan): different language stage, OCR-only, likely copyrighted.
- `greek-stemmer-pos`: returns bare stems (ΓΡΑΦ), not lemmas or forms; GPL; unmaintained.

### Open ideas

- Words Wiktionary only lists as "variant of …" (μιλώ → μιλάω): reuse the main verb's forms.
- Russian translations: Russian Wiktionary (~13k Greek senses) or the AI.
- `describe-missing` command or /missing button: describe all missing words with the AI in one go.
- Smaller: custom reminder time; shorter flashcard front buttons if truncated; rename "Ask Claude to change…" to "Ask AI to change…"; noun fields (genitive, plural) in the Edit menu.

### Learning techniques to discuss

Proposed after the review-layout work; to be discussed before building. Recommended order: 1–3 first
(they build on data the bot already has and work offline), then 4–5 (use the AI fallback).

1. ~~**Audio**~~: done, see above.
2. ~~**Form drills**~~: done, see above.
3. ~~**Leech handling**~~: done, see above.
4. **Write your own sentence** with a known word; the AI gives a short correction (generation effect).
5. **Short stories**: a weekly 5–8 sentence A2/B1 story from the learner's own words.
6. **Word families**: related/derived words on the card (γράφω → γράμμα, γραφείο, συγγραφέας), from
   Wiktionary's "related terms" in the offline dictionary.
7. **Confusable pairs**: quiz look-alikes side by side (πίνω / πεινάω, παίρνω / πέρνω).
8. Smaller: pictures for concrete nouns.
