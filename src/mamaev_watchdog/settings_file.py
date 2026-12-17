"""The settings file shared by the bot and the eyes.

The bot only ever edits one line at a time (for /ignore), keeping every other
line exactly as it is. Writes go to a temporary file that replaces the
original in one step, so a power cut can't leave a half-written file.
"""

import os
import tempfile
from pathlib import Path

SETTINGS_FILE = "~/.config/mamaev-watchdog/watchdog.env"


def settings_path() -> Path:
    return Path(SETTINGS_FILE).expanduser()


def parse_env_file(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def read_value(path: Path, key: str) -> str | None:
    try:
        return parse_env_file(path.read_text()).get(key)
    except OSError:
        return None


def update_value(path: Path, key: str, value: str) -> None:
    """Set KEY=value: replace the first KEY= line, or append one."""
    text = path.read_text() if path.exists() else ""
    lines = text.splitlines(keepends=True)
    new_line = f"{key}={value}\n"
    for i, line in enumerate(lines):
        if line.lstrip().startswith(f"{key}=") or line.lstrip().startswith(f"{key} ="):
            lines[i] = new_line
            break
    else:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines.append(new_line)
    write_atomic(path, "".join(lines))


def write_atomic(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
