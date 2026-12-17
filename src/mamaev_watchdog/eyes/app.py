"""Full-screen eyes on the console, drawn with curses.

Esc twice exits with code 0 (the login shell then shows a normal prompt). Any
other exit is non-zero, and the .profile loop starts the eyes again.
"""

import curses
import logging
import logging.handlers
import signal
import time
from pathlib import Path

from mamaev_watchdog.eyes.animator import Animator
from mamaev_watchdog.eyes.render import (
    BLOCK_HEIGHT,
    BLOCK_WIDTH,
    OVERLAY_ROWS,
    Scene,
    render_scene,
)
from mamaev_watchdog.eyes.settings import EyesSettings, load_eyes_settings
from mamaev_watchdog.link import EyesReceiver

logger = logging.getLogger("mamaev_watchdog.eyes")

ESC = 27
TOO_SMALL_TEXT = "watchdog: screen too small for the eyes"
SYSLOG_SOCKET = "/dev/log"
SYSLOG_IDENT = "mamaev-eyes: "  # read with: journalctl -t mamaev-eyes
FAST_FRAME_S = 0.1
SLOW_FRAME_S = 0.25
ROLES = ("normal", "dim", "warning", "error", "flash")
# Fixed colours keep warnings looking like warnings, whatever the eye colour.
FIXED_ROLES = {"warning": ("yellow", True), "error": ("red", True), "flash": ("white", True)}
# Colours that read better bold (bright) by default.
BRIGHT_BY_DEFAULT = {"white"}


class EscTracker:
    """Recognises two Esc presses within `window_s` seconds."""

    def __init__(self, window_s: float = 1.0) -> None:
        self.window_s = window_s
        self.last: float | None = None

    def press(self, now: float) -> bool:
        if self.last is not None and now - self.last <= self.window_s:
            self.last = None
            return True
        self.last = now
        return False


def layout(rows: int, cols: int) -> tuple[int, int] | None:
    """Top-left corner that centres the eyes, or None if the screen is too small."""
    if rows < BLOCK_HEIGHT or cols < BLOCK_WIDTH:
        return None
    return (rows - BLOCK_HEIGHT) // 2, (cols - BLOCK_WIDTH) // 2


def colour_spec(role: str, settings_colour: str) -> tuple[str, bool]:
    """(curses colour name, bold) for a colour role."""
    if role in FIXED_ROLES:
        return FIXED_ROLES[role]
    name = settings_colour.removeprefix("light-")
    bright = settings_colour.startswith("light-") or name in BRIGHT_BY_DEFAULT
    return name, bright and role != "dim"


def make_log_handler(address: str = SYSLOG_SOCKET) -> logging.Handler:
    """Log to the system journal, which the Pi keeps in RAM: no SD card writes.

    The eyes run on the screen, so they can't log to the terminal. Without a
    journal socket (for example on a Mac) logs are dropped.
    """
    if not Path(address).exists():
        return logging.NullHandler()
    handler = logging.handlers.SysLogHandler(address=address)
    handler.ident = SYSLOG_IDENT
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    return handler


def _setup_logging(level: str) -> None:
    root = logging.getLogger()
    root.addHandler(make_log_handler())
    root.setLevel(level)


def _colour_attrs(settings: EyesSettings) -> dict[str, int]:
    attrs = {role: 0 for role in ROLES}
    if not curses.has_colors():
        return attrs
    curses.start_color()
    try:
        curses.use_default_colors()
        background = -1
    except curses.error:
        background = curses.COLOR_BLACK
    for number, role in enumerate(ROLES, start=1):
        name, bold = colour_spec(role, settings.colour)
        curses.init_pair(number, getattr(curses, f"COLOR_{name.upper()}"), background)
        attrs[role] = curses.color_pair(number) | (curses.A_BOLD if bold else 0)
    return attrs


def row_attr(row: int, scene: Scene, attrs: dict[str, int]) -> int:
    """Overlay rows can have their own colour (a red '!' above blue eyes)."""
    role = scene.overlay_colour if row < OVERLAY_ROWS and scene.overlay_colour else scene.colour
    return attrs.get(role, 0)


def _draw(screen: "curses.window", scene: Scene, attrs: dict[str, int]) -> None:
    lines = render_scene(scene)
    flash = scene.flash
    attr = attrs.get(scene.colour, 0)
    screen.erase()
    rows, cols = screen.getmaxyx()
    if flash:
        for y in range(rows):
            try:
                screen.addstr(y, 0, "*" * cols, attr)
            except curses.error:
                pass  # writing the bottom-right cell raises; the rest is drawn
    else:
        origin = layout(rows, cols)
        if origin is None:
            screen.addnstr(0, 0, TOO_SMALL_TEXT, max(0, cols - 1))
        else:
            y0, x0 = origin
            for i, line in enumerate(lines):
                screen.addstr(y0 + i, x0, line, row_attr(i, scene, attrs))
    screen.refresh()


def _loop(screen: "curses.window", settings: EyesSettings) -> int:
    curses.curs_set(0)
    curses.set_escdelay(25)
    screen.nodelay(True)
    attrs = _colour_attrs(settings)
    animator = Animator(settings, now=time.monotonic())
    esc = EscTracker()
    with EyesReceiver() as receiver:
        while True:
            now = time.monotonic()
            for message in receiver.receive_all():
                animator.handle(message, now)
            while (key := screen.getch()) != -1:
                if key == ESC and esc.press(now):
                    logger.info("Esc twice, exiting to the shell")
                    return 0
            scene = animator.scene(now)
            _draw(screen, scene, attrs)
            time.sleep(FAST_FRAME_S if animator.animating(now) else SLOW_FRAME_S)


def _on_sigterm(signum: int, frame: object) -> None:
    raise SystemExit(128 + signum)  # lets curses restore the terminal


def main() -> int:
    settings, warnings = load_eyes_settings()
    _setup_logging(settings.log_level)
    for warning in warnings:
        logger.warning(warning)
    signal.signal(signal.SIGTERM, _on_sigterm)
    logger.info(
        "Eyes starting (colour %s, sleep after %g min)", settings.colour, settings.sleep_minutes
    )
    try:
        return curses.wrapper(_loop, settings)
    except SystemExit:
        raise
    except KeyboardInterrupt:
        return 130
    except Exception:
        logger.exception("Eyes crashed")
        return 1
