"""The /status caption: guard mode, Telegram, the Pi's health, light and last motion."""

from datetime import datetime

from mamaev_watchdog.pi_health import (
    FREQ_CAPPED_NOW,
    THROTTLED_NOW,
    UNDER_VOLTAGE_NOW,
    UNDER_VOLTAGE_SINCE_BOOT,
    Readings,
    format_bytes,
    format_uptime,
)

UNKNOWN = "unknown"


def _guard(guarding: bool, blind: bool, camera_failing: bool = False) -> str:
    if not guarding:
        return "off"
    if camera_failing:
        return "on, camera not working"
    return "on, camera view blocked" if blind else "on, camera view clear"


def _power(throttled: int | None) -> str:
    if throttled is None:
        return UNKNOWN
    if throttled & UNDER_VOLTAGE_NOW:
        return "too weak now (under-voltage)"
    if throttled & UNDER_VOLTAGE_SINCE_BOOT:
        return "OK now, dipped since boot"
    return "OK"


def _cpu(r: Readings) -> str:
    temp = f"{r.temp_c:.0f}°C" if r.temp_c is not None else UNKNOWN
    speed = f"{r.cpu_mhz} MHz" if r.cpu_mhz is not None else UNKNOWN
    slowed = r.throttled is not None and bool(r.throttled & (FREQ_CAPPED_NOW | THROTTLED_NOW))
    return f"{temp}, {speed}" + (" (slowed down)" if slowed else "")


def _size(n: int | None) -> str:
    return format_bytes(n) if n is not None else UNKNOWN


def _light(lux: float | None, mode: str | None) -> str:
    if lux is None:
        return UNKNOWN
    return f"{lux:.0f} lux" + (f", {mode} photo" if mode else "")


def _last_motion(guarding: bool, last_motion: datetime | None, now: datetime) -> str:
    if not guarding:
        return "-"
    if last_motion is None:
        return "none since guard started"
    if last_motion.date() != now.date():
        return f"{last_motion:%d %b %H:%M:%S}"
    return f"{last_motion:%H:%M:%S}"


def status_caption(
    *,
    name: str,
    now: datetime,
    readings: Readings,
    problems: list[str],
    guarding: bool,
    blind: bool,
    telegram_ok: bool,
    lux: float | None,
    mode: str | None,
    last_motion: datetime | None,
    camera_failing: bool = False,
) -> str:
    r = readings
    up = format_uptime(r.uptime_s) if r.uptime_s is not None else UNKNOWN
    lines = [
        f"{name} status, {now:%d %b %Y %H:%M:%S}",
        f"Guard: {_guard(guarding, blind, camera_failing)}",
        f"Telegram: {'OK' if telegram_ok else 'down'}",
        f"Power: {_power(r.throttled)}",
        f"CPU: {_cpu(r)}",
        f"Disk: {_size(r.disk_free)} free, memory {_size(r.mem_free)} free",
        f"Up: {up}",
        f"Light: {_light(lux, mode)}",
        f"Last motion: {_last_motion(guarding, last_motion, now)}",
        f"Problems: {', '.join(problems) if problems else 'none'}",
    ]
    return "\n".join(lines)
