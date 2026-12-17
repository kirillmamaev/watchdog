"""The shared bot test fixture. Shared fakes and helpers are in fakes.py."""

import asyncio

import pytest
from fakes import FakeTime, context_for, make_state

from mamaev_watchdog.config import DEFAULT_SNOOZE_MINUTES
from mamaev_watchdog.snooze import Snooze


@pytest.fixture
def context(tmp_path):
    """A fake handler context: the bot's state from the production factory, and a fake bot.

    The guard loop is replaced by one that only waits; `context.loops` lists its contexts.
    The snooze runs on `context.fake_time`, so tests move its time on with `advance`.
    """
    loops = []

    async def fake_loop(ctx):
        loops.append(ctx)
        await asyncio.sleep(3600)

    fake_time = FakeTime()
    snooze = Snooze(DEFAULT_SNOOZE_MINUTES * 60, clock=fake_time.clock, sleep=fake_time.sleep)
    state = make_state(tmp_path, guard_loop=fake_loop, snooze=snooze)
    ctx = context_for(state)
    ctx.loops = loops
    ctx.fake_time = fake_time
    yield ctx
    for task in (state.guard_task, state.snooze.task):
        if task is not None:
            task.cancel()
