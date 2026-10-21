from language_learning_bot.bot.handlers.info import info_text


def test_info_lists_every_command():
    text = info_text(ask_ai=True)

    for command in ["/review", "/practice", "/list", "/stats", "/missing", "/reminders", "/settings"]:
        assert command in text
    assert len(text) < 4096  # Telegram's message limit


def test_ask_ai_is_mentioned_only_when_configured():
    assert "Ask AI" in info_text(ask_ai=True)
    assert "Ask AI" not in info_text(ask_ai=False)
