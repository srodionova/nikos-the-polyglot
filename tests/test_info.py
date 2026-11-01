import pytest

from language_learning_bot.bot.handlers.info import info_text
from language_learning_bot.languages import STUDY_LANGUAGES

GREEK = STUDY_LANGUAGES["el"]


@pytest.mark.parametrize("code", sorted(STUDY_LANGUAGES))
def test_info_lists_every_command(code):
    text = info_text(STUDY_LANGUAGES[code], ask_ai=True)

    for command in ["/bundle", "/review", "/practice", "/list", "/stats", "/missing", "/reminders", "/settings"]:
        assert command in text
    assert len(text) < 4096  # Telegram's message limit


def test_ask_ai_is_mentioned_only_when_configured():
    assert "Ask AI" in info_text(GREEK, ask_ai=True)
    assert "Ask AI" not in info_text(GREEK, ask_ai=False)
