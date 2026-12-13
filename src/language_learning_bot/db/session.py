from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    create_async_engine,
    async_sessionmaker,
)

from language_learning_bot.config import settings


def _review_local_day(timestamp: str, tz: str) -> str:
    return datetime.fromisoformat(timestamp).replace(tzinfo=UTC).astimezone(ZoneInfo(tz)).date().isoformat()


def _configure_sqlite_connection(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()
    dbapi_connection.create_function("nikos_local_day", 2, _review_local_day, deterministic=True)


def make_engine(database_url: str) -> AsyncEngine:
    engine = create_async_engine(database_url)

    if engine.dialect.name == "sqlite":
        # SQLite ignores foreign keys (and ON DELETE CASCADE) unless enabled per connection
        event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)

    return engine


engine = make_engine(settings.database_url)

SessionLocal = async_sessionmaker(
    engine,
    expire_on_commit=False,
)
