import unicodedata


def normalize(text: str) -> str:
    """Lookup key: lowercase, no accents/diacritics, final sigma folded.

    So "Έγραψα", "εγραψα" and "έγραψα" all find the same entries.
    """
    decomposed = unicodedata.normalize("NFD", text.strip().lower())
    stripped = "".join(char for char in decomposed if not unicodedata.combining(char))
    return unicodedata.normalize("NFC", stripped).replace("ς", "σ")
