import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from language_learning_bot.db.migrations import upgrade_to_head
from language_learning_bot.db.session import make_engine
from language_learning_bot.repositories.users import UserRepository


@pytest.fixture
def database_url(tmp_path) -> str:
    url = f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"
    # Sync fixture: runs outside the event loop, as upgrade_to_head requires
    upgrade_to_head(url)
    return url


@pytest.fixture
async def engine(database_url):
    engine = make_engine(database_url)
    yield engine
    await engine.dispose()


@pytest.fixture
async def session(engine):
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session


@pytest.fixture
async def user(session):
    return await UserRepository(session).create(
        telegram_id=42,
        username="tester",
        first_name="Test",
    )
