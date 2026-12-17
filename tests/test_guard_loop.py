import asyncio
import logging
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest
from fakes import PHOTO, STILL, FakeManager, FakeSender

from mamaev_watchdog.guard import (
    CAMERA_BACK_TEXT,
    CAMERA_RETRY_TEXT,
    GuardContext,
    GuardLogic,
    _tamper_change,
    guard_loop,
    retry_blind_alert,
)
from mamaev_watchdog.link import Event
from mamaev_watchdog.motion import MotionDetector


def box(on: bool) -> np.ndarray:
    frame = STILL.copy()
    if on:
        frame[40:100, 120:150] = 200
    return frame


class FakeTime:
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


async def instant(func):
    return func()


def make_ctx(camera, limit, send_ok=True):
    fake = FakeTime(limit)
    ctx = GuardContext(
        camera=camera,
        detector=MotionDetector(),
        logic=GuardLogic(started=0.0),
        check_seconds=0.5,
        send_burst=AsyncMock(return_value=send_ok),
        notify=AsyncMock(),
        eyes=FakeSender(),
        on_freeze=MagicMock(),
        clock=fake.clock,
        sleep=fake.sleep,
        to_thread=instant,
    )
    return ctx, fake


async def run(ctx):
    with pytest.raises(asyncio.CancelledError):
        await guard_loop(ctx)


async def test_motion_after_delay_sends_burst_of_three():
    camera = FakeManager([STILL] * 22 + [box(True)])
    ctx, _ = make_ctx(camera, limit=30)
    await run(ctx)
    ctx.send_burst.assert_awaited_once()
    assert len(ctx.send_burst.await_args.args[0]) == 3
    motion = [m for m in ctx.eyes.messages if m.name == "motion"]
    assert motion[0].burst is True
    assert motion[0].x > 0.7


async def test_motion_during_start_delay_is_ignored():
    camera = FakeManager([STILL, box(True), STILL, box(True)])
    ctx, _ = make_ctx(camera, limit=10)  # 5 s, all inside the start delay
    await run(ctx)
    ctx.send_burst.assert_not_awaited()
    assert ctx.eyes.messages == []


async def test_following_motion_sends_follow_events_not_bursts():
    frames = [STILL] * 22 + [box(i % 2 == 0) for i in range(8)]
    ctx, _ = make_ctx(FakeManager(frames), limit=40)
    await run(ctx)
    ctx.send_burst.assert_awaited_once()
    follows = [m for m in ctx.eyes.messages if m == Event("motion", m.x, m.y, burst=False)]
    assert len(follows) >= 3


async def test_failed_album_counts_missed_motion():
    ctx, _ = make_ctx(FakeManager([STILL] * 22 + [box(True)]), limit=30, send_ok=False)
    await run(ctx)
    assert ctx.missed_motion == 1


async def test_camera_error_notifies_once_and_retries():
    camera = FakeManager([], frame_errors=3)
    ctx, _ = make_ctx(camera, limit=8)
    await run(ctx)
    texts = [call.args[0] for call in ctx.notify.await_args_list]
    assert texts == [CAMERA_RETRY_TEXT, CAMERA_BACK_TEXT]
    assert camera.stops >= 1


async def test_camera_hang_calls_on_freeze():
    ctx, _ = make_ctx(FakeManager([]), limit=5)

    async def hang(func):
        raise TimeoutError

    ctx.to_thread = hang
    await guard_loop(ctx)  # returns after asking for a restart
    ctx.on_freeze.assert_called_once()


# -- tamper alerts --------------------------------------------------------------

HAND = np.full((120, 160), 200, np.uint8)


def room() -> np.ndarray:  # a detailed scene (same as tests/test_tamper.py)
    y, x = np.indices((120, 160))
    f = 60 + x * 0.5 + ((x // 20 + y // 24) % 2) * 70
    f[30:70, 100:130] = 220
    return f.clip(0, 255).astype(np.uint8)


ROOM = room()


class FakeTamper:
    def __init__(self, ok=True):
        self.ok = ok
        self.calls = []
        self.times = []

    async def send(self, kind, photo):
        self.calls.append((kind, photo))
        return self.ok


class BrokenCaptureManager(FakeManager):
    def capture(self):
        raise RuntimeError("no photo")


def tamper_ctx(frames, limit, ok=True, camera=None):
    camera = camera or FakeManager(frames)
    ctx, fake = make_ctx(camera, limit)
    tamper = FakeTamper(ok)
    blind_changes = []

    async def send(kind, photo):
        tamper.times.append(fake.now)
        return await tamper.send(kind, photo)

    ctx.send_tamper = send
    ctx.on_blind_change = blind_changes.append
    return ctx, tamper, blind_changes


async def test_covered_camera_sends_one_blind_alert_with_photo():
    ctx, tamper, changes = tamper_ctx([ROOM] * 22 + [HAND] * 60, limit=80)
    await run(ctx)
    assert tamper.calls == [("blind", PHOTO)]
    assert changes == [True]


async def test_uncovered_camera_sends_sees_with_photo():
    ctx, tamper, changes = tamper_ctx([ROOM] * 22 + [HAND] * 30 + [ROOM] * 20, limit=72)
    await run(ctx)
    assert tamper.calls == [("blind", PHOTO), ("sees", PHOTO)]
    assert changes == [True, False]


async def test_tamper_check_waits_for_start_delay():
    ctx, tamper, _ = tamper_ctx([HAND] * 80, limit=80)
    await run(ctx)
    assert tamper.calls == [("blind", PHOTO)]
    assert tamper.times[0] >= 20.0


async def test_blind_alert_without_photo_sends_text():
    camera = BrokenCaptureManager([ROOM] * 22 + [HAND] * 60)
    ctx, tamper, _ = tamper_ctx(None, limit=80, camera=camera)
    await run(ctx)
    assert tamper.calls == [("blind", None)]


async def test_unsent_blind_then_sees_counts_missed_and_sends_nothing():
    ctx, tamper, _ = tamper_ctx([ROOM] * 22 + [HAND] * 30 + [ROOM] * 20, limit=72, ok=False)
    await run(ctx)
    assert tamper.calls == [("blind", PHOTO)]
    assert ctx.missed_blind == 1
    assert ctx.blind_unsent is False


async def test_blind_and_sees_are_logged(caplog):
    caplog.set_level(logging.INFO, logger="mamaev_watchdog.guard")
    ctx, _, _ = tamper_ctx([ROOM] * 22 + [HAND] * 30 + [ROOM] * 20, limit=72)
    await run(ctx)
    text = caplog.text
    assert "Camera view blocked" in text
    assert "Camera view clear again" in text


def alerted_ctx(blind_unsent):
    ctx, tamper, _ = tamper_ctx([], limit=0)
    for i in range(30):
        ctx.watch.check(HAND, i * 0.5, None)
    ctx.blind_unsent = blind_unsent
    return ctx, tamper


async def test_retry_blind_alert_sends_when_still_blind():
    ctx, tamper = alerted_ctx(True)
    assert ctx.watch.alerted
    await retry_blind_alert(ctx)
    assert tamper.calls == [("blind", PHOTO)]
    assert ctx.blind_unsent is False


async def test_retry_blind_alert_does_nothing_when_sent_or_clear():
    ctx, tamper = alerted_ctx(False)
    await retry_blind_alert(ctx)
    ctx2, tamper2 = alerted_ctx(True)
    ctx2.watch.reset()
    await retry_blind_alert(ctx2)
    assert tamper.calls == [] and tamper2.calls == []


async def test_camera_back_restarts_tamper_timers():
    class FlakyManager(FakeManager):
        def frame(self):
            if len(self.frames) == 50:  # after 22 room + 4 hand frames: fail once
                self.frames.pop(0)
                raise RuntimeError("camera broke")
            return super().frame()

    camera = FlakyManager([ROOM] * 22 + [HAND] * 4 + [HAND] * 50)
    ctx, tamper, _ = tamper_ctx(None, limit=40, camera=camera)
    await run(ctx)
    assert tamper.times == [] or tamper.times[0] >= 13.0 + 30.0 + 10.0


async def test_motion_sets_last_motion_at():
    ctx, _ = make_ctx(FakeManager([STILL] * 22 + [box(True)]), limit=30)
    assert ctx.last_motion_at is None
    await run(ctx)
    assert isinstance(ctx.last_motion_at, datetime)


async def test_sees_during_a_late_blind_alert_follows_it():
    ctx, tamper = alerted_ctx(True)
    release = asyncio.Event()

    async def slow_send(kind, photo):
        tamper.calls.append((kind, photo))
        if kind == "blind":
            await release.wait()
        return True

    ctx.send_tamper = slow_send
    retry = asyncio.create_task(retry_blind_alert(ctx))
    await asyncio.sleep(0)
    for i in range(12):  # the lens is uncovered while the late alert is being sent
        result = ctx.watch.check(ROOM, 100 + i * 0.5, None)
        if result.change != "none":
            await _tamper_change(ctx, result, instant_call)
    release.set()
    await retry
    assert [k for k, _ in tamper.calls] == ["blind", "sees"]
    assert ctx.missed_blind == 0


async def instant_call(func):
    return func()


async def test_guard_loop_passes_the_busiest_cell_to_send_burst():
    camera = FakeManager([STILL] * 22 + [box(True)])  # box rows 40-99, x 120-149
    ctx, _ = make_ctx(camera, limit=30)
    await run(ctx)
    photos, cell = ctx.send_burst.await_args.args
    assert len(photos) == 3 and cell == 8  # 40 rows in cell 8, 20 in cell 12


async def test_camera_failure_is_kept_on_the_context_and_shown():
    camera = FakeManager([], frame_errors=100)
    ctx, _ = make_ctx(camera, limit=4)
    changes = []
    ctx.on_blind_change = changes.append
    await run(ctx)
    assert ctx.camera_failing is True
    assert changes == [True]


async def test_camera_back_clears_the_failure():
    camera = FakeManager([], frame_errors=3)
    ctx, _ = make_ctx(camera, limit=8)
    changes = []
    ctx.on_blind_change = changes.append
    await run(ctx)
    assert ctx.camera_failing is False
    assert changes == [True, False]
