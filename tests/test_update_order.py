import asyncio

from telegram import Update, User

from language_learning_bot.bot.updates import LearnerUpdateProcessor


async def test_updates_for_one_learner_wait_while_another_learner_proceeds():
    class LearnerUpdate(Update):
        @property
        def effective_user(self):
            return User(self.update_id, "Learner", False)

    processor = LearnerUpdateProcessor(3)
    first_entered, release_first = asyncio.Event(), asyncio.Event()
    events = []

    async def first():
        events.append("first")
        first_entered.set()
        await release_first.wait()
        events.append("finished")

    async def append(event):
        events.append(event)

    first_task = asyncio.create_task(processor.process_update(LearnerUpdate(1), first()))
    await asyncio.wait_for(first_entered.wait(), timeout=1)
    second_task = asyncio.create_task(processor.process_update(LearnerUpdate(1), append("second")))
    try:
        await asyncio.wait_for(processor.process_update(LearnerUpdate(2), append("other")), timeout=1)
        assert events == ["first", "other"]
    finally:
        release_first.set()
        await asyncio.gather(first_task, second_task)
    assert events == ["first", "other", "finished", "second"]


async def test_waiting_updates_for_one_learner_do_not_use_up_capacity():
    class LearnerUpdate(Update):
        @property
        def effective_user(self):
            return User(self.update_id, "Learner", False)

    processor = LearnerUpdateProcessor(2)
    first_entered, release_first = asyncio.Event(), asyncio.Event()

    async def hold():
        first_entered.set()
        await release_first.wait()

    async def complete():
        return

    tasks = [asyncio.create_task(processor.process_update(LearnerUpdate(1), hold())) for _ in range(5)]
    try:
        await first_entered.wait()
        await asyncio.wait_for(processor.process_update(LearnerUpdate(2), complete()), timeout=1)
    finally:
        release_first.set()
        await asyncio.gather(*tasks)
