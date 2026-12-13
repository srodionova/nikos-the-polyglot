"""Read-only access to a WikDict English -> study language dictionary (https://www.wikdict.com).

WikDict builds bilingual dictionaries from Wiktionary's translation tables. Its
simple_translation table has one row per English word:

    simple_translation(written_rep, trans_list, max_score, rel_importance)
        written_rep: the English word; trans_list: translations, best first, separated by " | "
"""

import re
from pathlib import Path

from language_learning_bot.services.dictionary.readonly import ReadOnlySQLite

# Translations sometimes keep Wiktionary link markup: "[[να είσαι καλά|να 'σαι καλά]]"
_LINK = re.compile(r"\[\[([^|\]]*)(?:\|[^\]]*)?\]\]")
_LEADING_TO = re.compile(r"^to\s+", re.IGNORECASE)


class TranslationIndex:

    def __init__(self, path: Path):
        self._database = ReadOnlySQLite(path)

    def lookup(self, text: str) -> list[str]:
        """Translations of the English `text` ("eat", "to eat"), best first; [] if unknown."""

        english = " ".join(_LEADING_TO.sub("", text.strip()).split())
        # Exact case first ("Greece"), then any case ("greece")
        rows = self._database.fetch_all(
            """
            SELECT trans_list FROM simple_translation
            WHERE written_rep = ? COLLATE NOCASE
            ORDER BY written_rep = ? DESC, max_score DESC
            LIMIT 1
            """,
            (english, english),
        )
        if not rows:
            return []

        words = []
        for translation in rows[0][0].split(" | "):
            word = _LINK.sub(r"\1", translation).strip()
            if word and word not in words:
                words.append(word)
        return words
