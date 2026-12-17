import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest
from fakes import OWNER, FakeManager, make_update, replies, sent_texts

from mamaev_watchdog.bot import (
    BLIND_CAPTION,
    GUARD_ON_TEXT,
    GUARD_RETAKE_TEXT,
    HELP_TEXT,
    IGNORE_NONE_TEXT,
    REST_ALREADY_TEXT,
    REST_TEXT,
    SEES_CAPTION,
    guard_command,
    ignore_command,
    rest_command,
)
from mamaev_watchdog.light import Mode
from mamaev_watchdog.link import Event, Status
from mamaev_watchdog.photo import Photo
from mamaev_watchdog.state import GuardState, load_state

HAND = np.full((120, 160), 200, np.uint8)


async def test_help_lists_guard_commands():
    for command in ("/guard", "/rest", "/ignore"):
        assert command in HELP_TEXT


async def test_guard_command_starts_and_saves(context):
    update = make_update()
    await guard_command(update, context)
    await asyncio.sleep(0)
    assert replies(update) == [GUARD_ON_TEXT]
    assert load_state(context.state.state_path)[0].guarding is True
    assert Event("guard") in context.state.eyes.messages
    assert len(context.loops) == 1


async def test_guard_twice_retakes_the_room_picture(context):
    await guard_command(make_update(), context)
    watch = context.state.watch
    for i in range(30):
        watch.check(HAND, i * 0.5, None)
    assert watch.alerted
    context.state.guard_ctx.blind_unsent = True
    update = make_update()
    await guard_command(update, context)
    assert replies(update) == [GUARD_RETAKE_TEXT]
    assert not watch.alerted
    assert context.state.guard_ctx.blind_unsent is False
    assert context.state.eyes.messages[-1] == Status(True, guarding=True, blind=False)


async def test_guard_retake_waits_before_taking_the_picture(context):
    import time

    await guard_command(make_update(), context)
    update = make_update()
    await guard_command(update, context)
    assert replies(update) == ["Already guarding. Taking a new reference picture in 10 seconds."]
    detailed = np.tile(np.arange(160, dtype=np.uint8) * 3 % 200, (120, 1))
    watch = context.state.watch
    assert watch.check(detailed, time.monotonic() + 5, None).blocked is None
    assert watch.check(detailed, time.monotonic() + 11, None).blocked is not None


async def test_rest_command_stops_and_saves(context):
    await guard_command(make_update(), context)
    update = make_update()
    await rest_command(update, context)
    assert replies(update) == [REST_TEXT]
    assert context.state.camera.stops == 1
    assert load_state(context.state.state_path)[0].guarding is False
    assert Event("rest") in context.state.eyes.messages
    assert context.state.guard_task is None


async def test_rest_with_a_hung_camera_stop_rests_then_restarts(context):
    class HangOnStop(FakeManager):
        def stop(self):
            import time

            time.sleep(0.3)
            super().stop()

    context.state.camera = HangOnStop()
    context.state.capture_timeout_s = 0.05
    await guard_command(make_update(), context)
    update = make_update()
    replied_before_restart = []
    context.state.on_capture_hang.side_effect = lambda: replied_before_restart.append(
        replies(update)
    )
    await rest_command(update, context)
    assert replied_before_restart == [[REST_TEXT]]  # like the other camera hangs
    state = load_state(context.state.state_path)[0]
    assert state.guarding is False  # the restart must not resume guarding
    assert len(state.freezes) == 1
    context.state.on_capture_hang.assert_called_once()


async def test_rest_when_resting_says_already(context):
    update = make_update()
    await rest_command(update, context)
    assert replies(update) == [REST_ALREADY_TEXT]


async def test_ignore_sets_file_and_detector(context):
    context.args = ["4,8,", "10-12"]
    update = make_update()
    await ignore_command(update, context)
    text = context.state.settings_path.read_text()
    assert "WATCHDOG_GUARD_IGNORE_CELLS=4,8,10-12\n" in text
    assert "WATCHDOG_BOT_TOKEN=1:x\n" in text
    assert replies(update) == ["Ignoring cells: 4, 8, 10-12."]
    assert context.state.detector.ignored == frozenset({4, 8, 10, 11, 12})
    assert context.state.eyes.messages == [Event("ignore")]


async def test_ignore_none_clears(context):
    context.args = ["1-4"]
    await ignore_command(make_update(), context)
    context.args = ["none"]
    update = make_update()
    await ignore_command(update, context)
    assert "WATCHDOG_GUARD_IGNORE_CELLS=\n" in context.state.settings_path.read_text()
    assert replies(update) == [IGNORE_NONE_TEXT]


async def test_ignore_bad_input_changes_nothing(context):
    before = context.state.settings_path.read_text()
    context.args = ["9,foo"]
    update = make_update()
    await ignore_command(update, context)
    assert replies(update)[0].startswith("Couldn't set ignored cells: 'foo'")
    assert context.state.settings_path.read_text() == before


IGNORE_HINT = "\nTo change: /ignore 4,8,10-12 or /ignore none"


async def test_ignore_without_cells_sends_the_grid_photo(context):
    context.state.settings_path.write_text("WATCHDOG_GUARD_IGNORE_CELLS=1-4\n")
    update = make_update()
    await ignore_command(update, context)
    update.effective_message.reply_photo.assert_awaited_once()
    caption = update.effective_message.reply_photo.await_args.kwargs["caption"]
    assert caption == "Ignored cells: 1-4" + IGNORE_HINT
    # One reaction: the eyes' photo reaction, the same as /status.
    assert context.state.eyes.messages == [Event("status")]


async def test_ignore_without_cells_and_none_ignored(context):
    update = make_update()
    await ignore_command(update, context)
    caption = update.effective_message.reply_photo.await_args.kwargs["caption"]
    assert caption == "Ignored cells: none" + IGNORE_HINT


async def test_ignore_without_cells_camera_error_still_lists_cells(context):
    class Broken(FakeManager):
        def capture(self):
            raise RuntimeError("busy")

    context.state.camera = Broken()
    context.state.settings_path.write_text("WATCHDOG_GUARD_IGNORE_CELLS=5\n")
    update = make_update()
    await ignore_command(update, context)
    assert replies(update) == ["Ignoring cells: 5.\nPhoto failed: camera error."]


async def test_ignore_without_cells_hung_camera_replies_then_restarts(context):
    class Hang(FakeManager):
        def capture(self):
            import time

            time.sleep(0.3)
            return super().capture()

    context.state.camera = Hang()
    context.state.capture_timeout_s = 0.05
    update = make_update()
    await ignore_command(update, context)
    assert replies(update) == ["Ignoring no cells.\nPhoto failed: camera error."]
    assert len(load_state(context.state.state_path)[0].freezes) == 1
    context.state.on_capture_hang.assert_called_once()


async def test_guard_with_invalid_file_cells_warns(context):
    context.state.settings_path.write_text("WATCHDOG_GUARD_IGNORE_CELLS=9,foo\n")
    update = make_update()
    await guard_command(update, context)
    assert "invalid" in replies(update)[0]
    assert context.state.guard_state.guarding is True


# -- restarts, back-online messages and freezes --------------------------------

from datetime import UTC, timedelta  # noqa: E402

from mamaev_watchdog.bot import handle_freeze, on_recovered, restore_and_greet  # noqa: E402
from mamaev_watchdog.state import save_state  # noqa: E402


def saved(context, **kw):
    save_state(context.state.state_path, GuardState(**kw))


async def test_reboot_restores_guarding_and_says_hello(context):
    saved(context, guarding=True, boot_id="old-boot")
    context.state.boot_id = "new-boot"
    await restore_and_greet(context.state, context.bot)
    await asyncio.sleep(0)
    assert context.state.guard_task is not None
    assert len(context.loops) == 1
    assert sent_texts(context) == [
        "Hello, Watchdog restarted and is back online. Guard mode is on."
    ]
    assert load_state(context.state.state_path)[0].boot_id == "new-boot"


async def test_bot_restart_on_same_boot_is_quiet_and_writes_nothing(context):
    saved(context, guarding=True, boot_id="same-boot")
    before = context.state.state_path.stat().st_mtime_ns
    context.state.boot_id = "same-boot"
    await restore_and_greet(context.state, context.bot)
    assert sent_texts(context) == []
    assert context.state.guard_task is not None  # still resumes guarding
    assert context.state.state_path.stat().st_mtime_ns == before  # no SD card write


async def test_startup_first_run_rests(context):
    context.state.boot_id = "b1"
    await restore_and_greet(context.state, context.bot)
    assert context.state.guard_task is None
    assert sent_texts(context) == ["Hello, Watchdog is online. Guard mode is off."]
    assert load_state(context.state.state_path)[0].boot_id == "b1"


async def test_startup_damaged_state_rests(context):
    context.state.state_path.write_text("{broken")
    await restore_and_greet(context.state, context.bot)
    assert context.state.guard_task is None
    assert sent_texts(context)[0].startswith(
        "Hello, Watchdog is back online. It couldn't read its saved guard mode, so it's resting."
    )


async def test_startup_pauses_after_three_freezes(context):
    now = datetime.now(UTC)
    freezes = [now - timedelta(minutes=10), now - timedelta(minutes=5), now - timedelta(seconds=30)]
    saved(context, guarding=True, freezes=freezes, boot_id="b")
    context.state.boot_id = "b"
    await restore_and_greet(context.state, context.bot)
    assert context.state.guard_task is None
    assert load_state(context.state.state_path)[0].guarding is False
    text = sent_texts(context)[0]
    assert "Watchdog restarted after the camera froze." in text
    assert "The camera keeps freezing, so guard mode is paused." in text


async def test_same_boot_restart_after_one_freeze_says_why(context):
    now = datetime.now(UTC)
    saved(context, guarding=True, freezes=[now - timedelta(seconds=30)], boot_id="b")
    context.state.boot_id = "b"
    await restore_and_greet(context.state, context.bot)
    assert context.state.guard_task is not None
    assert "Watchdog restarted after the camera froze." in sent_texts(context)[0]


async def test_same_boot_restart_with_settings_warning_says_so(context):
    context.state.ignore_warning = "Ignore list in the settings file is invalid."
    saved(context, guarding=False, boot_id="b")
    context.state.boot_id = "b"
    await restore_and_greet(context.state, context.bot)
    assert len(sent_texts(context)) == 1


async def test_startup_message_failure_does_not_crash(context):
    from telegram.error import NetworkError

    context.bot.send_message = AsyncMock(side_effect=NetworkError("offline"))
    await restore_and_greet(context.state, context.bot)  # no exception


async def test_refused_greeting_is_sent_after_the_next_good_probe(context):
    from telegram.error import NetworkError

    from mamaev_watchdog.bot import on_probe_ok

    context.bot.send_message = AsyncMock(side_effect=NetworkError("offline"))
    await restore_and_greet(context.state, context.bot)
    assert context.state.outbox.waiting == ["Hello, Watchdog is online. Guard mode is off."]
    context.bot.send_message = AsyncMock()
    await on_probe_ok(context.state, context.bot)
    assert sent_texts(context) == ["Hello, Watchdog is online. Guard mode is off."]


async def test_handle_freeze_records_then_restarts(context):
    handle_freeze(context.state)
    assert len(load_state(context.state.state_path)[0].freezes) == 1
    context.state.on_capture_hang.assert_called_once()


async def test_photo_freeze_records_freeze(context):
    from mamaev_watchdog.bot import status_command

    class Hang(FakeManager):
        def capture(self):
            import time

            time.sleep(0.3)

    context.state.camera = Hang()
    context.state.capture_timeout_s = 0.05
    await status_command(make_update(), context)
    assert len(load_state(context.state.state_path)[0].freezes) == 1
    context.state.on_capture_hang.assert_called_once()


async def test_recovery_message_mentions_missed_motion(context):
    context.state.guard_ctx = MagicMock(missed_motion=2, missed_blind=0, blind_unsent=False)
    context.state.guard_state.guarding = True
    await on_recovered(context.state, context.bot, 300)
    assert sent_texts(context) == [
        "Watchdog is back online after 5 minutes without internet. Guard mode is on. "
        "Motion was detected 2 times while offline."
    ]
    assert context.state.guard_ctx.missed_motion == 0


async def test_short_internet_outage_sends_no_message(context):
    context.state.guard_ctx = MagicMock(missed_motion=0, missed_blind=0, blind_unsent=False)
    await on_recovered(context.state, context.bot, 30)
    assert sent_texts(context) == []


async def test_short_internet_outage_with_missed_motion_sends_message(context):
    context.state.guard_ctx = MagicMock(missed_motion=1, missed_blind=0, blind_unsent=False)
    await on_recovered(context.state, context.bot, 30)
    assert "Motion was detected 1 time while offline." in sent_texts(context)[0]


async def test_guard_and_rest_are_logged(context, caplog):
    import logging

    with caplog.at_level(logging.INFO, logger="mamaev_watchdog.bot"):
        await guard_command(make_update(), context)
        await rest_command(make_update(), context)
    assert "Guard mode on" in caplog.text
    assert "Guard mode off" in caplog.text


# -- the watchdog's name ------------------------------------------------------

from mamaev_watchdog.bot import help_text, rename_command  # noqa: E402


async def test_rename_saves_name_and_uses_it(context):
    context.bot.set_my_name = AsyncMock()
    context.args = ["Front", "Door"]
    update = make_update()
    await rename_command(update, context)
    assert "WATCHDOG_NAME=Front Door\n" in context.state.settings_path.read_text()
    assert "WATCHDOG_BOT_TOKEN=1:x\n" in context.state.settings_path.read_text()
    assert context.state.name == "Front Door"
    assert replies(update) == ["Renamed to Front Door."]
    context.bot.set_my_name.assert_awaited_once_with("Front Door")


async def test_rename_without_name_shows_current(context):
    update = make_update()
    await rename_command(update, context)
    assert replies(update) == ["The name is Watchdog. To change it: /rename New Name"]


@pytest.mark.parametrize("bad", ["x" * 33])
async def test_rename_rejects_bad_names(context, bad):
    context.args = [bad]
    before = context.state.settings_path.read_text()
    update = make_update()
    await rename_command(update, context)
    assert replies(update)[0].startswith("Couldn't rename")
    assert context.state.settings_path.read_text() == before


async def test_rename_still_works_if_telegram_refuses_display_name(context):
    from telegram.error import TelegramError

    context.bot.set_my_name = AsyncMock(side_effect=TelegramError("Too many requests"))
    context.args = ["Shed"]
    update = make_update()
    await rename_command(update, context)
    assert context.state.name == "Shed"
    assert replies(update)[0].startswith("Renamed to Shed.")
    assert "Telegram" in replies(update)[0]


async def test_name_used_in_help_and_startup(context):
    context.state.name = "Front Door"
    assert help_text("Front Door").startswith("Front Door commands:")
    await restore_and_greet(context.state, context.bot)
    assert sent_texts(context) == ["Hello, Front Door is online. Guard mode is off."]


# -- final review fixes -----------------------------------------------------------

from mamaev_watchdog.bot import on_probe_ok  # noqa: E402


async def test_missed_motion_reported_after_short_drop(context):
    context.state.guard_ctx = MagicMock(missed_motion=1, missed_blind=0, blind_unsent=False)
    await on_probe_ok(context.state, context.bot)
    assert sent_texts(context) == [
        "Motion was detected 1 time while Watchdog couldn't reach Telegram, "
        "so those photos couldn't be sent."
    ]
    assert context.state.guard_ctx.missed_motion == 0


async def test_failed_recovery_message_is_retried(context):
    from telegram.error import NetworkError

    context.state.guard_ctx = MagicMock(missed_motion=0, missed_blind=0, blind_unsent=False)
    context.bot.send_message = AsyncMock(side_effect=NetworkError("offline"))
    await on_recovered(context.state, context.bot, 300)
    context.bot.send_message = AsyncMock()
    await on_probe_ok(context.state, context.bot)
    assert sent_texts(context)[0].startswith("Watchdog is back online after 5 minutes")


async def test_missed_motion_waits_while_a_notice_is_waiting(context):
    from telegram.error import NetworkError

    context.state.guard_ctx = MagicMock(missed_motion=0, missed_blind=0, blind_unsent=False)
    context.bot.send_message = AsyncMock(side_effect=NetworkError("offline"))
    await on_recovered(context.state, context.bot, 300)
    context.state.guard_ctx.missed_motion = 1  # missed after the recovery message was made
    context.bot.send_message = AsyncMock()
    await on_probe_ok(context.state, context.bot)
    assert len(sent_texts(context)) == 1
    assert sent_texts(context)[0].startswith("Watchdog is back online after 5 minutes")
    assert context.state.guard_ctx.missed_motion == 1  # reported after the next probe
    await on_probe_ok(context.state, context.bot)
    assert sent_texts(context)[1].startswith("Motion was detected 1 time while Watchdog")
    assert context.state.guard_ctx.missed_motion == 0


async def test_recovery_message_waits_behind_the_greeting(context):
    from telegram.error import NetworkError

    context.bot.send_message = AsyncMock(side_effect=NetworkError("offline"))
    await restore_and_greet(context.state, context.bot)
    context.bot.send_message = AsyncMock()
    await on_recovered(context.state, context.bot, 300)
    texts = sent_texts(context)
    assert texts[0] == "Hello, Watchdog is online. Guard mode is off."
    assert texts[1].startswith("Watchdog is back online after 5 minutes")


async def test_new_guard_session_keeps_missed_count(context):
    from mamaev_watchdog.bot import start_guarding

    context.state.guard_ctx = MagicMock(missed_motion=2, missed_blind=0, blind_unsent=False)
    await start_guarding(context.state, context.bot)
    assert context.state.guard_ctx.missed_motion == 2


# -- tamper alerts ------------------------------------------------------------------

PHOTO = Photo(jpeg=b"jpeg", mode=Mode.DAY, taken_at=datetime(2026, 12, 14, 21, 3, 5))


def blind_watch(watch):
    for i in range(30):
        watch.check(HAND, i * 0.5, None)


async def test_blind_alert_caption_and_photo(context):
    from mamaev_watchdog.bot import start_guarding

    context.bot.send_photo = AsyncMock()
    await start_guarding(context.state, context.bot)
    sent = await context.state.guard_ctx.send_tamper("blind", PHOTO)
    assert sent is True
    call = context.bot.send_photo.await_args
    assert call.kwargs["chat_id"] == OWNER
    assert call.kwargs["photo"] == b"jpeg"
    assert call.kwargs["caption"] == (
        "Watchdog: camera view blocked, something is covering or blinding the camera, "
        "14 Dec 2026 21:03:05"
    )


async def test_tamper_without_photo_sends_text(context):
    from mamaev_watchdog.bot import start_guarding

    await start_guarding(context.state, context.bot)
    assert await context.state.guard_ctx.send_tamper("sees", None) is True
    text = sent_texts(context)[0]
    assert text.startswith("Watchdog: camera view clear again, ")
    assert SEES_CAPTION.startswith("{name}: camera view clear again")
    assert BLIND_CAPTION.startswith("{name}: camera view blocked")


async def test_tamper_send_failure_returns_false(context):
    from telegram.error import NetworkError

    from mamaev_watchdog.bot import start_guarding

    context.bot.send_photo = AsyncMock(side_effect=NetworkError("offline"))
    await start_guarding(context.state, context.bot)
    assert await context.state.guard_ctx.send_tamper("blind", PHOTO) is False


async def test_rest_while_blind_starts_clean_next_time(context):
    await guard_command(make_update(), context)
    blind_watch(context.state.watch)
    context.state.guard_ctx.missed_blind = 1
    await rest_command(make_update(), context)
    assert not context.state.watch.alerted
    assert context.state.eyes.messages[-1] == Status(True, guarding=False, blind=False)
    await guard_command(make_update(), context)
    ctx = context.state.guard_ctx
    assert ctx.blind_unsent is False
    assert ctx.missed_blind == 1


async def test_ignore_updates_the_scene_watch_too(context):
    context.args = ["1-2"]
    await ignore_command(make_update(), context)
    assert context.state.watch.ignored == frozenset({1, 2})


async def test_probe_ok_retries_unsent_blind_alert(context):
    from mamaev_watchdog.bot import start_guarding

    context.bot.send_photo = AsyncMock()
    await start_guarding(context.state, context.bot)
    ctx = context.state.guard_ctx
    blind_watch(ctx.watch)
    ctx.blind_unsent = True
    await on_probe_ok(context.state, context.bot)
    await context.state.blind_retry_task
    context.bot.send_photo.assert_awaited_once()
    assert ctx.blind_unsent is False


async def test_probe_ok_does_not_wait_for_the_late_blind_photo(context):
    import time as time_module

    from mamaev_watchdog.bot import start_guarding

    class SlowCamera(FakeManager):
        def capture(self):
            time_module.sleep(0.3)
            return super().capture()

    context.state.camera = SlowCamera()
    context.bot.send_photo = AsyncMock()
    await start_guarding(context.state, context.bot)
    ctx = context.state.guard_ctx
    blind_watch(ctx.watch)
    ctx.blind_unsent = True
    await asyncio.wait_for(on_probe_ok(context.state, context.bot), 0.1)
    await context.state.blind_retry_task
    context.bot.send_photo.assert_awaited_once()


async def test_missed_notice_mentions_motion_and_blocked_camera(context):
    context.state.guard_ctx = MagicMock(missed_motion=1, missed_blind=2, blind_unsent=False)
    await on_probe_ok(context.state, context.bot)
    assert sent_texts(context) == [
        "Motion was detected 1 time while Watchdog couldn't reach Telegram, "
        "so those photos couldn't be sent. "
        "The camera was blocked 2 times while Watchdog couldn't reach Telegram."
    ]
    assert context.state.guard_ctx.missed_motion == 0
    assert context.state.guard_ctx.missed_blind == 0


async def test_short_outage_with_missed_blind_is_announced(context):
    context.state.guard_ctx = MagicMock(missed_motion=0, missed_blind=1, blind_unsent=False)
    await on_recovered(context.state, context.bot, 20)
    assert "The camera was blocked 1 time while offline." in sent_texts(context)[0]
    assert context.state.guard_ctx.missed_blind == 0


async def test_new_boot_not_trusted_when_boot_id_cannot_be_saved(context, monkeypatch):
    import mamaev_watchdog.bot as bot_module

    def fail(*a, **k):
        raise OSError("read-only file system")

    monkeypatch.setattr(bot_module, "save_state", fail)
    context.state.boot_id = "new-boot"
    await restore_and_greet(context.state, context.bot)
    assert context.state.new_boot is False


# -- Review fixes: waiting notices, /rest and a dead guard task ---------------------------

from mamaev_watchdog.bot import _send_status, flush_outbox  # noqa: E402


async def test_recovery_message_keeps_a_waiting_snooze_summary(context):
    context.state.guard_ctx = MagicMock(missed_motion=0, missed_blind=0, blind_unsent=False)
    context.state.outbox.add_notice("Snooze over. Held back: 2 motion alerts.")
    await on_recovered(context.state, context.bot, 300)
    texts = sent_texts(context)
    assert len(texts) == 1
    assert texts[0].startswith("Snooze over. Held back: 2 motion alerts. ")
    assert "back online after 5 minutes" in texts[0]
    assert context.state.outbox.waiting == []


async def test_notice_added_while_one_is_being_sent_is_kept(context):
    from telegram.error import NetworkError

    outbox = context.state.outbox
    outbox.add_notice("First.")
    calls = []

    async def send_message(**kwargs):
        calls.append(kwargs["text"])
        if len(calls) == 1:
            outbox.add_notice("Later.")  # the snooze timer adds a notice meanwhile
        else:
            raise NetworkError("offline")  # Telegram drops again before "Later." goes out

    context.bot.send_message = AsyncMock(side_effect=send_message)
    await flush_outbox(context.state, context.bot)
    assert calls == ["First.", "Later."]
    assert outbox.waiting == ["Later."]


async def test_rest_cancels_a_blind_alert_retry(context):
    await guard_command(make_update(), context)
    retry = asyncio.create_task(asyncio.sleep(3600))
    context.state.blind_retry_task = retry
    await rest_command(make_update(), context)
    await asyncio.sleep(0)
    assert retry.cancelled()


async def test_guard_task_that_dies_restarts_the_bot(context):
    async def broken_loop(ctx):
        raise RuntimeError("bug in the guard loop")

    context.state.guard_loop = broken_loop
    await guard_command(make_update(), context)
    for _ in range(3):
        await asyncio.sleep(0)
    context.state.on_capture_hang.assert_called_once()


async def test_cancelled_guard_task_does_not_restart_the_bot(context):
    await guard_command(make_update(), context)
    await rest_command(make_update(), context)
    for _ in range(3):
        await asyncio.sleep(0)
    context.state.on_capture_hang.assert_not_called()


async def test_failing_camera_shows_as_blind_on_the_eyes(context):
    await guard_command(make_update(), context)
    context.state.guard_ctx.camera_failing = True
    _send_status(context.state)
    assert context.state.eyes.messages[-1].blind is True


async def test_status_says_when_the_camera_is_not_working(context):
    from mamaev_watchdog.bot import status_command

    await guard_command(make_update(), context)
    context.state.guard_ctx.camera_failing = True
    update = make_update()
    await status_command(update, context)
    caption = update.effective_message.reply_photo.await_args.kwargs["caption"]
    assert "Guard: on, camera not working" in caption


# -- Review fix: a message Telegram refuses for good doesn't block the outbox ---------

from telegram.error import BadRequest, Forbidden, NetworkError  # noqa: E402


@pytest.mark.parametrize("error", [BadRequest("Message is too long"), Forbidden("blocked")])
async def test_message_telegram_refuses_for_good_is_dropped(context, caplog, error):
    context.state.outbox.add_notice("Too long.")
    context.state.outbox.add("SD card almost full.")
    context.bot.send_message = AsyncMock(side_effect=[error, None])
    await flush_outbox(context.state, context.bot)
    assert sent_texts(context) == ["Too long.", "SD card almost full."]
    assert context.state.outbox.waiting == []
    assert any(r.levelname == "ERROR" and str(error) in r.getMessage() for r in caplog.records)


async def test_network_error_keeps_the_message_and_logs_why(context, caplog):
    context.state.outbox.add_notice("Back online.")
    context.bot.send_message = AsyncMock(side_effect=NetworkError("no route"))
    await flush_outbox(context.state, context.bot)
    assert context.state.outbox.waiting == ["Back online."]
    assert any("no route" in r.getMessage() for r in caplog.records)
