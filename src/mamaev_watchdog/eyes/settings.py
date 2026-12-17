"""Eyes settings, read from the same file as the bot's settings.

The eyes don't run under systemd, so they parse the file themselves. They read
only their own keys, so other values (like the bot token) never reach the logs.
Bad values fall back to defaults: the eyes must always start.
"""

import math
from dataclasses import dataclass
from pathlib import Path

from mamaev_watchdog.config import LOG_LEVELS
from mamaev_watchdog.settings_file import SETTINGS_FILE, parse_env_file

COLOURS: tuple[str, ...] = (
    "light-blue",
    "blue",
    "light-cyan",
    "cyan",
    "light-green",
    "green",
    "white",
    "light-magenta",
    "magenta",
)


@dataclass(frozen=True)
class EyesSettings:
    sleep_minutes: float = 10.0
    colour: str = "light-blue"
    pupil_dark_lux: float = 100.0  # at or below: full-size pupils
    pupil_bright_lux: float = 300.0  # at or above: smallest pupils and iris
    pupil_bright_size: float = 0.4  # pupil size in bright light, as a share of full size
    iris_bright_size: float = 0.7  # iris size in bright light, as a share of full size
    log_level: str = "INFO"  # the same WATCHDOG_LOG_LEVEL as the bot


def _positive(raw: str) -> float | None:
    try:
        number = float(raw)
    except ValueError:
        return None
    return number if math.isfinite(number) and number > 0 else None


def load_eyes_settings(path: Path | None = None) -> tuple[EyesSettings, list[str]]:
    path = path or Path(SETTINGS_FILE).expanduser()
    try:
        values = parse_env_file(path.read_text())
    except OSError:
        return EyesSettings(), []

    defaults = EyesSettings()
    warnings: list[str] = []

    sleep_minutes = defaults.sleep_minutes
    raw = values.get("WATCHDOG_EYES_SLEEP_MINUTES", "").strip()
    if raw:
        try:
            number = float(raw)
        except ValueError:
            number = math.nan
        if math.isfinite(number) and number > 0:
            sleep_minutes = number
        else:
            warnings.append(
                "WATCHDOG_EYES_SLEEP_MINUTES must be a positive number, "
                f"using {defaults.sleep_minutes:g}"
            )

    colour = defaults.colour
    raw = values.get("WATCHDOG_EYES_COLOUR", "").strip().lower()
    if raw:
        if raw in COLOURS:
            colour = raw
        else:
            warnings.append(
                f"WATCHDOG_EYES_COLOUR must be one of {', '.join(COLOURS)}, using {defaults.colour}"
            )

    dark, bright = defaults.pupil_dark_lux, defaults.pupil_bright_lux
    raw_dark = values.get("WATCHDOG_EYES_PUPIL_DARK_LUX", "").strip()
    raw_bright = values.get("WATCHDOG_EYES_PUPIL_BRIGHT_LUX", "").strip()
    if raw_dark or raw_bright:
        new_dark = _positive(raw_dark) if raw_dark else dark
        new_bright = _positive(raw_bright) if raw_bright else bright
        if new_dark is not None and new_bright is not None and new_bright > new_dark:
            dark, bright = new_dark, new_bright
        else:
            warnings.append(
                "WATCHDOG_EYES_PUPIL_DARK_LUX and WATCHDOG_EYES_PUPIL_BRIGHT_LUX must be "
                f"positive numbers with bright above dark, using {dark:g} and {bright:g}"
            )

    sizes = {}
    for key, field, default in (
        ("WATCHDOG_EYES_PUPIL_BRIGHT_SIZE", "pupil_bright_size", defaults.pupil_bright_size),
        ("WATCHDOG_EYES_IRIS_BRIGHT_SIZE", "iris_bright_size", defaults.iris_bright_size),
    ):
        sizes[field] = default
        raw = values.get(key, "").strip()
        if raw:
            number = _positive(raw)
            if number is not None and number <= 1:
                sizes[field] = number
            else:
                warnings.append(f"{key} must be a number above 0 and up to 1, using {default:g}")

    log_level = defaults.log_level
    raw = values.get("WATCHDOG_LOG_LEVEL", "").strip().upper()
    if raw:
        if raw in LOG_LEVELS:
            log_level = raw
        else:
            warnings.append(
                f"WATCHDOG_LOG_LEVEL must be one of {', '.join(LOG_LEVELS)}, using {log_level}"
            )

    settings = EyesSettings(
        log_level=log_level,
        sleep_minutes=sleep_minutes,
        colour=colour,
        pupil_dark_lux=dark,
        pupil_bright_lux=bright,
        **sizes,
    )
    return settings, warnings
