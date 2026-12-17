import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock

import pytest
from fakes import FakeSender
from telegram.error import NetworkError

from mamaev_watchdog.health import (
    DOWN_AFTER_S,
    PROBE_EVERY_S,
    STATUS_EVERY_S,
    TelegramHealth,
    heartbeat,
)
from mamaev_watchdog.link import Status


class FakeTime:
    """A clock plus a sleep that advances it and stops after `limit` sleeps."""

    def __init__(self, limit):
        self.now = 0.0
        self.sleeps = 0
        self.limit = limit

    def clock(self):
        return self.now

    async def sleep(self, seconds):
        self.sleeps += 1
        if self.sleeps > self.limit:
            raise asyncio.CancelledError
        self.now += seconds
        await asyncio.sleep(0)  # let tasks the heartbeat started run


def test_constants():
    assert (DOWN_AFTER_S, PROBE_EVERY_S, STATUS_EVERY_S) == (30.0, 15.0, 5.0)


def test_ok_at_start():
    assert TelegramHealth(now=0).is_ok(29)


def test_down_after_30_s_without_success():
    assert not TelegramHealth(now=0).is_ok(31)


def test_mark_ok_recovers():
    h = TelegramHealth(now=0)
    h.mark_ok(40)
    assert h.is_ok(60)


async def test_heartbeat_sends_status_and_probes():
    bot = MagicMock()
    bot.get_me = AsyncMock()
    sender, fake = FakeSender(), FakeTime(limit=3)
    health = TelegramHealth(now=0)
    with pytest.raises(asyncio.CancelledError):
        await heartbeat(bot, sender, health, clock=fake.clock, sleep=fake.sleep)
    assert sender.messages.count(Status(True)) >= 2
    bot.get_me.assert_awaited()


async def test_heartbeat_reports_down_when_probe_fails():
    bot = MagicMock()
    bot.get_me = AsyncMock(side_effect=NetworkError("offline"))
    sender, fake = FakeSender(), FakeTime(limit=8)  # 8 x 5 s = 40 s
    with pytest.raises(asyncio.CancelledError):
        await heartbeat(bot, sender, TelegramHealth(now=0), clock=fake.clock, sleep=fake.sleep)
    assert sender.messages[-1] == Status(False)


async def test_status_is_sent_before_a_slow_probe():
    bot = MagicMock()

    async def hang():
        await asyncio.Event().wait()

    bot.get_me = AsyncMock(side_effect=hang)
    sender, fake = FakeSender(), FakeTime(limit=1)
    with pytest.raises(asyncio.CancelledError):
        await heartbeat(
            bot,
            sender,
            TelegramHealth(now=0),
            clock=fake.clock,
            sleep=fake.sleep,
            probe_timeout_s=0.01,
        )
    assert sender.messages[0] == Status(True)
    bot.get_me.assert_awaited()


def test_check_recovered_reports_once():
    h = TelegramHealth(now=0)
    h.mark_ok(10)
    assert h.check_recovered(20) is None  # never went down
    assert not h.is_ok(50)  # 40 s without success: down
    h.mark_ok(100)
    assert h.check_recovered(100) == pytest.approx(60, abs=1)  # down since 40 s
    assert h.check_recovered(105) is None  # reported only once


async def test_heartbeat_calls_on_recovered():
    bot = MagicMock()
    fake = FakeTime(limit=14)  # 70 s

    async def get_me():
        if fake.now < 60:
            raise NetworkError("offline")

    bot.get_me = AsyncMock(side_effect=get_me)
    on_recovered = AsyncMock()
    with pytest.raises(asyncio.CancelledError):
        await heartbeat(
            bot,
            FakeSender(),
            TelegramHealth(now=0),
            clock=fake.clock,
            sleep=fake.sleep,
            on_recovered=on_recovered,
        )
    on_recovered.assert_awaited_once()
    assert on_recovered.await_args.args[0] >= 30


async def test_status_includes_guarding():
    bot = MagicMock()
    bot.get_me = AsyncMock()
    sender, fake = FakeSender(), FakeTime(limit=1)
    with pytest.raises(asyncio.CancelledError):
        await heartbeat(
            bot,
            sender,
            TelegramHealth(now=0),
            clock=fake.clock,
            sleep=fake.sleep,
            guarding=lambda: True,
        )
    assert sender.messages[-1] == Status(True, guarding=True)


async def test_heartbeat_calls_on_probe_ok_after_each_success():
    bot = MagicMock()
    bot.get_me = AsyncMock()
    on_probe_ok = AsyncMock()
    fake = FakeTime(limit=6)  # 30 s: probes at 0 and 15 s
    with pytest.raises(asyncio.CancelledError):
        await heartbeat(
            bot,
            FakeSender(),
            TelegramHealth(now=0),
            clock=fake.clock,
            sleep=fake.sleep,
            on_probe_ok=on_probe_ok,
        )
    assert on_probe_ok.await_count >= 2


async def test_status_includes_blind():
    bot = MagicMock()
    bot.get_me = AsyncMock()
    sender, fake = FakeSender(), FakeTime(limit=1)
    with pytest.raises(asyncio.CancelledError):
        await heartbeat(
            bot,
            sender,
            TelegramHealth(now=0),
            clock=fake.clock,
            sleep=fake.sleep,
            guarding=lambda: True,
            blind=lambda: True,
        )
    assert sender.messages[-1] == Status(True, guarding=True, blind=True)


async def test_slow_callback_does_not_hold_up_the_status():
    bot = MagicMock()
    bot.get_me = AsyncMock()
    never = asyncio.Event()

    async def on_probe_ok():
        await never.wait()  # Telegram sends that hang

    sender, fake = FakeSender(), FakeTime(limit=6)
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(
            heartbeat(
                bot,
                sender,
                TelegramHealth(now=0),
                clock=fake.clock,
                sleep=fake.sleep,
                on_probe_ok=on_probe_ok,
            ),
            1.0,
        )
    assert len(sender.messages) == 7  # a status before every sleep, none skipped


async def test_failing_callback_is_logged_as_an_error(caplog):
    bot = MagicMock()
    bot.get_me = AsyncMock()

    async def on_probe_ok():
        raise RuntimeError("bug in a callback")

    fake = FakeTime(limit=2)
    with caplog.at_level(logging.DEBUG), pytest.raises(asyncio.CancelledError):
        await heartbeat(
            bot,
            FakeSender(),
            TelegramHealth(now=0),
            clock=fake.clock,
            sleep=fake.sleep,
            on_probe_ok=on_probe_ok,
        )
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert errors and "bug in a callback" in (errors[0].exc_text or str(errors[0].exc_info))
    assert not any("probe failed" in r.getMessage() for r in caplog.records)


async def test_recovery_seen_while_a_callback_runs_is_not_lost():
    bot = MagicMock()
    fake = FakeTime(limit=20)  # 100 s
    gate = asyncio.Event()

    async def get_me():
        if 20 <= fake.now < 70:
            raise NetworkError("offline")

    async def on_probe_ok():
        if fake.now < 15:
            await gate.wait()  # the first one is still sending when Telegram drops

    bot.get_me = AsyncMock(side_effect=get_me)
    on_recovered = AsyncMock()

    async def release():
        for _ in range(10_000):  # bounded: never spin forever
            if fake.now >= 80:
                break
            await asyncio.sleep(0)
        gate.set()

    releaser = asyncio.create_task(release())
    with pytest.raises(asyncio.CancelledError):
        await heartbeat(
            bot,
            FakeSender(),
            TelegramHealth(now=0),
            clock=fake.clock,
            sleep=fake.sleep,
            on_recovered=on_recovered,
            on_probe_ok=on_probe_ok,
        )
    releaser.cancel()
    on_recovered.assert_awaited_once()
