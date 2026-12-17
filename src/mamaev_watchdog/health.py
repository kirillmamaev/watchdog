"""Whether Telegram is reachable, and the heartbeat that tells the eyes."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

from telegram import Bot

from mamaev_watchdog.link import EyesSender, Status

logger = logging.getLogger(__name__)

DOWN_AFTER_S = 30.0
PROBE_EVERY_S = 15.0
STATUS_EVERY_S = 5.0
# Keeps a slow probe from delaying the next status past the eyes' 15 s cut-off.
PROBE_TIMEOUT_S = 4.0


class TelegramHealth:
    def __init__(self, now: float) -> None:
        self.last_ok = now  # assume reachable at start
        self._recovered: float | None = None

    def mark_ok(self, now: float) -> None:
        if not self.is_ok(now):
            # Down since DOWN_AFTER_S after the last success.
            self._recovered = now - (self.last_ok + DOWN_AFTER_S)
        self.last_ok = now

    def check_recovered(self, now: float) -> float | None:
        """Seconds offline, once, after coming back from being down."""
        recovered, self._recovered = self._recovered, None
        return recovered

    def is_ok(self, now: float) -> bool:
        return now - self.last_ok <= DOWN_AFTER_S


async def heartbeat(
    bot: Bot,
    sender: EyesSender,
    health: TelegramHealth,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    probe_timeout_s: float = PROBE_TIMEOUT_S,
    guarding: Callable[[], bool] = lambda: False,
    on_recovered: Callable[[float], Awaitable[None]] | None = None,
    light: Callable[[], float | None] = lambda: None,
    on_probe_ok: Callable[[], Awaitable[None]] | None = None,
    blind: Callable[[], bool] = lambda: False,
) -> None:
    """Send a status every STATUS_EVERY_S and probe Telegram every PROBE_EVERY_S.

    The status goes first, so a slow probe never delays it.
    """
    next_probe = clock()
    callbacks: asyncio.Task | None = None
    offline_s: float | None = None  # a recovery not yet handed to on_recovered
    try:
        while True:
            sender.send(
                Status(health.is_ok(clock()), guarding=guarding(), light=light(), blind=blind())
            )
            now = clock()
            if now >= next_probe:
                next_probe = now + PROBE_EVERY_S
                try:
                    await asyncio.wait_for(bot.get_me(), probe_timeout_s)
                except Exception as error:  # any failure means "not reachable right now"
                    logger.debug("Telegram probe failed: %s", error)
                else:
                    health.mark_ok(clock())
                    recovered = health.check_recovered(clock())
                    if recovered is not None:
                        offline_s = recovered
                    # Their own task, one at a time: slow sends must never delay the status.
                    if callbacks is None or callbacks.done():
                        callbacks = asyncio.create_task(
                            _after_probe(offline_s, on_recovered, on_probe_ok)
                        )
                        offline_s = None
            await sleep(STATUS_EVERY_S)
    finally:
        if callbacks is not None:
            callbacks.cancel()


async def _after_probe(
    offline_s: float | None,
    on_recovered: Callable[[float], Awaitable[None]] | None,
    on_probe_ok: Callable[[], Awaitable[None]] | None,
) -> None:
    """Run the callbacks of a good probe. A bug in one is logged, never taken for an outage."""
    if offline_s is not None and on_recovered is not None:
        try:
            await on_recovered(offline_s)
        except Exception:
            logger.exception("Handling the Telegram recovery failed")
    if on_probe_ok is not None:
        try:
            await on_probe_ok()
        except Exception:
            logger.exception("Sending what waited for Telegram failed")
