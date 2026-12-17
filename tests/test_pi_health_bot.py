import asyncio
from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fakes import HEALTHY, OWNER, FakeManager, FakeReader, make_state
from telegram.error import NetworkError

from mamaev_watchdog.bot import (
    build_application,
    flush_outbox,
    health_loop,
    on_probe_ok,
    run_health_check,
)
from mamaev_watchdog.config import Config
from mamaev_watchdog.pi_health import HealthWatch
from mamaev_watchdog.runtime import bot_state

POWER_START = "Watchdog: the power supply is too weak"


def R(**kw):
    return replace(HEALTHY, **kw)


def make(*readings, new_boot=False):
    state = make_state(pi_reader=FakeReader(*readings), new_boot=new_boot)
    bot = MagicMock()
    bot.send_message = AsyncMock()
    return state, bot


def sent(bot):
    return [c.kwargs["text"] for c in bot.send_message.await_args_list]


def waiting_problems(state):
    """The problems of the health messages waiting, by their text."""
    words = {"disk": "free on the SD card", "read-only": "switched to read-only"}
    return [next(p for p, w in words.items() if w in text) for text in state.outbox.waiting]


async def test_health_check_sends_power_alert():
    state, bot = make(R(throttled=0x50005))
    await run_health_check(state, bot)
    assert len(sent(bot)) == 1 and sent(bot)[0].startswith(POWER_START)
    assert bot.send_message.await_args.kwargs["chat_id"] == OWNER


async def test_health_check_healthy_sends_nothing():
    state, bot = make(HEALTHY)
    await run_health_check(state, bot)
    assert sent(bot) == []


async def test_since_boot_alert_uses_new_boot():
    state, bot = make(R(throttled=0x50000), new_boot=True)
    await run_health_check(state, bot)
    assert "since the Pi started" in sent(bot)[0]
    state, bot = make(R(throttled=0x50000), new_boot=False)
    await run_health_check(state, bot)
    assert sent(bot) == []


async def test_refused_alert_waits_in_outbox_and_flushes_on_probe_ok():
    state, bot = make(R(throttled=0x50005))
    bot.send_message = AsyncMock(side_effect=NetworkError("offline"))
    await run_health_check(state, bot)
    assert len(state.outbox.waiting) == 1
    bot.send_message = AsyncMock()
    await on_probe_ok(state, bot)
    assert sent(bot)[0].startswith(POWER_START)
    assert state.outbox.waiting == []


async def test_outbox_drops_problem_that_cleared():
    state, bot = make(R(throttled=0x50005), R(throttled=0x50000))
    bot.send_message = AsyncMock(side_effect=NetworkError("offline"))
    await run_health_check(state, bot)
    await run_health_check(state, bot)
    assert state.outbox.waiting == []
    bot.send_message = AsyncMock()
    await flush_outbox(state, bot)
    assert sent(bot) == []


async def test_outbox_keeps_order_and_stops_at_first_failure():
    state, bot = make(R(read_only=True, disk_free=1))
    bot.send_message = AsyncMock(side_effect=NetworkError("offline"))
    await run_health_check(state, bot)
    assert waiting_problems(state) == ["disk", "read-only"]
    bot.send_message = AsyncMock(side_effect=[None, NetworkError("again")])
    await flush_outbox(state, bot)
    assert waiting_problems(state) == ["read-only"]


async def test_health_loop_survives_a_failing_check():
    state, bot = make(OSError("broken"), R(read_only=True))
    sleeps = []

    async def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) >= 2:
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await health_loop(state, bot, sleep=sleep)
    assert sleeps == [3600.0, 3600.0]
    assert len(sent(bot)) == 1


async def test_name_change_used_in_health_messages():
    state, bot = make(R(read_only=True))
    state.name = "Shed"
    await run_health_check(state, bot)
    assert sent(bot)[0].startswith("Shed: ")


def test_build_application_sets_health():
    config = Config(bot_token="123:abc", allowed_user_id=OWNER, health_check_minutes=15)
    app = build_application(config, FakeManager())
    assert bot_state(app).health_check_s == 900
    assert bot_state(app).outbox.waiting == []
    assert bot_state(app).pi_reader is not None
    assert isinstance(bot_state(app).health_watch, HealthWatch)


class HungReader:
    def read(self):
        import time

        time.sleep(0.3)
        return HEALTHY


async def test_hung_reading_does_not_block_the_health_check():
    state, bot = make(HEALTHY)
    state.pi_reader = HungReader()
    state.pi_read_timeout_s = 0.05
    await asyncio.wait_for(run_health_check(state, bot), 0.2)
    assert sent(bot) == []


async def test_health_messages_wait_for_the_greeting():
    state, bot = make(R(throttled=0x50005))
    state.outbox.add("Hello")  # the greeting, refused at startup
    bot.send_message = AsyncMock(side_effect=NetworkError("offline"))
    await run_health_check(state, bot)
    assert state.outbox.waiting[0] == "Hello"
    assert state.outbox.waiting[1].startswith(POWER_START)
    bot.send_message = AsyncMock()
    await on_probe_ok(state, bot)
    assert sent(bot)[0] == "Hello"
    assert sent(bot)[1].startswith(POWER_START)


async def test_problem_cleared_while_its_alert_is_sent_still_sends_the_clear():
    state, bot = make(R(throttled=0x50005), HEALTHY)
    bot.send_message = AsyncMock(side_effect=NetworkError("offline"))
    await run_health_check(state, bot)  # "too weak" waits in the outbox
    calls = []

    async def send_message(**kwargs):
        calls.append(kwargs["text"])
        if len(calls) == 1:
            await run_health_check(state, bot)  # the hourly check runs meanwhile: power OK

    bot.send_message = AsyncMock(side_effect=send_message)
    await flush_outbox(state, bot)
    assert len(calls) == 2
    assert calls[0].startswith(POWER_START)
    assert "power" in calls[1].lower() and not calls[1].startswith(POWER_START)
    assert state.outbox.waiting == []


async def test_failed_flush_keeps_the_message_first_in_line():
    state, bot = make(R(read_only=True, disk_free=1))
    bot.send_message = AsyncMock(side_effect=NetworkError("offline"))
    await run_health_check(state, bot)
    await flush_outbox(state, bot)
    assert waiting_problems(state) == ["disk", "read-only"]
