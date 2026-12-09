import pytest

from language_learning_bot.bot.handlers.info import info_text
from language_learning_bot.languages import STUDY_LANGUAGES

GREEK = STUDY_LANGUAGES["el"]


@pytest.mark.parametrize("code", sorted(STUDY_LANGUAGES))
@pytest.mark.parametrize("ui", ["en", "ru"])
def test_info_lists_every_command(code, ui):
    text = info_text(STUDY_LANGUAGES[code], ask_ai=True, ui=ui)

    for command in ["/bundle", "/suggest", "/review", "/practice", "/vocabulary", "/stats", "/missing", "/reminders", "/settings"]:
        assert command in text
    assert len(text) < 4096  # Telegram's message limit


def test_ask_ai_is_mentioned_only_when_configured():
    assert "Ask AI" in info_text(GREEK, ask_ai=True)
    assert "Ask AI" not in info_text(GREEK, ask_ai=False)


def test_info_is_in_the_learners_language():
    english = STUDY_LANGUAGES["en"]

    text = info_text(english, ask_ai=False, ui="ru")

    assert "Что умеет этот бот?" in text
    assert "<i>went</i> найдёт <b>go</b>" in text
    assert "Английский → перевод" in text
    assert "What can this bot do?" in info_text(GREEK, ask_ai=False)
