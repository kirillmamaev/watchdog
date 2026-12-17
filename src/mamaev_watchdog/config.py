"""Load the watchdog settings from environment variables."""

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass

DEFAULT_NIGHT_LUX_THRESHOLD = 120.0
DEFAULT_CAMERA_TUNING = "ov5647_noir.json"
TUNING_NAME = re.compile(r"[A-Za-z0-9_.-]+\.json")
TUNING_NAME_RULE = "a tuning file name ending in .json"
YES_WORDS = ("yes", "true", "1", "on")
NO_WORDS = ("no", "false", "0", "off")
DEFAULT_LOG_LEVEL = "INFO"
# Placeholder text from deploy/watchdog.env.example.
TOKEN_PLACEHOLDER = "replace-with-your-bot-token"
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
DEFAULT_GUARD_CHECK_SECONDS = 0.5
GUARD_CHECK_RANGE = (0.2, 60.0)
DEFAULT_HEALTH_CHECK_MINUTES = 60
HEALTH_CHECK_RANGE = (1, 1440)
DEFAULT_TAMPER_BLOCKED_PERCENT = 80
TAMPER_BLOCKED_RANGE = (20, 100)
DEFAULT_TAMPER_SECONDS = 10
TAMPER_SECONDS_RANGE = (10, 600)
DEFAULT_SNOOZE_MINUTES = 15
SNOOZE_RANGE = (1, 1440)
SENSITIVITIES = ("low", "medium", "high")


class ConfigError(Exception):
    """A setting is missing or invalid. The message names the key."""


@dataclass(frozen=True)
class Config:
    bot_token: str
    allowed_user_id: int
    night_lux_threshold: float = DEFAULT_NIGHT_LUX_THRESHOLD
    log_level: str = DEFAULT_LOG_LEVEL
    guard_check_seconds: float = DEFAULT_GUARD_CHECK_SECONDS
    guard_sensitivity: str = "medium"
    health_check_minutes: float = DEFAULT_HEALTH_CHECK_MINUTES
    tamper_blocked_percent: float = DEFAULT_TAMPER_BLOCKED_PERCENT
    tamper_seconds: float = DEFAULT_TAMPER_SECONDS
    snooze_minutes: float = DEFAULT_SNOOZE_MINUTES
    camera_tuning: str = DEFAULT_CAMERA_TUNING
    night_long_exposure: bool = False


def _required(env: Mapping[str, str], key: str) -> str:
    value = env.get(key, "").strip()
    if not value:
        raise ConfigError(f"{key} is required but not set")
    return value


def _number(key: str, value: str, kind: type[int] | type[float]) -> int | float:
    try:
        return kind(value)
    except ValueError:
        raise ConfigError(f"{key} must be a number, got {value!r}") from None


def valid_tuning_name(name: str) -> bool:
    """A plain file name ending in .json: no folders, nothing outside the tuning folder."""
    return bool(TUNING_NAME.fullmatch(name)) and ".." not in name


def parse_yes_no(key: str, raw: str, default: bool) -> bool:
    """A yes/no setting. Blank means the default."""
    word = raw.strip().lower()
    if not word:
        return default
    if word in YES_WORDS:
        return True
    if word in NO_WORDS:
        return False
    raise ConfigError(f"{key} must be yes or no, got {raw.strip()!r}")


def load_config(env: Mapping[str, str]) -> Config:
    token = _required(env, "WATCHDOG_BOT_TOKEN")
    if TOKEN_PLACEHOLDER in token:
        raise ConfigError("WATCHDOG_BOT_TOKEN is still the example placeholder")
    user_id = _number("WATCHDOG_ALLOWED_USER_ID", _required(env, "WATCHDOG_ALLOWED_USER_ID"), int)
    if user_id <= 0:
        raise ConfigError("WATCHDOG_ALLOWED_USER_ID must be your positive Telegram user ID")
    threshold_raw = env.get("WATCHDOG_NIGHT_LUX_THRESHOLD", "").strip()
    threshold = (
        _number("WATCHDOG_NIGHT_LUX_THRESHOLD", threshold_raw, float)
        if threshold_raw
        else DEFAULT_NIGHT_LUX_THRESHOLD
    )
    if not math.isfinite(threshold) or threshold < 0:
        raise ConfigError("WATCHDOG_NIGHT_LUX_THRESHOLD must be a number of 0 or more")
    log_level = env.get("WATCHDOG_LOG_LEVEL", "").strip().upper() or DEFAULT_LOG_LEVEL
    if log_level not in LOG_LEVELS:
        raise ConfigError(f"WATCHDOG_LOG_LEVEL must be one of {', '.join(LOG_LEVELS)}")
    raw = env.get("WATCHDOG_GUARD_CHECK_SECONDS", "").strip()
    check = (
        _number("WATCHDOG_GUARD_CHECK_SECONDS", raw, float) if raw else DEFAULT_GUARD_CHECK_SECONDS
    )
    low, high = GUARD_CHECK_RANGE
    if not math.isfinite(check) or not low <= check <= high:
        raise ConfigError(f"WATCHDOG_GUARD_CHECK_SECONDS must be from {low:g} to {high:g}")
    sensitivity = env.get("WATCHDOG_GUARD_SENSITIVITY", "").strip().lower() or "medium"
    if sensitivity not in SENSITIVITIES:
        raise ConfigError(f"WATCHDOG_GUARD_SENSITIVITY must be one of {', '.join(SENSITIVITIES)}")
    raw = env.get("WATCHDOG_HEALTH_CHECK_MINUTES", "").strip()
    health = (
        _number("WATCHDOG_HEALTH_CHECK_MINUTES", raw, float)
        if raw
        else DEFAULT_HEALTH_CHECK_MINUTES
    )
    low, high = HEALTH_CHECK_RANGE
    if not math.isfinite(health) or not low <= health <= high:
        raise ConfigError(f"WATCHDOG_HEALTH_CHECK_MINUTES must be from {low} to {high}")
    blocked = _ranged(
        env, "WATCHDOG_TAMPER_BLOCKED_PERCENT", DEFAULT_TAMPER_BLOCKED_PERCENT, TAMPER_BLOCKED_RANGE
    )
    tamper_s = _ranged(env, "WATCHDOG_TAMPER_SECONDS", DEFAULT_TAMPER_SECONDS, TAMPER_SECONDS_RANGE)
    snooze = _ranged(env, "WATCHDOG_SNOOZE_MINUTES", DEFAULT_SNOOZE_MINUTES, SNOOZE_RANGE)
    tuning = env.get("WATCHDOG_CAMERA_TUNING", "").strip() or DEFAULT_CAMERA_TUNING
    if not valid_tuning_name(tuning):
        raise ConfigError(f"WATCHDOG_CAMERA_TUNING must be {TUNING_NAME_RULE}")
    long_exposure = parse_yes_no(
        "WATCHDOG_NIGHT_LONG_EXPOSURE", env.get("WATCHDOG_NIGHT_LONG_EXPOSURE", ""), False
    )
    return Config(
        bot_token=token,
        allowed_user_id=int(user_id),
        night_lux_threshold=float(threshold),
        log_level=log_level,
        guard_check_seconds=float(check),
        guard_sensitivity=sensitivity,
        health_check_minutes=float(health),
        tamper_blocked_percent=blocked,
        tamper_seconds=tamper_s,
        snooze_minutes=snooze,
        camera_tuning=tuning,
        night_long_exposure=long_exposure,
    )


def _ranged(env: Mapping[str, str], key: str, default: float, limits: tuple) -> float:
    """An optional number setting within limits (inclusive)."""
    raw = env.get(key, "").strip()
    value = _number(key, raw, float) if raw else default
    low, high = limits
    if not math.isfinite(value) or not low <= value <= high:
        raise ConfigError(f"{key} must be from {low} to {high}")
    return float(value)
