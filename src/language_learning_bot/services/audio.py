"""Speech for answer cards and dictation, from the macOS `say` voices: free and offline.

Encode the PCM from `say` as MP3 for Telegram and cache it for subsequent plays.
"""

import asyncio
import hashlib
import shutil
import subprocess
import tempfile
import wave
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
    """An MP3 file of `text` read aloud. Raises AudioError."""

    if not available(language):
        raise AudioError(f"No voice {language.voice!r} on this machine")

    key = hashlib.sha256(f"{language.voice}:{text}".encode()).hexdigest()[:16]
    target = Path(settings.dictionary_dir) / "audio" / f"{language.code}-{key}.mp3"
    if target.exists():
        return target

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        # From a file, so text can't be taken for an option
        source = Path(directory) / "text.txt"
        source.write_text(text, encoding="utf-8")
        pcm = Path(directory) / "speech.wav"
        output = Path(directory) / "speech.mp3"

        process = await asyncio.create_subprocess_exec(
            "say", "-v", language.voice, "-f", str(source), "-o", str(pcm),
            "--file-format=WAVE", "--data-format=LEI16",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            async with asyncio.timeout(TIMEOUT_SECONDS):
                _, errors = await process.communicate()
        except (TimeoutError, asyncio.CancelledError) as error:
            if process.returncode is None:
                process.kill()
                await process.wait()
            if isinstance(error, asyncio.CancelledError):
                raise
            raise AudioError("say took too long") from error

        if process.returncode != 0:
            raise AudioError(f"say failed: {errors.decode(errors='replace').strip()}")

        await asyncio.to_thread(_encode_mp3, pcm, output)
        output.replace(target)

    return target

def _encode_mp3(pcm: Path, output: Path) -> None:
    try:
        # The encoder is installed on macOS, where `say` is available.
        import lameenc

        with wave.open(str(pcm), "rb") as source:
            encoder = lameenc.Encoder()
            encoder.set_bit_rate(64)
            encoder.set_in_sample_rate(source.getframerate())
            encoder.set_channels(source.getnchannels())
            encoder.set_quality(3)
            encoded = encoder.encode(source.readframes(source.getnframes()))
        output.write_bytes(encoded + encoder.flush())
    except (ImportError, OSError, RuntimeError, EOFError, ValueError, wave.Error) as error:
        raise AudioError("Could not encode the speech as MP3") from error
