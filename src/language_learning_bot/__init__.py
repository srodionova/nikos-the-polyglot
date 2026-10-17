import logging


def main() -> None:
    from language_learning_bot.bot.app import build_application
    from language_learning_bot.db.migrations import upgrade_to_head

    logging.basicConfig(
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        level=logging.INFO,
    )
    # httpx logs every polling request at INFO level
    logging.getLogger("httpx").setLevel(logging.WARNING)

    upgrade_to_head()

    build_application().run_polling()
