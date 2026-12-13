"""Update-local user data and ordering for stateful Telegram handlers."""

import asyncio
import sys
from collections.abc import Awaitable
from contextvars import ContextVar
from weakref import WeakValueDictionary

from sqlalchemy.ext.asyncio import AsyncSession
from telegram import Update
from telegram.ext import BaseUpdateProcessor, ContextTypes

from language_learning_bot.models.user import User
from language_learning_bot.repositories.users import UserRepository

_update_user: ContextVar[tuple[int, User | None] | None] = ContextVar("update_user", default=None)


def set_update_user(telegram_id: int | None, user: User | None = None) -> None:
    _update_user.set((telegram_id, user) if telegram_id is not None else None)


async def get_update_user(session: AsyncSession, telegram_id: int) -> User | None:
    cached = _update_user.get()
    if cached is not None and cached[0] == telegram_id:
        return cached[1]
    return await UserRepository(session).get_by_telegram_id(telegram_id)


def prepare_in_background(
    update: Update, context: ContextTypes.DEFAULT_TYPE, pending_key: str, preparation: Awaitable[None],
) -> None:
    context.user_data[pending_key] = True

    async def run() -> None:
        try:
            await preparation
        finally:
            context.user_data.pop(pending_key, None)

    context.application.create_task(run(), update=update)


class LearnerUpdateProcessor(BaseUpdateProcessor):
    """Run different learners concurrently while ordering their blocking handlers."""

    def __init__(self, concurrency: int):
        # Telegram takes its semaphore before calling do_process_update. Use our
        # own capacity limit after the learner lock, so waiting consumes no slot.
        super().__init__(sys.maxsize)
        if concurrency < 1:
            raise ValueError("Update concurrency must be positive")
        self._active_updates = asyncio.Semaphore(concurrency)
        self._locks: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()

    async def initialize(self) -> None:
        pass

    async def shutdown(self) -> None:
        pass

    async def do_process_update(self, update: object, coroutine: Awaitable[object]) -> None:
        user = update.effective_user if isinstance(update, Update) else None
        if user is None:
            async with self._active_updates:
                await coroutine
            return
        lock = self._locks.get(user.id)
        if lock is None:
            lock = self._locks[user.id] = asyncio.Lock()
        async with lock, self._active_updates:
            await coroutine
