"""Telegram alerts to the owner when a stranger tries to use the watchdog."""

from dataclasses import dataclass

from mamaev_watchdog.names import DEFAULT_NAME

ALERT_WINDOW_S = 3600.0


@dataclass
class _Stranger:
    last_alert: float
    suppressed: int = 0


class StrangerAlerts:
    """At most one alert per stranger per window. Counts live in memory only."""

    def __init__(self, window_s: float = ALERT_WINDOW_S) -> None:
        self.window_s = window_s
        self._strangers: dict[int, _Stranger] = {}

    def record(self, user_id: int, now: float) -> int | None:
        """The attempt count to report now, or None if the alert is suppressed."""
        stranger = self._strangers.get(user_id)
        if stranger is None:
            self._strangers[user_id] = _Stranger(last_alert=now)
            return 1
        if now - stranger.last_alert < self.window_s:
            stranger.suppressed += 1
            return None
        attempts = stranger.suppressed + 1
        stranger.last_alert, stranger.suppressed = now, 0
        return attempts


def format_alert(
    user_id: int,
    username: str | None,
    full_name: str | None,
    attempts: int,
    name: str = DEFAULT_NAME,
) -> str:
    text = f"Someone else tried to use {name}. User ID: {user_id}"
    if username:
        text += f", username: @{username}"
    if full_name:
        text += f", name: {full_name}"
    text += "."
    if attempts > 1:
        text += f" Tried {attempts} times since the last alert."
    return text
