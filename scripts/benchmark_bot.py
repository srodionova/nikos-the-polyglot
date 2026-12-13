"""Replay herds of synthetic learners through the real Telegram handlers.

Run from the bot checkout. This uses a fresh SQLite database and fake Telegram
requests, so it never polls Telegram or touches real learners' data.
"""

import argparse
import asyncio
import json
import os
import statistics
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from telegram import Update
from telegram.request import BaseRequest


class TelegramStub(BaseRequest):
    def __init__(self, delay: float):
        self.pending = {}
        self.message_id = 1000
        self.delay = delay

    @property
    def read_timeout(self):
        return None

    async def initialize(self):
        pass

    async def shutdown(self):
        pass

    async def do_request(self, url, method, request_data=None, **kwargs):
        if self.delay:
            await asyncio.sleep(self.delay)
        action = url.rsplit("/", 1)[-1].lower()
        payload = request_data.parameters if request_data else {}
        result = True
        if action == "getme":
            result = {"id": 123, "is_bot": True, "first_name": "Benchmark", "username": "benchmark_bot"}
        elif action in {"sendmessage", "editmessagetext"}:
            self.message_id += 1
            chat_id = int(payload["chat_id"])
            result = {
                "message_id": self.message_id, "date": int(time.time()),
                "chat": {"id": chat_id, "type": "private"}, "text": payload["text"],
            }
            if chat_id in self.pending:
                complete_on, future = self.pending[chat_id]
                if action == complete_on and not future.done():
                    future.set_result(payload["text"])
        return 200, json.dumps({"ok": True, "result": result}).encode()


async def replay(sizes, words_per_user, history, delay):
    import fsrs
    from sqlalchemy import insert

    from language_learning_bot.bot.app import Application, build_application
    from language_learning_bot.db.session import SessionLocal, engine
    from language_learning_bot.models.review import Direction, QuizMode, ReviewCard, ReviewLog
    from language_learning_bot.models.user import User
    from language_learning_bot.models.word import PartOfSpeech, Word

    now = datetime.now(UTC)
    history_cards = []
    async with SessionLocal() as db:
        for chat in range(10_000, 10_000 + max(sizes)):
            user = User(id=chat, telegram_id=chat, first_name="Benchmark", study_language="el", native_language="en")
            db.add(user)
            for index in range(words_per_user):
                cards = [ReviewCard(direction=direction) for direction in Direction]
                if history and index % 2 == 0:
                    card = cards[0]
                    card.last_review = now - timedelta(days=2)
                    card.due = now - timedelta(minutes=5) if index % 4 == 0 else now + timedelta(days=2)
                    card.state = fsrs.State.Review.value
                    card.step = None
                    card.stability = 4.0
                    card.difficulty = 5.0
                    history_cards.append(card)
                db.add(Word(
                    user_id=chat, language="el", native_language="en", lemma=f"word{index}",
                    part_of_speech=PartOfSpeech.OTHER, translation=f"meaning of word {index}",
                    review_cards=cards,
                ))
        if history_cards:
            await db.flush()
            await db.execute(insert(ReviewLog), [
                {
                    "review_card_id": card.id, "rating": fsrs.Rating.Good.value, "mode": QuizMode.FLASHCARD,
                    "reviewed_at": now - timedelta(days=day + 2),
                }
                for card in history_cards for day in range(history)
            ])
        await db.commit()

    stub = TelegramStub(delay)
    builder = Application.builder().request(stub).get_updates_request(stub)
    with patch.object(Application, "builder", return_value=builder):
        app = build_application()
    await app.initialize()
    # Use the real update queue, including block=False handlers.
    # Drop the job queue here so timing is independent of scheduled reminders.
    app.job_queue.scheduler.remove_all_jobs()
    await app.start()

    async def send(chat, text, complete_on):
        future = asyncio.get_running_loop().create_future()
        stub.pending[chat] = (complete_on, future)
        message = {
            "message_id": chat, "date": int(time.time()), "text": text,
            "chat": {"id": chat, "type": "private"},
            "from": {"id": chat, "first_name": "Benchmark", "is_bot": False},
        }
        if text.startswith("/"):
            message["entities"] = [{"type": "bot_command", "offset": 0, "length": len(text)}]
        start = time.perf_counter()
        await app.update_queue.put(Update.de_json({"update_id": chat, "message": message}, app.bot))
        try:
            result = await asyncio.wait_for(future, timeout=30)
            return (time.perf_counter() - start) * 1000, result
        except TimeoutError:
            return None, None
        finally:
            stub.pending.pop(chat, None)

    cases = (
        ("lookup", "γράφω", "editmessagetext", "γράφω"),
        ("review", "/review", "sendmessage", "word"),
        ("stats", "/stats", "sendmessage", str(words_per_user)),
        ("vocabulary", "/vocabulary", "sendmessage", "Your words"),
    )
    try:
        for size in sizes:
            for label, text, endpoint, expected in cases:
                results = await asyncio.gather(*(send(chat, text, endpoint) for chat in range(10_000, 10_000 + size)))
                times = sorted(latency for latency, result in results if result and expected in result)
                print(json.dumps({
                    "scenario": label, "simultaneous_users": size, "passed": len(times), "failed": size - len(times),
                    "timed_out": sum(result is None for _, result in results),
                    "p50_ms": round(statistics.median(times)) if times else None,
                    "p95_ms": round(times[(95 * len(times) + 99) // 100 - 1]) if times else None,
                    "max_ms": round(times[-1]) if times else None,
                }), flush=True)
                await app.update_queue.join()
    finally:
        await app.stop()
        await app.shutdown()
        await engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--users", nargs="+", type=int, default=[4, 10, 25, 50])
    parser.add_argument("--dictionary-dir", type=Path, default=Path("data"))
    parser.add_argument("--words-per-user", type=int, default=20)
    parser.add_argument("--history", type=int, default=0, help="Past reviews per started word")
    parser.add_argument("--telegram-delay-ms", type=int, default=0, help="Simulated delay per Telegram API call")
    args = parser.parse_args()
    if any(not 1 <= size <= 100 for size in args.users):
        parser.error("Use between 1 and 100 synthetic users per burst")
    if not 1 <= args.words_per_user <= 300 or not 0 <= args.history <= 30 or args.telegram_delay_ms < 0:
        parser.error("Use 1–300 words per user, 0–30 past reviews per started word, and a nonnegative delay")

    with tempfile.TemporaryDirectory(prefix="nikos-benchmark-") as directory:
        os.environ.update({
            "BOT_TOKEN": "123:benchmark", "CARD_SOURCE": "dictionary",
            "AGENT_FALLBACK": "false", "DICTIONARY_DIR": str(args.dictionary_dir.resolve()),
            "DATABASE_URL": f"sqlite+aiosqlite:///{directory}/benchmark.db",
        })
        from language_learning_bot.db.migrations import upgrade_to_head

        upgrade_to_head()
        asyncio.run(replay(args.users, args.words_per_user, args.history, args.telegram_delay_ms / 1000))


if __name__ == "__main__":
    main()
