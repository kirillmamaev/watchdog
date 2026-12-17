"""The bot's runtime state: one typed object that every handler and background task shares.

`new_bot_state` makes it for `build_application` and for the tests (with fakes as overrides),
so the two can't drift apart. python-telegram-bot keeps it in `app.bot_data` under
STATE_KEY; handlers get it with `bot_state(context)`.
"""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from telegram.ext import Application, CallbackContext

from mamaev_watchdog.alerts import StrangerAlerts
from mamaev_watchdog.config import Config
from mamaev_watchdog.guard import GuardContext, guard_loop
from mamaev_watchdog.health import TelegramHealth
from mamaev_watchdog.link import EyesSender
from mamaev_watchdog.motion import MotionDetector
from mamaev_watchdog.names import DEFAULT_NAME
from mamaev_watchdog.notices import Outbox
from mamaev_watchdog.photo import CAMERA_TIMEOUT_S, ManagedCamera
from mamaev_watchdog.pi_health import HealthWatch, PiReader
from mamaev_watchdog.settings_file import settings_path
from mamaev_watchdog.snooze import Snooze
from mamaev_watchdog.state import GuardState, current_boot_id, state_path
from mamaev_watchdog.tamper import SceneWatch

STATE_KEY = "watchdog"
PI_READ_TIMEOUT_S = 10.0  # vcgencmd or a /sys read can hang in the kernel: never wait forever


@dataclass(kw_only=True, slots=True)
class BotState:
    # Who and what
    allowed_user_id: int
    camera: ManagedCamera
    eyes: EyesSender
    alerts: StrangerAlerts
    health: TelegramHealth  # Telegram reachability
    on_capture_hang: Callable[[], None]  # restarts the bot (tests: a mock)
    capture_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    capture_timeout_s: float = CAMERA_TIMEOUT_S

    # Files and the saved guard mode
    settings_path: Path
    state_path: Path
    guard_state: GuardState = field(default_factory=GuardState)
    boot_id: str | None
    new_boot: bool = False  # set by restore_and_greet: the Pi itself restarted

    # Settings-file values and the warnings about them at startup
    name: str = DEFAULT_NAME
    ignored: frozenset[int] = frozenset()
    ignore_warning: str = ""
    name_warning: str = ""

    # Guard mode
    check_seconds: float
    detector: MotionDetector
    watch: SceneWatch
    snooze: Snooze
    guard_loop: Callable[[GuardContext], Awaitable[None]] = guard_loop
    guard_ctx: GuardContext | None = None

    # Pi health and messages waiting for Telegram
    pi_reader: PiReader
    pi_read_timeout_s: float = PI_READ_TIMEOUT_S
    health_watch: HealthWatch
    health_check_s: float
    outbox: Outbox = field(default_factory=Outbox)

    # Background tasks: _post_shutdown cancels every one (and snooze.task)
    guard_task: asyncio.Task | None = None
    blind_retry_task: asyncio.Task | None = None
    heartbeat_task: asyncio.Task | None = None
    health_task: asyncio.Task | None = None


def new_bot_state(
    config: Config,
    camera: ManagedCamera,
    on_capture_hang: Callable[[], None],
    **overrides: Any,
) -> BotState:
    """The state the bot starts with. Tests pass fakes as overrides; an unknown name is a
    TypeError, so a test can't set a field the bot doesn't have."""
    fields: dict[str, Any] = {
        "allowed_user_id": config.allowed_user_id,
        "camera": camera,
        "eyes": EyesSender(),
        "alerts": StrangerAlerts(),
        "health": TelegramHealth(now=time.monotonic()),
        "on_capture_hang": on_capture_hang,
        "settings_path": settings_path(),
        "state_path": state_path(),
        "boot_id": current_boot_id(),
        "check_seconds": config.guard_check_seconds,
        "detector": MotionDetector(config.guard_sensitivity),
        "watch": SceneWatch(
            blocked_share=config.tamper_blocked_percent / 100,
            blind_after_s=config.tamper_seconds,
        ),
        "snooze": Snooze(config.snooze_minutes * 60),
        "pi_reader": PiReader(),
        "health_watch": HealthWatch(DEFAULT_NAME),
        "health_check_s": config.health_check_minutes * 60,
    }
    fields.update(overrides)
    return BotState(**fields)


def bot_state(holder: Application | CallbackContext) -> BotState:
    """The state, from a handler's context or from the Application."""
    return holder.bot_data[STATE_KEY]
