from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from language_learning_bot.db.base import Base
import language_learning_bot.models  # noqa: F401


async def test_migrations_match_models(engine):
    """Fails if a model changed without a matching migration."""

    def diff(connection):
        context = MigrationContext.configure(connection)
        return compare_metadata(context, Base.metadata)

    async with engine.connect() as connection:
        assert await connection.run_sync(diff) == []
