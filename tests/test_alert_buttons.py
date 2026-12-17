from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest
from fakes import OWNER, FakeManager, make_update, replies, sent_texts
from telegram.constants import ChatType
from telegram.ext import ApplicationHandlerStop

from mamaev_watchdog.bot import (
    REST_TEXT,
    _post_shutdown,
    access_guard,
    button_tap,
    guard_command,
    rest_command,
    snooze,
)
from mamaev_watchdog.light import Mode
from mamaev_watchdog.photo import Photo
from mamaev_watchdog.runtime import bot_state

PHOTO = Photo(jpeg=b"jpeg", mode=Mode.DAY, taken_at=datetime(2026, 12, 15, 17, 0, 0))
HAND = np.full((120, 160), 200, np.uint8)


def buttons(markup) -> list[str]:
    return [b.callback_data for row in markup.inline_keyboard for b in row]


async def guarding(context):
    context.bot.send_media_group = AsyncMock()
    context.bot.send_photo = AsyncMock()
    await guard_command(make_update(), context)
    return context.state.guard_ctx


async def test_burst_sends_album_then_buttons(context):
    ctx = await guarding(context)
    assert await ctx.send_burst([PHOTO] * 3, 8) is True
    context.bot.send_media_group.assert_awaited_once()
    call = context.bot.send_message.await_args
    assert call.kwargs["text"] == "Motion in cell 8."
    assert buttons(call.kwargs["reply_markup"]) == ["rest", "status", "snooze", "ignore:8"]


async def test_tamper_alert_has_buttons(context):
    ctx = await guarding(context)
    await ctx.send_tamper("blind", PHOTO)
    markup = context.bot.send_photo.await_args.kwargs["reply_markup"]
    assert buttons(markup) == ["rest", "status", "snooze"]
    await ctx.send_tamper("sees", PHOTO)
    assert context.bot.send_photo.await_args.kwargs.get("reply_markup") is None


async def snooze_runs_out(context):
    """Move the fake time to the end of the snooze and wait for its summary."""
    task = context.state.snooze.task
    await context.fake_time.advance(context.state.snooze.length_s)
    await task


def snooze_over_sent(context) -> bool:
    return any(t.startswith("Snooze over") for t in sent_texts(context))


async def test_snooze_while_resting(context):
    assert snooze(context.state, context.bot) == "Not guarding, nothing to snooze."
    assert context.state.snooze.task is None
    assert not context.state.snooze.active


async def test_snoozed_burst_is_held_back(context):
    ctx = await guarding(context)
    text = snooze(context.state, context.bot)
    assert text.startswith("Snoozed until ") and text.endswith(". Guard is still on.")
    assert await ctx.send_burst([PHOTO] * 3, 6) is True
    context.bot.send_media_group.assert_not_awaited()
    assert context.state.snooze.held.motion == 1
    assert ctx.missed_motion == 0


async def test_snoozed_blind_alert_is_held_back(context):
    ctx = await guarding(context)
    snooze(context.state, context.bot)
    assert await ctx.send_tamper("blind", PHOTO) is True
    context.bot.send_photo.assert_not_awaited()
    assert context.state.snooze.held.blocked == 1


async def test_sees_without_a_held_blind_is_sent_while_snoozed(context):
    ctx = await guarding(context)  # blind alert sent before the snooze
    await ctx.send_tamper("blind", PHOTO)
    snooze(context.state, context.bot)
    await ctx.send_tamper("sees", PHOTO)
    assert context.bot.send_photo.await_count == 2


async def test_snooze_end_sends_summary(context):
    ctx = await guarding(context)
    snooze(context.state, context.bot)
    await ctx.send_burst([PHOTO] * 3, 6)
    await ctx.send_burst([PHOTO] * 3, 6)
    await ctx.send_tamper("blind", PHOTO)
    await context.fake_time.advance(context.state.snooze.length_s - 1)
    assert not snooze_over_sent(context)  # not a second early
    await snooze_runs_out(context)
    assert sent_texts(context)[-1] == "Snooze over. Held back: 2 motion alerts, 1 camera blocked."
    assert context.state.snooze.until is None


async def test_snooze_end_with_nothing(context):
    await guarding(context)
    snooze(context.state, context.bot)
    await snooze_runs_out(context)
    assert sent_texts(context)[-1] == "Snooze over. Nothing happened."


async def test_snooze_again_restarts_it(context):
    await guarding(context)
    snooze(context.state, context.bot)
    first = context.state.snooze.task
    await context.fake_time.advance(10 * 60)
    snooze(context.state, context.bot)
    await context.fake_time.advance(10 * 60)  # past the first snooze's end
    assert first.cancelled()
    assert not snooze_over_sent(context)
    await snooze_runs_out(context)
    assert sum(t.startswith("Snooze over") for t in sent_texts(context)) == 1


async def test_rest_ends_snooze_quietly(context):
    await guarding(context)
    snooze(context.state, context.bot)
    await rest_command(make_update(), context)
    await context.fake_time.advance(context.state.snooze.length_s * 2)
    assert not snooze_over_sent(context)
    assert context.state.snooze.until is None


# -- button taps ------------------------------------------------------------------


def tap(data, user_id=OWNER, chat_id=None, chat_type=ChatType.PRIVATE):
    update = make_update(user_id, chat_id, chat_type)
    update.callback_query.data = data
    update.callback_query.answer = AsyncMock()
    return update


async def test_rest_button_rests(context):
    await guarding(context)
    update = tap("rest")
    await button_tap(update, context)
    update.callback_query.answer.assert_awaited_once()
    assert context.state.guard_task is None
    assert REST_TEXT in replies(update)


async def test_status_button_sends_status(context):
    update = tap("status")
    await button_tap(update, context)
    caption = update.effective_message.reply_photo.await_args.kwargs["caption"]
    assert caption.startswith("Watchdog status, ")


async def test_snooze_button_snoozes(context):
    await guarding(context)
    update = tap("snooze")
    await button_tap(update, context)
    assert replies(update)[0].startswith("Snoozed until ")
    assert context.state.snooze.active


def settings_line(context) -> str:
    text = context.state.settings_path.read_text()
    return next(
        (line for line in text.splitlines() if line.startswith("WATCHDOG_GUARD_IGNORE_CELLS=")), ""
    )


async def test_ignore_button_adds_cell(context):
    path = context.state.settings_path
    path.write_text(path.read_text() + "WATCHDOG_GUARD_IGNORE_CELLS=4\n")
    update = tap("ignore:7")
    await button_tap(update, context)
    assert settings_line(context) == "WATCHDOG_GUARD_IGNORE_CELLS=4,7"
    assert context.state.detector.ignored == frozenset({4, 7})
    assert context.state.watch.ignored == frozenset({4, 7})
    assert replies(update) == ["Ignoring cells: 4, 7."]


async def test_ignore_button_on_ignored_cell_writes_nothing(context):
    path = context.state.settings_path
    path.write_text(path.read_text() + "WATCHDOG_GUARD_IGNORE_CELLS=4,7\n")
    before = (path.read_text(), path.stat().st_mtime_ns)
    update = tap("ignore:7")
    await button_tap(update, context)
    assert (path.read_text(), path.stat().st_mtime_ns) == before
    assert replies(update) == ["Ignoring cells: 4, 7."]


@pytest.mark.parametrize("data", ["ignore:13", "ignore:x", "ignore:", "explode", None])
async def test_bad_button_data(context, data):
    path = context.state.settings_path
    before = path.read_text()
    update = tap(data)
    await button_tap(update, context)
    update.callback_query.answer.assert_awaited_once()
    assert replies(update) == ["Unknown button."]
    assert path.read_text() == before


async def test_button_from_stranger_is_ignored(context):
    context.state.alerts = MagicMock()
    context.state.alerts.record = MagicMock(return_value=None)
    with pytest.raises(ApplicationHandlerStop):
        await access_guard(tap("rest", user_id=999), context)
    with pytest.raises(ApplicationHandlerStop):
        await access_guard(tap("rest", chat_id=-100, chat_type=ChatType.GROUP), context)


# -- final review fixes ------------------------------------------------------------


def old_tap(data):
    """A tap on an alert Telegram no longer gives us (effective_message is None)."""
    update = tap(data)
    update.effective_message = None
    update.effective_chat.send_message = AsyncMock()
    update.effective_chat.send_photo = AsyncMock()
    return update


async def test_old_alert_rest_button_still_replies(context):
    await guarding(context)
    update = old_tap("rest")
    await button_tap(update, context)
    assert context.state.guard_task is None
    update.effective_chat.send_message.assert_awaited_with(REST_TEXT)


async def test_old_alert_status_and_ignore_buttons_still_reply(context):
    update = old_tap("status")
    await button_tap(update, context)
    assert update.effective_chat.send_photo.await_args.kwargs["caption"].startswith("Watchdog")
    update = old_tap("ignore:3")
    await button_tap(update, context)
    update.effective_chat.send_message.assert_awaited_with("Ignoring cells: 3.")


async def test_second_snooze_keeps_what_was_held(context):
    ctx = await guarding(context)
    snooze(context.state, context.bot)
    await ctx.send_burst([PHOTO] * 3, 6)
    snooze(context.state, context.bot)
    await snooze_runs_out(context)
    assert sent_texts(context)[-1] == "Snooze over. Held back: 1 motion alert."


async def test_held_blind_pairs_with_dropped_sees(context):
    ctx = await guarding(context)
    snooze(context.state, context.bot)
    await ctx.send_tamper("blind", PHOTO)
    assert await ctx.send_tamper("sees", PHOTO) is True
    context.bot.send_photo.assert_not_awaited()
    await snooze_runs_out(context)
    assert sent_texts(context)[-1] == "Snooze over. Held back: 1 camera blocked."


async def test_snooze_end_says_camera_still_blocked(context):
    ctx = await guarding(context)
    snooze(context.state, context.bot)
    for i in range(30):  # the camera goes blind while snoozed and stays blind
        ctx.watch.check(HAND, i * 0.5, None)
    await ctx.send_tamper("blind", PHOTO)
    await snooze_runs_out(context)
    assert sent_texts(context)[-1] == (
        "Snooze over. Held back: 1 camera blocked. The camera view is still blocked."
    )


# -- minor fixes -------------------------------------------------------------------


async def test_shutdown_cancels_the_snooze_timer(context):
    await guarding(context)
    snooze(context.state, context.bot)
    task = context.state.snooze.task
    app = MagicMock()
    app.bot_data = context.bot_data
    await _post_shutdown(app)
    assert task.cancelled()


async def test_rest_ends_snooze_before_stopping_the_camera(context):
    await guarding(context)
    snooze(context.state, context.bot)
    timer = context.state.snooze.task
    snoozed_while_stopping = []

    def stop():  # a slow stop: the snooze could run out meanwhile if it were still on
        snoozed_while_stopping.append(context.state.snooze.active)

    context.state.camera.stop = stop
    await rest_command(make_update(), context)
    assert snoozed_while_stopping == [False]
    await context.fake_time.advance(context.state.snooze.length_s * 2)
    assert timer.cancelled()
    assert not snooze_over_sent(context)


async def test_refused_snooze_summary_waits_for_telegram(context):
    from telegram.error import NetworkError

    await guarding(context)
    snooze(context.state, context.bot)
    context.bot.send_message = AsyncMock(side_effect=NetworkError("offline"))
    await snooze_runs_out(context)
    assert context.state.outbox.waiting == ["Snooze over. Nothing happened."]


async def test_ignore_button_keeps_the_invalid_file_warning(context):
    path = context.state.settings_path
    path.write_text(path.read_text() + "WATCHDOG_GUARD_IGNORE_CELLS=99\n")
    update = tap("ignore:2")
    await button_tap(update, context)
    text = replies(update)[0]
    assert text.startswith("Ignoring cells: 2.") and "invalid" in text


# -- snooze length setting -------------------------------------------------------------


async def test_snooze_length_comes_from_the_setting(context):
    context.state.snooze.length_s = 45 * 60
    ctx = await guarding(context)
    text = snooze(context.state, context.bot)
    assert context.state.snooze.until == context.fake_time.now + 45 * 60
    assert text.endswith(". Guard is still on.")
    assert ctx is not None


async def test_buttons_show_the_snooze_length(context):
    context.state.snooze.length_s = 30 * 60
    ctx = await guarding(context)
    await ctx.send_burst([PHOTO] * 3, 8)
    markup = context.bot.send_message.await_args.kwargs["reply_markup"]
    assert "Snooze 30 min" in [b.text for row in markup.inline_keyboard for b in row]
    await ctx.send_tamper("blind", PHOTO)
    markup = context.bot.send_photo.await_args.kwargs["reply_markup"]
    assert "Snooze 30 min" in [b.text for row in markup.inline_keyboard for b in row]


def test_build_application_sets_snooze_length():
    from mamaev_watchdog.bot import build_application
    from mamaev_watchdog.config import Config

    app = build_application(
        Config(bot_token="1:x", allowed_user_id=OWNER, snooze_minutes=20), FakeManager()
    )
    assert bot_state(app).snooze.length_s == 1200
