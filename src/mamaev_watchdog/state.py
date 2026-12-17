"""Guard mode and camera-freeze history, kept across restarts.

A missing or damaged file means resting: the owner is told and can send
/guard again. Writes are atomic, like the settings file, and rare: only when
guard mode changes, a camera freezes, or the Pi has booted again. That keeps
SD card wear low.
"""

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from mamaev_watchdog.settings_file import write_atomic

STATE_FILE = "~/.local/state/mamaev-watchdog/state.json"
FREEZE_WINDOW_S = 900.0
FREEZE_LIMIT = 3
BOOT_ID_FILE = Path("/proc/sys/kernel/random/boot_id")  # unique per boot of the Pi


@dataclass
class GuardState:
    guarding: bool = False
    freezes: list[datetime] = field(default_factory=list)
    boot_id: str | None = None  # the boot the state was last saved in


def current_boot_id(path: Path = BOOT_ID_FILE) -> str | None:
    try:
        return path.read_text().strip() or None
    except OSError:
        return None  # not on Linux (for example tests on a Mac)


def state_path() -> Path:
    return Path(STATE_FILE).expanduser()


def _time(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("not a time")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("time without a time zone")
    return parsed


def load_state(path: Path) -> tuple[GuardState, str | None]:
    """The saved state and a problem: None, 'missing' or 'damaged'."""
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return GuardState(), "missing"
    except (OSError, ValueError):
        return GuardState(), "damaged"
    try:
        if not isinstance(data, dict) or not isinstance(data.get("guarding", False), bool):
            raise ValueError("bad shape")
        freezes = data.get("freezes", [])
        if not isinstance(freezes, list):
            raise ValueError("bad freezes")
        boot_id = data.get("boot_id")
        if boot_id is not None and not isinstance(boot_id, str):
            raise ValueError("bad boot id")
        return (
            GuardState(
                guarding=data.get("guarding", False),
                freezes=[_time(t) for t in freezes],
                boot_id=boot_id,
            ),
            None,
        )
    except ValueError:
        return GuardState(), "damaged"


def save_state(path: Path, state: GuardState) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    data = {
        "guarding": state.guarding,
        "freezes": [t.isoformat() for t in state.freezes],
        "boot_id": state.boot_id,
    }
    write_atomic(path, json.dumps(data, indent=2) + "\n")


def recent_freezes(state: GuardState, now: datetime) -> int:
    window = timedelta(seconds=FREEZE_WINDOW_S)
    return sum(1 for t in state.freezes if timedelta(0) <= now - t <= window)


def record_freeze(state: GuardState, now: datetime) -> None:
    window = timedelta(seconds=FREEZE_WINDOW_S)
    state.freezes = [t for t in state.freezes if now - t <= window] + [now]
