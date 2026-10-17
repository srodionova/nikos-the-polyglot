from pathlib import Path

from alembic import command
from alembic.config import Config

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"


def upgrade_to_head(database_url: str | None = None) -> None:
    """Apply all pending migrations.

    Must be called outside a running event loop: the async env.py uses asyncio.run().
    """

    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))

    if database_url:
        config.set_main_option("sqlalchemy.url", database_url)

    command.upgrade(config, "head")
