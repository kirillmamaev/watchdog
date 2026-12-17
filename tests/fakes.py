"""Fakes and helpers shared by the test files. The `context` fixture is in conftest.py."""

import asyncio
import io
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import numpy as np
from PIL import Image
from telegram.constants import ChatType

from mamaev_watchdog.config import Config
from mamaev_watchdog.light import Mode
from mamaev_watchdog.photo import Photo
from mamaev_watchdog.pi_health import Readings
from mamaev_watchdog.runtime import STATE_KEY, BotState, new_bot_state

OWNER = 42
HEALTHY = Readings(0, 50.0, 1200, 24 * 10**9, False, 700 * 10**6, 600.0)
STILL = np.full((120, 160), 100, np.uint8)


def small_jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (160, 120), (100, 100, 100)).save(buf, "JPEG")
    return buf.getvalue()


# A real JPEG, so the grid can be drawn on it.
PHOTO = Photo(jpeg=small_jpeg(), mode=Mode.DAY, taken_at=datetime(2026, 12, 14, 9, 0, 0))


class FakeTime:
    """A clock and a sleep on fake time: a sleeper wakes only when the test calls advance()."""

    def __init__(self, now: float = 1000.0):
        self.now = now
        self._sleepers: list[tuple[float, asyncio.Future]] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        future = asyncio.get_running_loop().create_future()
        self._sleepers.append((self.now + seconds, future))
        await future

    async def advance(self, seconds: float) -> None:
        """Let new tasks reach their sleep, move the time on, then wake and run the due ones."""
        for _ in range(5):
            await asyncio.sleep(0)
        self.now += seconds
        due = [future for wake, future in self._sleepers if wake <= self.now]
        self._sleepers = [(w, f) for w, f in self._sleepers if w > self.now]
        for future in due:
            if not future.done():  # a cancelled sleeper stays asleep
                future.set_result(None)
        for _ in range(5):
            await asyncio.sleep(0)


class FakeSender:
    """Stands in for EyesSender: keeps every message sent to the eyes."""

    def __init__(self):
        self.messages = []

    def send(self, message):
        self.messages.append(message)


class FakeReader:
    """Stands in for PiReader. Returns the readings in turn, then keeps returning the last
    one. An exception in the list is raised instead."""

    def __init__(self, *readings):
        self.readings = list(readings) or [HEALTHY]

    def read(self):
        item = self.readings.pop(0) if len(self.readings) > 1 else self.readings[0]
        if isinstance(item, Exception):
            raise item
        return item


class FakeManager:
    """Stands in for CameraManager. frame() returns the given frames, then still ones, after
    raising `frame_errors` times."""

    def __init__(self, frames=(), frame_errors=0):
        self.frames = list(frames)
        self.frame_errors = frame_errors
        self.guarding = False
        self.captures = 0
        self.stops = 0
        self.on_light_change = None

    def light(self):
        return None

    def start_guarding(self):
        self.guarding = True

    def stop(self):
        self.stops += 1
        self.guarding = False

    def frame(self):
        if self.frame_errors:
            self.frame_errors -= 1
            raise RuntimeError("camera broke")
        return self.frames.pop(0) if self.frames else STILL

    def capture(self):
        self.captures += 1
        return PHOTO


def make_update(
    user_id: int | None = OWNER, chat_id: int | None = None, chat_type: str = ChatType.PRIVATE
) -> MagicMock:
    """A Telegram update from the owner in their private chat, unless told otherwise."""
    update = MagicMock()
    if user_id is None:
        update.effective_user = None
    else:
        update.effective_user.id = user_id
    update.effective_chat.id = user_id if chat_id is None else chat_id
    update.effective_chat.type = chat_type
    update.effective_message.reply_text = AsyncMock()
    update.effective_message.reply_photo = AsyncMock()
    update.effective_chat.send_action = AsyncMock()
    return update


def replies(update) -> list[str]:
    return [c.args[0] for c in update.effective_message.reply_text.await_args_list]


def sent_texts(context) -> list[str]:
    return [c.kwargs["text"] for c in context.bot.send_message.await_args_list]


def make_state(directory: Path | None = None, **overrides: Any) -> BotState:
    """The bot's state from the same factory build_application uses, with fakes for the
    camera, the eyes, the Pi and the restart, and its files in `directory` (a new temporary
    one by default). The settings file holds only the token. Overrides replace fields."""
    directory = directory or Path(tempfile.mkdtemp())
    settings = directory / "watchdog.env"
    if not settings.exists():
        settings.write_text("WATCHDOG_BOT_TOKEN=1:x\n")
        settings.chmod(0o600)
    fields: dict[str, Any] = {
        "eyes": FakeSender(),
        "pi_reader": FakeReader(),
        "settings_path": settings,
        "state_path": directory / "state.json",
        "boot_id": None,
    }
    fields.update(overrides)
    camera = fields.pop("camera", None) or FakeManager()
    config = Config(bot_token="1:x", allowed_user_id=OWNER)
    return new_bot_state(config, camera, MagicMock(), **fields)


def context_for(state: BotState) -> MagicMock:
    """A fake handler context holding `state` as build_application does, and a fake bot.
    `context.state` is the same object, for the tests."""
    context = MagicMock()
    context.args = []
    context.bot_data = {STATE_KEY: state}
    context.state = state
    context.bot.send_message = AsyncMock()
    return context
