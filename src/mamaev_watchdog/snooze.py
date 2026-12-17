"""Snooze: motion and tamper alerts held back for a while during guard mode, then a summary.

Kept in RAM only. The clock and the sleep are injected, so tests run on fake time.
"""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass


@dataclass
class Held:
    """What a snooze held back."""

    motion: int = 0
    blocked: int = 0
    blind_open: bool = False  # a held "blocked" whose "can see again" is held back too


class Snooze:
    """Holds back alerts until the time runs out, then calls on_end once with what it held.

    `task` is the timer: whoever shuts down must cancel it.
    """

    def __init__(
        self,
        length_s: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.length_s = length_s
        self._clock = clock
        self._sleep = sleep
        self.until: float | None = None  # clock time it ends; None when not snoozed
        self.held = Held()
        self.task: asyncio.Task | None = None

    @property
    def active(self) -> bool:
        return self.until is not None and self._clock() < self.until

    def start(self, on_end: Callable[[Held], Awaitable[None]]) -> None:
        """Start, or restart the time. A restart keeps what was already held back."""
        held = self.held if self.active else Held()
        self.end()
        length = self.length_s
        self.until = self._clock() + length
        self.held = held
        self.task = asyncio.create_task(self._run(length, on_end))

    def end(self) -> None:
        """Forget the snooze without calling on_end (resting, or a new snooze replacing it)."""
        task, self.task = self.task, None
        if task is not None and task is not asyncio.current_task():
            task.cancel()
        self.until = None
        self.held = Held()

    def hold_motion(self) -> bool:
        """While snoozed, count a motion alert. Returns True if it's held back."""
        if not self.active:
            return False
        self.held.motion += 1
        return True

    def hold_tamper(self, blind: bool) -> bool:
        """While snoozed, hold back a blocked camera, and the "can see again" that pairs
        with a held one. Returns True if the alert is held back."""
        if not self.active:
            return False
        if blind:
            self.held.blocked += 1
            self.held.blind_open = True
            return True
        if self.held.blind_open:
            self.held.blind_open = False
            return True
        return False

    async def _run(self, length: float, on_end: Callable[[Held], Awaitable[None]]) -> None:
        await self._sleep(length)
        held = self.held
        self.end()
        await on_end(held)
