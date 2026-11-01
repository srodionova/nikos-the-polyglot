"""Speech for answer cards and dictation, from the macOS `say` voices: free and offline.

M4A is one of the formats Telegram plays as a voice message, and `say` writes it directly.
Files are kept, so the same word is only spoken once.
"""

import asyncio
import hashlib
import shutil
import subprocess
import tempfile
from functools import cache
from pathlib import Path

from language_learning_bot.config import settings
from language_learning_bot.languages.base import LanguageProfile

TIMEOUT_SECONDS = 30


class AudioError(Exception):
    pass


@cache
def _installed_voices() -> frozenset[str]:
    if shutil.which("say") is None:
        return frozenset()
    listing = subprocess.run(["say", "-v", "?"], capture_output=True, text=True).stdout
    # "Melina              el_GR    # Χαίρετε!": names may contain single spaces
    return frozenset(line.split("  ")[0].strip() for line in listing.splitlines())


def available(language: LanguageProfile) -> bool:
    # A voice that isn't installed gets no error from `say`: it reads with the default voice instead
    return language.voice in _installed_voices()


async def speech(text: str, language: LanguageProfile) -> Path:
    """An M4A file of `text` read aloud. Raises AudioError."""

    if not available(language):
        raise AudioError(f"No voice {language.voice!r} on this machine")

    key = hashlib.sha256(f"{language.voice}:{text}".encode()).hexdigest()[:16]
    target = Path(settings.dictionary_dir) / "audio" / f"{language.code}-{key}.m4a"
    if target.exists():
        return target

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as directory:
        # From a file, so text can't be taken for an option
        source = Path(directory) / "text.txt"
        source.write_text(text, encoding="utf-8")
        output = Path(directory) / "speech.m4a"

        process = await asyncio.create_subprocess_exec(
            "say", "-v", language.voice, "-f", str(source), "-o", str(output),
            "--file-format=m4af", "--data-format=aac",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            async with asyncio.timeout(TIMEOUT_SECONDS):
                _, errors = await process.communicate()
        except TimeoutError as error:
            process.kill()
            raise AudioError("say took too long") from error

        if process.returncode != 0:
            raise AudioError(f"say failed: {errors.decode(errors='replace').strip()}")

        shutil.move(output, target)

    return target
