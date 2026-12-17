import asyncio
import logging
import threading
import time
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from fakes import (
    HEALTHY,
    OWNER,
    FakeManager,
    FakeReader,
    FakeSender,
    context_for,
    make_state,
    make_update,
)
from telegram.constants import ChatAction, ChatType
from telegram.error import TelegramError
from telegram.ext import ApplicationHandlerStop, TypeHandler

from mamaev_watchdog.alerts import StrangerAlerts
from mamaev_watchdog.bot import (
    HELP_TEXT,
    STATUS_PHOTO_FAILED,
    UNKNOWN_TEXT,
    access_guard,
    build_application,
    help_command,
    run_health_check,
    status_command,
    unknown,
)
from mamaev_watchdog.config import Config
from mamaev_watchdog.light import Mode
from mamaev_watchdog.link import Event
from mamaev_watchdog.photo import CAMERA_TIMEOUT_S, Photo
from mamaev_watchdog.pi_health import Readings
from mamaev_watchdog.runtime import bot_state

PHOTO = Photo(jpeg=b"jpeg", mode=Mode.DAY, taken_at=datetime(2026, 12, 14, 9, 5, 7))


class FakeCamera(FakeManager):
    def __init__(self, error: Exception | None = None):
        super().__init__()
        self.error = error

    def capture(self) -> Photo:
        self.captures += 1
        if self.error:
            raise self.error
        return PHOTO


class HungCamera(FakeManager):
    def capture(self) -> Photo:
        time.sleep(0.3)
        return PHOTO


class SlowCamera(FakeManager):
    def __init__(self):
        super().__init__()
        self._lock = threading.Lock()
        self.active = 0
        self.max_active = 0

    def capture(self) -> Photo:
        with self._lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        time.sleep(0.05)
        with self._lock:
            self.active -= 1
        return PHOTO


def make_context(camera=None) -> MagicMock:
    return context_for(make_state(camera=camera or FakeCamera()))


async def test_access_guard_allows_owner():
    await access_guard(make_update(OWNER), make_context())


async def test_access_guard_blocks_other_user(caplog):
    update = make_update(999)
    camera = FakeCamera()
    with caplog.at_level(logging.INFO), pytest.raises(ApplicationHandlerStop):
        await access_guard(update, make_context(camera))
    assert "999" in caplog.text
    update.effective_message.reply_text.assert_not_awaited()
    update.effective_message.reply_photo.assert_not_awaited()
    assert camera.captures == 0


async def test_access_guard_blocks_update_without_user():
    with pytest.raises(ApplicationHandlerStop):
        await access_guard(make_update(None), make_context())


async def test_access_guard_blocks_owner_in_group_chat():
    camera = FakeCamera()
    update = make_update(OWNER, chat_id=-100123, chat_type=ChatType.GROUP)
    with pytest.raises(ApplicationHandlerStop):
        await access_guard(update, make_context(camera))
    update.effective_message.reply_text.assert_not_awaited()
    assert camera.captures == 0


async def test_access_guard_blocks_update_without_chat():
    update = make_update(OWNER)
    update.effective_chat = None
    with pytest.raises(ApplicationHandlerStop):
        await access_guard(update, make_context())


async def test_help_replies_help_text():
    update = make_update()
    await help_command(update, make_context())
    update.effective_message.reply_text.assert_awaited_once_with(HELP_TEXT)


async def test_unknown_replies_unknown_text():
    update = make_update()
    await unknown(update, make_context())
    update.effective_message.reply_text.assert_awaited_once_with(UNKNOWN_TEXT)


def status_reply_caption(update) -> str:
    call = update.effective_message.reply_photo.await_args
    assert call.kwargs["photo"] == b"jpeg"
    return call.kwargs["caption"]


async def test_status_sends_jpeg_with_status_caption():
    update = make_update()
    await status_command(update, make_context())
    update.effective_chat.send_action.assert_awaited_once_with(ChatAction.UPLOAD_PHOTO)
    update.effective_message.reply_photo.assert_awaited_once()
    caption = status_reply_caption(update)
    assert caption.startswith("Watchdog status, ")
    assert "Guard: off" in caption and "Problems: none" in caption


async def test_status_camera_error_sends_text_and_survives():
    update = make_update()
    context = make_context(FakeCamera(error=RuntimeError("busy")))
    await status_command(update, context)
    text = update.effective_message.reply_text.await_args.args[0]
    assert text.startswith("Watchdog status, ") and text.endswith(STATUS_PHOTO_FAILED)
    update.effective_message.reply_photo.assert_not_awaited()

    context.state.camera = FakeCamera()
    second = make_update()
    await status_command(second, context)
    second.effective_message.reply_photo.assert_awaited_once()


async def test_status_requests_are_serialised():
    camera = SlowCamera()
    context = make_context(camera)
    first, second = make_update(), make_update()
    await asyncio.gather(status_command(first, context), status_command(second, context))
    assert camera.max_active == 1
    first.effective_message.reply_photo.assert_awaited_once()
    second.effective_message.reply_photo.assert_awaited_once()


def test_build_application_wires_handlers():
    app = build_application(Config(bot_token="123:abc", allowed_user_id=OWNER), FakeCamera())
    assert bot_state(app).allowed_user_id == OWNER
    assert isinstance(bot_state(app).capture_lock, asyncio.Lock)
    assert len(app.handlers[-1]) == 1
    assert isinstance(app.handlers[-1][0], TypeHandler)
    assert (
        len(app.handlers[0]) == 8
    )  # start/help, status, guard, rest, ignore, rename, buttons, unknown


async def test_status_capture_hang_sends_text_then_restarts():
    update = make_update()
    context = make_context(HungCamera())
    context.state.capture_timeout_s = 0.05
    order = []
    update.effective_message.reply_text = AsyncMock(
        side_effect=lambda *a, **k: order.append("text")
    )
    context.state.on_capture_hang = MagicMock(side_effect=lambda: order.append("restart"))
    await status_command(update, context)
    assert STATUS_PHOTO_FAILED in update.effective_message.reply_text.await_args.args[0]
    update.effective_message.reply_photo.assert_not_awaited()
    assert order == ["text", "restart"]


async def test_status_caption_has_health_and_light():
    night = Photo(jpeg=b"jpeg", mode=Mode.NIGHT, taken_at=PHOTO.taken_at, lux=85.0)

    class NightCamera(FakeManager):
        def capture(self):
            return night

    update, context = make_update(), make_context(NightCamera())
    context.state.pi_reader = FakeReader(Readings(0x50005, 62.0, 600, 10**10, False, 10**8, 60))
    await status_command(update, context)
    caption = status_reply_caption(update)
    assert "Power: too weak now (under-voltage)" in caption
    assert "Light: 85 lux, night photo" in caption
    assert "Problems: power" in caption


async def test_status_does_not_change_health_state():
    update, context = make_update(), make_context()
    hot = Readings(0, 80.0, 1200, 10**10, False, 10**8, 60)
    context.state.pi_reader = FakeReader(hot)
    await status_command(update, context)
    assert "Problems: heat" in status_reply_caption(update)
    await run_health_check(context.state, context.bot)
    assert "too hot" in context.bot.send_message.await_args.kwargs["text"]


def test_build_application_sets_capture_timeout():
    app = build_application(Config(bot_token="123:abc", allowed_user_id=OWNER), FakeCamera())
    assert bot_state(app).capture_timeout_s == CAMERA_TIMEOUT_S
    assert callable(bot_state(app).on_capture_hang)


async def test_status_sends_status_event_first():
    update, context = make_update(), make_context()
    await status_command(update, context)
    assert context.state.eyes.messages[0] == Event("status")


async def test_help_sends_help_event():
    context = make_context()
    await help_command(make_update(), context)
    assert context.state.eyes.messages == [Event("help")]


async def test_unknown_sends_unknown_event():
    context = make_context()
    await unknown(make_update(), context)
    assert context.state.eyes.messages == [Event("unknown")]


async def test_stranger_sends_event_and_alert():
    context = make_context()
    update = make_update(999)
    update.effective_user.username = "someone"
    update.effective_user.full_name = "Some One"
    with pytest.raises(ApplicationHandlerStop):
        await access_guard(update, context)
    assert context.state.eyes.messages == [Event("stranger")]
    context.bot.send_message.assert_awaited_once()
    kwargs = context.bot.send_message.await_args.kwargs
    assert kwargs["chat_id"] == OWNER
    assert kwargs["text"].startswith("Someone else tried to use Watchdog. User ID: 999")


async def test_second_stranger_message_no_second_alert():
    context = make_context()
    for _ in range(2):
        with pytest.raises(ApplicationHandlerStop):
            await access_guard(make_update(999), context)
    assert context.bot.send_message.await_count == 1
    assert context.state.eyes.messages == [Event("stranger"), Event("stranger")]


async def test_owner_in_group_sends_no_alert_or_event():
    context = make_context()
    with pytest.raises(ApplicationHandlerStop):
        await access_guard(make_update(OWNER, chat_id=-100123, chat_type=ChatType.GROUP), context)
    assert context.state.eyes.messages == []
    context.bot.send_message.assert_not_awaited()


async def test_alert_failure_is_swallowed():
    context = make_context()
    context.bot.send_message = AsyncMock(side_effect=TelegramError("x"))
    with pytest.raises(ApplicationHandlerStop):
        await access_guard(make_update(999), context)


def test_build_application_wires_eyes_and_alerts():
    sender = FakeSender()
    app = build_application(
        Config(bot_token="123:abc", allowed_user_id=OWNER), FakeCamera(), sender
    )
    assert bot_state(app).eyes is sender
    assert isinstance(bot_state(app).alerts, StrangerAlerts)


async def test_status_with_hung_reading_still_replies():
    class HungReader:
        def read(self):
            time.sleep(0.3)
            return HEALTHY

    update, context = make_update(), make_context()
    context.state.pi_reader = HungReader()
    context.state.pi_read_timeout_s = 0.05
    await asyncio.wait_for(status_command(update, context), 0.25)
    assert "Power: unknown" in status_reply_caption(update)


async def test_status_hang_restarts_even_if_the_reply_fails():
    update, context = make_update(), make_context(HungCamera())
    context.state.capture_timeout_s = 0.05
    update.effective_message.reply_text = AsyncMock(side_effect=TelegramError("offline"))
    with pytest.raises(TelegramError):
        await status_command(update, context)
    context.state.on_capture_hang.assert_called_once()


def test_build_application_passes_tamper_settings():
    config = Config(
        bot_token="123:abc", allowed_user_id=OWNER, tamper_blocked_percent=60, tamper_seconds=30
    )
    watch = bot_state(build_application(config, FakeCamera())).watch
    assert watch.blocked_share == 0.6
    assert watch.blind_after_s == 30
