"""Helpers shared by the Wiktionary (kaikki.org JSONL) converters of every language."""

NON_HEADWORD_TAGS = {"form-of", "alt-of"}


def is_form_entry(entry: dict) -> bool:
    """True if every sense just points to another word (an inflected or alternative form)."""
    senses = entry.get("senses", [])
    return bool(senses) and all(is_pointer_sense(sense) for sense in senses)


def is_pointer_sense(sense: dict) -> bool:
    return bool(
        NON_HEADWORD_TAGS & set(sense.get("tags", []))
        or sense.get("form_of")
        or sense.get("alt_of")
    )


def bold_form(text: str, offsets: list | None) -> str:
    """The highlighted word of an example: text[start:end] of its first bold span, or ""."""
    if not offsets:
        return ""
    start, end = offsets[0]
    return text[start:end]
