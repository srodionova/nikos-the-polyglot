import unicodedata


def normalize(text: str) -> str:
    """Lookup key: lowercase, no accents/diacritics, final sigma folded.

    So "Έγραψα", "εγραψα" and "έγραψα" all find the same entries.
    """
    decomposed = unicodedata.normalize("NFD", text.strip().lower())
    stripped = "".join(char for char in decomposed if not unicodedata.combining(char))
    return unicodedata.normalize("NFC", stripped).replace("ς", "σ")


# Greek letters and digraphs that sound the same, the most common spelling mistakes:
# ω/ο, ι/η/υ/ει/οι/υι, ε/αι, and doubled consonants (θάλασσα / θάλασα)
_SAME_SOUND = [
    # Protect ου (/u/) and αυ/ευ (/av/, /ev/): their υ is not an /i/; restored at the end
    ("ου", "\0"), ("αυ", "\1"), ("ευ", "\2"),
    ("ει", "ι"), ("οι", "ι"), ("υι", "ι"), ("αι", "ε"),
    ("η", "ι"), ("υ", "ι"), ("ω", "ο"),
    *((double, double[0]) for double in ["ββ", "κκ", "λλ", "μμ", "νν", "ππ", "ρρ", "σσ", "ττ", "φφ"]),
    ("\0", "ου"), ("\1", "αυ"), ("\2", "ευ"),
]


def sound_key(text: str) -> str:
    """normalize() plus same-sounding spellings merged: γράφω, γραφο -> "γραφο"."""
    key = normalize(text)
    for spelling, sound in _SAME_SOUND:
        key = key.replace(spelling, sound)
    return key
