"""Telegram bot: commands, owner-only access and the photo reply."""

import asyncio
import contextlib
import logging
import os
import time
from datetime import UTC, datetime, timedelta

from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    Update,
)
from telegram.constants import ChatAction, ChatType
from telegram.error import BadRequest, Forbidden, TelegramError
from telegram.ext import (
    Application,
    ApplicationBuilder,
    ApplicationHandlerStop,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    TypeHandler,
    filters,
)

from mamaev_watchdog.alerts import format_alert
from mamaev_watchdog.cells import CELL_COUNT, CellsError, format_cells, parse_cells
from mamaev_watchdog.config import Config
from mamaev_watchdog.grid import draw_grid, grid_caption
from mamaev_watchdog.guard import START_DELAY_S, GuardContext, GuardLogic, retry_blind_alert
from mamaev_watchdog.health import heartbeat
from mamaev_watchdog.link import Event, EyesSender, Status
from mamaev_watchdog.names import DEFAULT_NAME, NAME_KEY, InvalidName, clean_name
from mamaev_watchdog.online import recovery_message, startup_message
from mamaev_watchdog.photo import ManagedCamera, Photo
from mamaev_watchdog.pi_health import Readings
from mamaev_watchdog.runtime import STATE_KEY, BotState, bot_state, new_bot_state
from mamaev_watchdog.settings_file import read_value, update_value
from mamaev_watchdog.snooze import Held
from mamaev_watchdog.state import (
    FREEZE_LIMIT,
    load_state,
    recent_freezes,
    record_freeze,
    save_state,
)
from mamaev_watchdog.status import status_caption

logger = logging.getLogger(__name__)


def help_text(name: str) -> str:
    return (
        f"{name} commands:\n"
        "/status - status and a photo now\n"
        "/guard - watch for motion and send photos\n"
        "/rest - stop watching, camera off\n"
        "/ignore - photo with the numbered grid, or set ignored cells, like /ignore 4,8,10-12\n"
        "/rename - show or change the name, like /rename Front Door\n"
        "/help - show this list"
    )


def unknown_text(name: str) -> str:
    return "Unknown command.\n\n" + help_text(name)


HELP_TEXT = help_text(DEFAULT_NAME)
UNKNOWN_TEXT = unknown_text(DEFAULT_NAME)
COMMANDS: list[tuple[str, str]] = [
    ("status", "Status and a photo now"),
    ("guard", "Watch for motion"),
    ("rest", "Stop watching"),
    ("ignore", "Grid photo, or set ignored cells"),
    ("rename", "Show or change the name"),
    ("help", "Show commands"),
]
GUARD_ON_TEXT = "Guarding. Watching for motion in 10 seconds."
GUARD_RETAKE_TEXT = "Already guarding. Taking a new reference picture in 10 seconds."
REST_TEXT = "Resting. Camera off."
REST_ALREADY_TEXT = "Already resting."
IGNORE_SET_TEXT = "Ignoring cells: {cells}."
IGNORE_NONE_TEXT = "Ignoring no cells."
IGNORE_BAD_TEXT = "Couldn't set ignored cells: {error}. Example: /ignore 4,8,10-12"
IGNORE_FILE_BAD_TEXT = " Ignore list in the settings file is invalid: {error}. Using: {cells}."
MOTION_CAPTION = "{name}: motion detected, {time}"
BLIND_CAPTION = "{name}: camera view blocked, something is covering or blinding the camera, {time}"
SEES_CAPTION = "{name}: camera view clear again, {time}"
TIME_FORMAT = "%d %b %Y %H:%M:%S"
IGNORE_KEY = "WATCHDOG_GUARD_IGNORE_CELLS"
FROZE_RECENTLY_S = 120.0  # a freeze this recent means this start is a freeze restart
QUIET_OFFLINE_S = 60.0  # shorter outages (deploys, quick restarts) aren't announced


async def access_guard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Stop every update that isn't the allowed user in their private chat with the bot.

    The private-chat check matters: if the bot were added to a group, a reply there
    would show the photo to everyone in the group. Strangers get no reply.
    """
    allowed = bot_state(context).allowed_user_id
    user = update.effective_user
    chat = update.effective_chat
    if (
        user is not None
        and chat is not None
        and chat.type == ChatType.PRIVATE
        and user.id == allowed
        and chat.id == allowed
    ):
        return
    logger.info(
        "Ignored update from user %s in chat %s",
        user.id if user else "unknown",
        chat.id if chat else "unknown",
    )
    if user is not None and user.id != allowed:
        await _report_stranger(context, user.id, user.username, user.full_name, allowed)
    raise ApplicationHandlerStop


async def _report_stranger(
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    username: str | None,
    name: str | None,
    owner_id: int,
) -> None:
    """Make the eyes squint and, at most once an hour per stranger, alert the owner."""
    state = bot_state(context)
    state.eyes.send(Event("stranger"))
    attempts = state.alerts.record(user_id, time.monotonic())
    if attempts is None:
        return
    try:
        await context.bot.send_message(
            chat_id=owner_id,
            text=format_alert(user_id, username, name, attempts, state.name),
        )
    except TelegramError:
        logger.exception("Could not send the stranger alert")


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state = bot_state(context)
    state.eyes.send(Event("help"))
    await update.effective_message.reply_text(help_text(state.name))


async def unknown(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state = bot_state(context)
    state.eyes.send(Event("unknown"))
    await update.effective_message.reply_text(unknown_text(state.name))


STATUS_PHOTO_FAILED = "Photo failed: camera error."


async def _reply(update: Update, text: str) -> None:
    """Reply to a command or a button tap. A tap on an old alert has no message any more
    (Telegram sends it as inaccessible), so fall back to the chat itself."""
    if update.effective_message is not None:
        await update.effective_message.reply_text(text)
    else:
        await update.effective_chat.send_message(text)


async def _reply_photo(update: Update, jpeg: bytes, caption: str) -> None:
    if update.effective_message is not None:
        await update.effective_message.reply_photo(photo=jpeg, caption=caption)
    else:
        await update.effective_chat.send_photo(photo=jpeg, caption=caption)


async def _capture(update: Update, state: BotState) -> tuple[Photo | None, bool]:
    """Take one photo for a command, in a thread with a timeout.

    Returns the photo (None if the camera failed) and whether the camera hung. A hung
    camera needs handle_freeze, which restarts the bot: call it after the reply.
    """
    timeout = state.capture_timeout_s
    await update.effective_chat.send_action(ChatAction.UPLOAD_PHOTO)
    # Telegram updates are handled one at a time by default, so this lock only
    # matters if concurrent updates are turned on. Keep it: it costs nothing.
    async with state.capture_lock:
        try:
            photo = await asyncio.wait_for(asyncio.to_thread(state.camera.capture), timeout)
        except TimeoutError:
            logger.error("Camera capture hung for over %s s, restarting", timeout)
            return None, True
        except Exception:
            logger.exception("Camera capture failed")
            return None, False
    return photo, False


async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """The Pi's status as the caption of a fresh photo (or as text if the camera fails)."""
    state = bot_state(context)
    state.eyes.send(Event("status"))  # the eyes react while the photo is taken
    photo, hung = await _capture(update, state)
    readings = await read_pi(state)
    guarding = state.guard_state.guarding
    ctx = state.guard_ctx
    if photo is not None:
        lux, mode = photo.lux, photo.mode.value
    else:
        lux, mode = state.camera.light(), None
    caption = status_caption(
        name=state.name,
        now=datetime.now(),
        readings=readings,
        problems=state.health_watch.problems(readings),
        guarding=guarding,
        blind=_blind(state),
        telegram_ok=state.health.is_ok(time.monotonic()),
        lux=lux,
        mode=mode,
        last_motion=ctx.last_motion_at if guarding and ctx is not None else None,
        camera_failing=_camera_failing(state),
    )
    try:
        if photo is not None:
            logger.info("Sending status with a %s photo", photo.mode.value)
            await _reply_photo(update, photo.jpeg, caption)
        else:
            await _reply(update, caption + "\n" + STATUS_PHOTO_FAILED)
    finally:
        if hung:
            handle_freeze(state)


# -- guard mode ---------------------------------------------------------------


def _ignore_text(cells: frozenset[int]) -> str:
    return IGNORE_SET_TEXT.format(cells=format_cells(cells)) if cells else IGNORE_NONE_TEXT


def _apply_ignored(state: BotState, cells: frozenset[int]) -> None:
    """Use a new set of ignored cells for motion and the tamper check."""
    state.ignored = cells
    state.detector.set_ignored(cells)
    state.watch.set_ignored(cells)


def _reload_ignored(state: BotState) -> str:
    """Re-read the ignore list from the settings file. Returns a warning or ''."""
    raw = read_value(state.settings_path, IGNORE_KEY) or ""
    try:
        cells = parse_cells(raw)
    except CellsError as error:
        current = state.ignored
        logger.warning("Invalid %s in the settings file: %s", IGNORE_KEY, error)
        return IGNORE_FILE_BAD_TEXT.format(error=error, cells=format_cells(current))
    _apply_ignored(state, cells)
    return ""


def _save_guarding(state: BotState, guarding: bool) -> None:
    saved = state.guard_state
    if saved.guarding == guarding and state.state_path.exists():
        return  # unchanged: no SD card write
    saved.guarding = guarding
    try:
        save_state(state.state_path, saved)
    except OSError:
        logger.exception("Could not save the guard state")


async def start_guarding(state: BotState, bot) -> None:
    """Start the camera loop (the loop opens the camera) and remember guard mode."""
    owner = state.allowed_user_id

    async def send_burst(photos: list[Photo], cell: int = 0) -> bool:
        if state.snooze.hold_motion():
            logger.info("Motion while snoozed: photos held back")
            return True
        caption = MOTION_CAPTION.format(
            name=state.name,
            time=f"{photos[0].taken_at:{TIME_FORMAT}}",
        )
        media = [
            InputMediaPhoto(p.jpeg, caption=caption if i == 0 else None)
            for i, p in enumerate(photos)
        ]
        try:
            await bot.send_media_group(chat_id=owner, media=media)
        except TelegramError:
            logger.exception("Could not send the motion photos")
            return False
        if not 1 <= cell <= CELL_COUNT:
            return True  # no cell to offer
        try:  # an album can't carry buttons, so they follow it
            await bot.send_message(
                chat_id=owner,
                text=MOTION_CELL_TEXT.format(cell=cell),
                reply_markup=motion_buttons(cell, state.snooze.length_s),
            )
        except TelegramError:
            logger.exception("Could not send the motion buttons")
        return True

    async def send_tamper(kind: str, photo: Photo | None) -> bool:
        blind = kind == "blind"
        if state.snooze.hold_tamper(blind):  # a held blind holds back its "can see again" too
            if blind:
                logger.info("Camera blocked while snoozed: alert held back")
            else:
                logger.info("Camera sees again while snoozed: message held back")
            return True
        caption = (BLIND_CAPTION if blind else SEES_CAPTION).format(
            name=state.name,
            time=f"{(photo.taken_at if photo else datetime.now()):{TIME_FORMAT}}",
        )
        extra = {"reply_markup": tamper_buttons(state.snooze.length_s)} if blind else {}
        try:
            if photo is not None:
                await bot.send_photo(chat_id=owner, photo=photo.jpeg, caption=caption, **extra)
            else:
                await bot.send_message(chat_id=owner, text=caption, **extra)
            return True
        except TelegramError:
            logger.exception("Could not send the tamper alert")
            return False

    async def notify(text: str) -> None:
        try:
            await bot.send_message(chat_id=owner, text=text)
        except TelegramError:
            logger.exception("Could not send: %s", text)

    state.detector.reset()
    state.watch.reset()
    ctx = GuardContext(
        camera=state.camera,
        detector=state.detector,
        logic=GuardLogic(started=time.monotonic()),
        check_seconds=state.check_seconds,
        send_burst=send_burst,
        notify=notify,
        eyes=state.eyes,
        on_freeze=lambda: handle_freeze(state),
        watch=state.watch,
        send_tamper=send_tamper,
        on_blind_change=lambda blind: _send_status(state),
    )
    previous = state.guard_ctx
    if previous is not None:
        ctx.missed_motion = previous.missed_motion  # not reported yet: keep the count
        ctx.missed_blind = previous.missed_blind
    state.guard_ctx = ctx
    task = asyncio.create_task(state.guard_loop(ctx))
    task.add_done_callback(lambda done: _guard_task_done(state, done))
    state.guard_task = task
    _save_guarding(state, True)


async def _cancel(task: asyncio.Task | None) -> None:
    if task is not None:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task


def _guard_task_done(state: BotState, task: asyncio.Task) -> None:
    """A guard loop that died from a bug would leave the bot looking like it guards: restart."""
    if task.cancelled() or task.exception() is None or state.guard_task is not task:
        return
    logger.error("Guard loop stopped by an error, restarting", exc_info=task.exception())
    handle_freeze(state)


async def stop_guarding(state: BotState) -> bool:
    """Stop guarding and turn the camera off. Returns True if the camera hung while stopping:
    then the caller restarts the bot with handle_freeze, after its reply."""
    state.snooze.end()  # first: the timer must not fire while the camera stops
    task, state.guard_task = state.guard_task, None
    await _cancel(task)
    task, state.blind_retry_task = state.blind_retry_task, None  # no late blocked alert
    await _cancel(task)
    timeout = state.capture_timeout_s
    hung = False
    try:
        await asyncio.wait_for(asyncio.to_thread(state.camera.stop), timeout)
    except TimeoutError:
        logger.error("Camera stop hung for over %s s, restarting", timeout)
        hung = True
    except Exception:
        logger.exception("Could not stop the camera cleanly")
    _save_guarding(state, False)  # first: the restart must not resume guarding
    state.watch.reset()
    _send_status(state)  # the eyes stop showing a blind camera
    return hung


# -- alert buttons and snooze ----------------------------------------------------

MOTION_CELL_TEXT = "Motion in cell {cell}."
SNOOZED_TEXT = "Snoozed until {until}. Guard is still on."
NOT_GUARDING_TEXT = "Not guarding, nothing to snooze."
SNOOZE_OVER_TEXT = "Snooze over. {held}"
UNKNOWN_BUTTON_TEXT = "Unknown button."
STILL_BLIND_TEXT = "The camera view is still blocked."


def _common_buttons() -> list[list[InlineKeyboardButton]]:
    return [
        [
            InlineKeyboardButton("Rest", callback_data="rest"),
            InlineKeyboardButton("Status", callback_data="status"),
        ]
    ]


def _snooze_label(snooze_s: float) -> str:
    return f"Snooze {snooze_s / 60:g} min"


def motion_buttons(cell: int, snooze_s: float) -> InlineKeyboardMarkup:
    rows = _common_buttons()
    rows.append(
        [
            InlineKeyboardButton(_snooze_label(snooze_s), callback_data="snooze"),
            InlineKeyboardButton(f"Ignore cell {cell}", callback_data=f"ignore:{cell}"),
        ]
    )
    return InlineKeyboardMarkup(rows)


def tamper_buttons(snooze_s: float) -> InlineKeyboardMarkup:
    rows = _common_buttons()
    rows.append([InlineKeyboardButton(_snooze_label(snooze_s), callback_data="snooze")])
    return InlineKeyboardMarkup(rows)


def _held_text(held: Held) -> str:
    parts = []
    if held.motion:
        parts.append("1 motion alert" if held.motion == 1 else f"{held.motion} motion alerts")
    if held.blocked:
        parts.append(f"{held.blocked} camera blocked")
    return f"Held back: {', '.join(parts)}." if parts else "Nothing happened."


async def _snooze_over(state: BotState, bot, held: Held) -> None:
    text = SNOOZE_OVER_TEXT.format(held=_held_text(held))
    if held.blind_open and state.watch.alerted:
        text += " " + STILL_BLIND_TEXT  # no new alert will come while it stays blind
    logger.info(text)
    state.outbox.add_notice(text)
    await flush_outbox(state, bot)


def snooze(state: BotState, bot) -> str:
    """Hold back motion and tamper alerts while guarding. Returns the reply.

    Pressing Snooze again restarts the time but keeps what was already held back.
    """
    if state.guard_task is None:
        return NOT_GUARDING_TEXT
    length = state.snooze.length_s
    state.snooze.start(lambda held: _snooze_over(state, bot, held))
    until = datetime.now() + timedelta(seconds=length)
    logger.info("Alerts snoozed for %g min", length / 60)
    return SNOOZED_TEXT.format(until=f"{until:%H:%M}")


async def guard_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state = bot_state(context)
    state.eyes.send(Event("guard"))
    warning = _reload_ignored(state)
    if state.guard_task is not None:
        # Re-aimed camera or a bad reference picture: retake it once the owner has stepped away.
        state.watch.reset(not_before=time.monotonic() + START_DELAY_S)
        ctx = state.guard_ctx
        if ctx is not None:
            ctx.blind_unsent = False
        _send_status(state)
        logger.info("Guard mode already on: taking a new reference picture")
        await update.effective_message.reply_text(GUARD_RETAKE_TEXT + warning)
        return
    await start_guarding(state, context.bot)
    logger.info("Guard mode on (ignored cells: %s)", format_cells(state.ignored))
    await update.effective_message.reply_text(GUARD_ON_TEXT + warning)


async def rest_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state = bot_state(context)
    state.eyes.send(Event("rest"))
    if state.guard_task is None:
        await _reply(update, REST_ALREADY_TEXT)
        return
    hung = await stop_guarding(state)
    logger.info("Guard mode off")
    try:
        await _reply(update, REST_TEXT)
    finally:
        if hung:
            handle_freeze(state)


async def ignore_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state = bot_state(context)
    text = ",".join(context.args or [])
    if not text.strip():
        await _send_grid(update, context)
        return
    state.eyes.send(Event("ignore"))
    try:
        cells = parse_cells(text)
    except CellsError as error:
        await update.effective_message.reply_text(IGNORE_BAD_TEXT.format(error=error))
        return
    value = format_cells(cells).replace(" ", "") if cells else ""
    try:
        update_value(state.settings_path, IGNORE_KEY, value)
    except OSError:
        logger.exception("Could not update the settings file")
        await update.effective_message.reply_text("Couldn't save the settings file, see logs.")
        return
    _apply_ignored(state, cells)
    logger.info("Ignored cells set to: %s", format_cells(cells))
    await update.effective_message.reply_text(_ignore_text(cells))


def add_ignored(state: BotState, cell: int) -> str:
    """Add one cell to the ignore list (the settings line /ignore edits). Returns the reply."""
    warning = _reload_ignored(state)
    cells = state.ignored
    if cell in cells:
        return _ignore_text(cells) + warning
    cells = cells | {cell}
    try:
        update_value(state.settings_path, IGNORE_KEY, format_cells(cells).replace(" ", ""))
    except OSError:
        logger.exception("Could not update the settings file")
        return "Couldn't save the settings file, see logs."
    _apply_ignored(state, cells)
    logger.info("Ignored cells set to: %s (button)", format_cells(cells))
    return _ignore_text(cells) + warning  # the invalid line was replaced: say so


async def button_tap(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """A tap on an alert button. access_guard has already checked it's the owner."""
    query = update.callback_query
    await query.answer()  # stop the button's spinner straight away
    data = query.data or ""
    state = bot_state(context)
    if data == "rest":
        await rest_command(update, context)
    elif data == "status":
        await status_command(update, context)
    elif data == "snooze":
        await _reply(update, snooze(state, context.bot))
    elif data.startswith("ignore:") and data[7:].isdigit() and 1 <= int(data[7:]) <= CELL_COUNT:
        state.eyes.send(Event("ignore"))
        await _reply(update, add_ignored(state, int(data[7:])))
    else:
        logger.warning("Unknown button data: %r", data)
        await _reply(update, UNKNOWN_BUTTON_TEXT)


IGNORE_HINT = "\nTo change: /ignore 4,8,10-12 or /ignore none"


async def _send_grid(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/ignore on its own: a photo with the numbered grid and the ignored cells shaded."""
    state = bot_state(context)
    state.eyes.send(Event("status"))  # the eyes' photo reaction, as for /status
    warning = _reload_ignored(state)
    photo, hung = await _capture(update, state)
    if photo is None:
        try:
            await _reply(update, _ignore_text(state.ignored) + "\n" + STATUS_PHOTO_FAILED)
        finally:
            if hung:
                handle_freeze(state)
        return
    jpeg = await asyncio.to_thread(draw_grid, photo.jpeg, state.ignored)
    caption = grid_caption(state.ignored) + warning + IGNORE_HINT
    await _reply_photo(update, jpeg, caption)


# -- restarts -----------------------------------------------------------------


def handle_freeze(state: BotState) -> None:
    """Remember the freeze, then restart: a frozen camera only clears on restart."""
    saved = state.guard_state
    record_freeze(saved, datetime.now(UTC))
    try:
        save_state(state.state_path, saved)
    except OSError:
        logger.exception("Could not save the camera freeze")
    state.on_capture_hang()


async def restore_and_greet(state: BotState, bot) -> None:
    """Load the saved guard mode, say hello if needed and start guarding again.

    Quiet for a bot-only restart on the same boot (a deploy), unless something needs
    the owner's attention. A new boot ID means the Pi itself restarted: always said.
    The state file is only written when something changed, to spare the SD card.
    """
    saved, problem = load_state(state.state_path)
    now = datetime.now(UTC)
    froze = bool(saved.freezes) and (now - saved.freezes[-1]).total_seconds() <= FROZE_RECENTLY_S
    paused = froze and saved.guarding and recent_freezes(saved, now) >= FREEZE_LIMIT
    if paused:
        saved.guarding = False
    warnings = [w for w in (state.ignore_warning, state.name_warning) if w]
    boot_id = state.boot_id
    rebooted = boot_id is not None and saved.boot_id is not None and boot_id != saved.boot_id
    new_boot = boot_id is not None and boot_id != saved.boot_id
    # The first health check reports dips "since the Pi started" only after a real reboot,
    # and only if the boot ID is saved: on a read-only card every restart would look new.
    state.new_boot = False
    announce = problem is not None or froze or paused or rebooted or bool(warnings)
    if new_boot:
        saved.boot_id = boot_id
    state.guard_state = saved
    if new_boot or paused or problem is not None:
        try:
            save_state(state.state_path, saved)
            state.new_boot = new_boot
        except OSError:
            logger.exception("Could not save the guard state")
    if not announce:
        logger.info("Restarted on the same boot, not announced")
    else:
        text = startup_message(
            problem,
            saved.guarding,
            rebooted,
            froze,
            paused,
            warnings,
            name=state.name,
        )
        state.outbox.add(text)  # first in line: waits for Telegram if refused
        await flush_outbox(state, bot)
    if saved.guarding:
        await start_guarding(state, bot)


async def on_recovered(state: BotState, bot, offline_s: float) -> None:
    ctx = state.guard_ctx
    missed = ctx.missed_motion if ctx is not None else 0
    missed_blind = ctx.missed_blind if ctx is not None else 0
    if offline_s < QUIET_OFFLINE_S and missed == 0 and missed_blind == 0:
        logger.info("Internet back after %.0f s, not announced", offline_s)
        return
    text = recovery_message(
        round(offline_s / 60),
        state.guard_state.guarding,
        missed,
        name=state.name,
        missed_blind=missed_blind,
    )
    if ctx is not None:
        ctx.missed_motion = 0  # now part of the message
        ctx.missed_blind = 0
    state.outbox.add_notice(text)
    await flush_outbox(state, bot)


MISSED_MOTION_TEXT = (
    "Motion was detected {times} while {name} couldn't reach Telegram, "
    "so those photos couldn't be sent."
)
MISSED_BLIND_TEXT = "The camera was blocked {times} while {name} couldn't reach Telegram."


async def flush_outbox(state: BotState, bot) -> None:
    """Send what waits for Telegram. A refused message waits for the next good probe."""

    async def send(text: str) -> bool:
        try:
            await bot.send_message(chat_id=state.allowed_user_id, text=text)
            return True
        except (BadRequest, Forbidden) as error:
            # Telegram will never take it: dropped, so it can't hold up everything behind it.
            logger.error("Dropped a message Telegram refused: %s", error)
            return True
        except TelegramError as error:
            logger.warning("Could not send a message yet (%s), will retry later", error)
            return False

    await state.outbox.flush(send)


# -- Pi health ------------------------------------------------------------------

UNKNOWN_READINGS = Readings(None, None, None, None, None, None, None)


async def read_pi(state: BotState) -> Readings:
    """Read the Pi's health in a thread, giving up (all unknown) if it hangs."""
    timeout = state.pi_read_timeout_s
    try:
        return await asyncio.wait_for(asyncio.to_thread(state.pi_reader.read), timeout)
    except TimeoutError:
        logger.warning("Reading the Pi's health took over %s s, treating it as unknown", timeout)
        return UNKNOWN_READINGS


async def run_health_check(state: BotState, bot) -> None:
    """One health check: read the Pi, send a message for each problem that appeared or cleared."""
    watch = state.health_watch
    watch.rename(state.name)
    readings = await read_pi(state)
    for event in watch.check_events(readings, new_boot=state.new_boot):
        state.outbox.add_health(*event)
    await flush_outbox(state, bot)


async def health_loop(state: BotState, bot, sleep=asyncio.sleep) -> None:
    """Check the Pi's health now, then every health_check_s seconds."""
    while True:
        try:
            await run_health_check(state, bot)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Health check failed")
        await sleep(state.health_check_s)


async def on_probe_ok(state: BotState, bot) -> None:
    """After every successful Telegram probe: send anything that couldn't be sent before."""
    outbox = state.outbox
    ctx = state.guard_ctx
    retry = state.blind_retry_task
    if ctx is not None and ctx.blind_unsent and (retry is None or retry.done()):
        # Its own task: a slow camera must never hold up the heartbeat (and the eyes' status).
        state.blind_retry_task = asyncio.create_task(retry_blind_alert(ctx))
    # Only when no notice waits: a waiting recovery message already carries the counts.
    if not outbox.has_notice and ctx is not None:
        name = state.name
        parts = []
        for count, template in (
            (ctx.missed_motion, MISSED_MOTION_TEXT),
            (ctx.missed_blind, MISSED_BLIND_TEXT),
        ):
            if count > 0:
                parts.append(template.format(times=_times(count), name=name))
        ctx.missed_motion = ctx.missed_blind = 0
        if parts:
            outbox.add_notice(" ".join(parts))
    await flush_outbox(state, bot)


def _times(count: int) -> str:
    return "1 time" if count == 1 else f"{count} times"


def _camera_failing(state: BotState) -> bool:
    ctx = state.guard_ctx
    return bool(state.guard_state.guarding and ctx is not None and ctx.camera_failing)


def _blind(state: BotState) -> bool:
    """For the eyes: guarding but not seeing, from a blocked view or a failing camera."""
    blocked = state.watch.alerted
    return bool(state.guard_state.guarding and blocked) or _camera_failing(state)


def _send_status(state: BotState, lux: float | None = None) -> None:
    """Tell the eyes about a change now, not at the next heartbeat."""
    ok = state.health.is_ok(time.monotonic())
    guarding = state.guard_state.guarding
    state.eyes.send(Status(ok, guarding=guarding, light=lux, blind=_blind(state)))


RENAMED_TEXT = "Renamed to {name}."
RENAME_SHOW_TEXT = "The name is {name}. To change it: /rename New Name"
RENAME_BAD_TEXT = "Couldn't rename: {error}. Example: /rename Front Door"
RENAME_TELEGRAM_TEXT = " Telegram didn't accept the new display name right now ({error})."


def _load_name(state: BotState) -> str:
    """Read the name from the settings file. Returns a warning or ''."""
    raw = read_value(state.settings_path, NAME_KEY)
    if raw is None:
        state.name = DEFAULT_NAME
        return ""
    try:
        state.name = clean_name(raw)
        return ""
    except InvalidName as error:
        state.name = DEFAULT_NAME
        return f"{NAME_KEY} in the settings file is invalid ({error}), using {DEFAULT_NAME}."


async def rename_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state = bot_state(context)
    raw = " ".join(context.args or [])
    if not raw.strip():
        await update.effective_message.reply_text(RENAME_SHOW_TEXT.format(name=state.name))
        return
    try:
        name = clean_name(raw)
    except InvalidName as error:
        await update.effective_message.reply_text(RENAME_BAD_TEXT.format(error=error))
        return
    try:
        update_value(state.settings_path, NAME_KEY, name)
    except OSError:
        logger.exception("Could not update the settings file")
        await update.effective_message.reply_text("Couldn't save the settings file, see logs.")
        return
    state.name = name
    logger.info("Renamed to %s", name)
    reply = RENAMED_TEXT.format(name=name)
    try:
        await context.bot.set_my_name(name)
    except TelegramError as error:
        logger.warning("Telegram refused the new display name: %s", error)
        reply += RENAME_TELEGRAM_TEXT.format(error=error)
    await update.effective_message.reply_text(reply)


def _exit_for_restart() -> None:
    """Exit so systemd restarts the bot with a fresh camera.

    A hung capture thread can't be cancelled, so a normal shutdown would wait for
    it forever. os._exit skips that. Exit code 1 triggers Restart=on-failure.
    """
    logging.shutdown()
    os._exit(1)


async def _post_init(app: Application) -> None:
    state = bot_state(app)
    await app.bot.set_my_commands([BotCommand(name, text) for name, text in COMMANDS])
    state.heartbeat_task = asyncio.create_task(
        heartbeat(
            app.bot,
            state.eyes,
            state.health,
            guarding=lambda: state.guard_state.guarding,
            on_recovered=lambda seconds: on_recovered(state, app.bot, seconds),
            light=lambda: state.camera.light(),
            on_probe_ok=lambda: on_probe_ok(state, app.bot),
            blind=lambda: _blind(state),
        )
    )
    await restore_and_greet(state, app.bot)
    state.health_task = asyncio.create_task(health_loop(state, app.bot))


async def _post_shutdown(app: Application) -> None:
    """Cancel every background task: add each new one here."""
    state = bot_state(app)
    await _cancel(state.heartbeat_task)
    await _cancel(state.guard_task)
    await _cancel(state.health_task)
    await _cancel(state.blind_retry_task)
    await _cancel(state.snooze.task)
    with contextlib.suppress(Exception):
        state.camera.stop()


def build_application(
    config: Config, camera: ManagedCamera, eyes: EyesSender | None = None
) -> Application:
    app = (
        ApplicationBuilder()
        .token(config.bot_token)
        .post_init(_post_init)
        .post_shutdown(_post_shutdown)
        .build()
    )
    overrides = {} if eyes is None else {"eyes": eyes}
    state = new_bot_state(config, camera, _exit_for_restart, **overrides)
    app.bot_data[STATE_KEY] = state
    camera.on_light_change = lambda lux: _send_status(state, lux)
    state.ignore_warning = _reload_ignored(state).strip()
    state.name_warning = _load_name(state)

    app.add_handler(TypeHandler(Update, access_guard), group=-1)
    app.add_handler(CommandHandler(["start", "help"], help_command))
    app.add_handler(CommandHandler("status", status_command))
    app.add_handler(CommandHandler("guard", guard_command))
    app.add_handler(CommandHandler("rest", rest_command))
    app.add_handler(CommandHandler("ignore", ignore_command))
    app.add_handler(CommandHandler("rename", rename_command))
    app.add_handler(CallbackQueryHandler(button_tap))
    app.add_handler(MessageHandler(filters.ALL, unknown))
    return app
