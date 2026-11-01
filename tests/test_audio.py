import shutil

import pytest

from language_learning_bot.config import settings
from language_learning_bot.languages import STUDY_LANGUAGES
from language_learning_bot.services import audio

GREEK = STUDY_LANGUAGES["el"]


@pytest.mark.skipif(shutil.which("say") is None, reason="needs macOS")
async def test_speech_writes_a_file_once(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "dictionary_dir", str(tmp_path))

    first = await audio.speech("-θάλασσα", GREEK)  # a leading dash isn't taken for an option
    assert first.stat().st_size > 0

    first.write_bytes(b"cached")
    assert (await audio.speech("-θάλασσα", GREEK)).read_bytes() == b"cached"


@pytest.mark.skipif(shutil.which("say") is None, reason="needs macOS")
async def test_unknown_voice_is_an_audio_error(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "dictionary_dir", str(tmp_path))
    monkeypatch.setattr(GREEK, "voice", "NoSuchVoice")

    with pytest.raises(audio.AudioError):
        await audio.speech("θάλασσα", GREEK)


def test_no_voice_means_no_audio(monkeypatch):
    monkeypatch.setattr(GREEK, "voice", None)
    assert not audio.available(GREEK)
