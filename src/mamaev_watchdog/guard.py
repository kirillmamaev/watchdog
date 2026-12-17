"""Guard mode: when to send a photo burst, and the loop that watches the camera."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from mamaev_watchdog.link import Event, EyesSender
from mamaev_watchdog.motion import MotionDetector, MotionResult
from mamaev_watchdog.photo import CAMERA_TIMEOUT_S, ManagedCamera, Photo
from mamaev_watchdog.tamper import SceneWatch

logger = logging.getLogger(__name__)

START_DELAY_S = 10.0  # time to step out of view after /guard
BURST_SIZE = 3
BURST_GAP_S = 1.0
QUIET_S = 60.0  # no new burst until this long without motion
RETRY_S = 30.0
CAMERA_RETRY_TEXT = "Guard camera error. Retrying every 30 seconds."
CAMERA_BACK_TEXT = "Guard camera working again."


@dataclass(frozen=True)
class Action:
    kind: str  # "none", "burst" or "follow"
    x: float = 0.5
    y: float = 0.5
    cell: int = 0  # the busiest grid cell of the motion


class GuardLogic:
    """Start delay, then a burst on motion, then quiet until a minute of stillness."""

    def __init__(self, started: float) -> None:
        self.active_from = started + START_DELAY_S
        self.last_motion: float | None = None

    def _quiet(self, now: float) -> bool:
        return self.last_motion is not None and now - self.last_motion < QUIET_S

    def on_result(self, result: MotionResult, now: float) -> Action:
        if now < self.active_from or not result.motion:
            return Action("none")
        kind = "follow" if self._quiet(now) else "burst"
        self.last_motion = now
        return Action(kind, result.x, result.y, result.cell)


@dataclass
class GuardContext:
    camera: ManagedCamera
    detector: MotionDetector
    logic: GuardLogic
    check_seconds: float
    # photos and the busiest grid cell of the motion; True if the album was sent
    send_burst: Callable[[list[Photo], int], Awaitable[bool]]
    notify: Callable[[str], Awaitable[None]]
    eyes: EyesSender
    on_freeze: Callable[[], None]
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    to_thread: Callable[[Callable[[], Any]], Awaitable[Any]] = field(default=asyncio.to_thread)
    missed_motion: int = 0
    last_motion_at: datetime | None = None  # wall clock, for /status
    watch: SceneWatch = field(default_factory=SceneWatch)
    # kind is "blind" or "sees"; returns True if sent. None turns tamper checks off.
    send_tamper: Callable[[str, Photo | None], Awaitable[bool]] | None = None
    on_blind_change: Callable[[bool], None] = lambda blind: None
    missed_blind: int = 0
    blind_unsent: bool = False  # a blind alert couldn't be sent yet
    blind_sending: bool = False  # a late blind alert is being sent right now
    sees_pending: bool = False  # the camera saw again while that late alert was being sent
    camera_failing: bool = False  # the camera keeps failing: nothing is being watched


async def guard_loop(ctx: GuardContext) -> None:
    """Watch for motion until cancelled. Returns only after a camera freeze."""

    async def call(func: Callable[[], Any]) -> Any:
        return await _camera_call(ctx, func)

    while True:
        try:
            if not ctx.camera.guarding:
                await call(ctx.camera.start_guarding)
            frame = await call(ctx.camera.frame)
            if ctx.camera_failing:
                ctx.camera_failing = False
                ctx.on_blind_change(False)  # the eyes and /status stop showing the failure
                ctx.detector.reset()
                ctx.watch.restart_timers()
                await ctx.notify(CAMERA_BACK_TEXT)
            now = ctx.clock()
            result = ctx.detector.check(frame, now)
            action = ctx.logic.on_result(result, now)
            if action.kind != "none":
                ctx.last_motion_at = datetime.now()
                ctx.eyes.send(Event("motion", x=action.x, y=action.y, burst=action.kind == "burst"))
            if action.kind == "burst":
                logger.info("Motion detected (%.1f%% of the picture)", result.share * 100)
                photos = []
                for i in range(BURST_SIZE):
                    if i:
                        await ctx.sleep(BURST_GAP_S)
                    photos.append(await call(ctx.camera.capture))
                if not await ctx.send_burst(photos, action.cell):
                    ctx.missed_motion += 1
            elif ctx.send_tamper is not None and now >= ctx.logic.active_from:
                tamper = ctx.watch.check(frame, now, ctx.logic.last_motion)
                if tamper.change != "none":
                    await _tamper_change(ctx, tamper, call)
        except TimeoutError:
            logger.error("Camera froze while guarding")
            ctx.on_freeze()
            return
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Guard camera error")
            if not ctx.camera_failing:
                ctx.camera_failing = True
                ctx.on_blind_change(True)  # nothing is watched: show it like a blocked view
                await ctx.notify(CAMERA_RETRY_TEXT)
            try:
                await call(ctx.camera.stop)
            except Exception:
                logger.debug("Stopping the camera failed too", exc_info=True)
            await ctx.sleep(RETRY_S)
            continue
        await ctx.sleep(ctx.check_seconds)


async def _camera_call(ctx: GuardContext, func: Callable[[], Any]) -> Any:
    """Run a camera call in a thread. Past CAMERA_TIMEOUT_S it raises TimeoutError."""
    return await asyncio.wait_for(ctx.to_thread(func), CAMERA_TIMEOUT_S)


async def _tamper_photo(call: Callable[[Callable[[], Any]], Awaitable[Any]], ctx) -> Photo | None:
    """One photo for a tamper message. A hang is still a freeze; other errors mean no photo."""
    try:
        return await call(ctx.camera.capture)
    except TimeoutError:
        raise
    except Exception:
        logger.exception("Could not take the tamper photo")
        return None


async def _tamper_change(ctx: GuardContext, tamper, call) -> None:
    blind = tamper.change == "blind"
    if blind:
        share = "unknown" if tamper.blocked is None else f"{tamper.blocked:.0%}"
        logger.info("Camera view blocked (detail %.1f, %s blocked)", tamper.detail, share)
    else:
        logger.info("Camera view clear again")
    ctx.on_blind_change(blind)
    if not blind and ctx.blind_sending:
        ctx.sees_pending = True  # sent right after the late blind alert, in that order
        return
    if not blind and ctx.blind_unsent:
        # The owner never heard about it: report it as missed, not as "can see again".
        ctx.missed_blind += 1
        ctx.blind_unsent = False
        return
    photo = await _tamper_photo(call, ctx)
    sent = await ctx.send_tamper(tamper.change, photo)
    if blind and not sent:
        ctx.blind_unsent = True


async def retry_blind_alert(ctx: GuardContext) -> None:
    """Telegram is back: send a blind alert that couldn't be sent, if still blind."""
    if not ctx.blind_unsent or not ctx.watch.alerted or ctx.send_tamper is None:
        return
    ctx.blind_unsent = False  # claimed: the guard loop must not count it as missed meanwhile
    ctx.blind_sending = True
    try:
        sent = await ctx.send_tamper("blind", await _retry_photo(ctx))
    finally:
        ctx.blind_sending = False
    seen_again, ctx.sees_pending = ctx.sees_pending, False
    if not sent:
        if seen_again:
            ctx.missed_blind += 1  # over before the owner could hear about it
        else:
            ctx.blind_unsent = True
        return
    if seen_again:
        await ctx.send_tamper("sees", await _retry_photo(ctx))


async def _retry_photo(ctx: GuardContext) -> Photo | None:
    try:
        return await _camera_call(ctx, ctx.camera.capture)
    except Exception:
        logger.exception("Could not take the tamper photo")
        return None
