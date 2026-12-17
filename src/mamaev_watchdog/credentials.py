"""Write the bot token and owner's Telegram user ID into the settings file.

The setup script on the user's computer sends two lines over SSH stdin: the
user ID, then the bot token. Nothing here prints, logs or raises with the
token in it, and the token never appears on a command line.
"""

import argparse
import re
import sys
from pathlib import Path

from mamaev_watchdog.config import TOKEN_PLACEHOLDER
from mamaev_watchdog.settings_file import read_value, settings_path, update_value

TOKEN_KEY = "WATCHDOG_BOT_TOKEN"
USER_ID_KEY = "WATCHDOG_ALLOWED_USER_ID"
TOKEN_PATTERN = re.compile(r"^[0-9]{5,}:[A-Za-z0-9_-]{20,}$")


def _valid_user_id(value: str | None) -> bool:
    return value is not None and value.isascii() and value.isdigit() and int(value) > 0


def _valid_token(value: str | None) -> bool:
    return value is not None and bool(TOKEN_PATTERN.match(value)) and TOKEN_PLACEHOLDER not in value


def credentials_set(path: Path) -> bool:
    """True when the file has a real-looking token and a positive user ID."""
    return _valid_token(read_value(path, TOKEN_KEY)) and _valid_user_id(
        read_value(path, USER_ID_KEY)
    )


def _read_line(stream) -> str | None:
    line = stream.readline()
    if not line:
        return None
    return line.rstrip("\r\n")


def _fail(message: str) -> int:
    print(f"error: {message}", file=sys.stderr)
    return 2


def _save(path: Path) -> int:
    user_id = _read_line(sys.stdin)
    if user_id is None:
        return _fail("no user ID on stdin (expected the user ID, then the bot token)")
    token = _read_line(sys.stdin)
    if token is None:
        return _fail("no bot token on stdin (expected the user ID, then the bot token)")
    if not _valid_user_id(user_id):
        return _fail("the user ID must be a positive whole number")
    if not _valid_token(token):
        return _fail("the bot token is not in the form 123456789:AbC... (from @BotFather)")
    try:
        update_value(path, USER_ID_KEY, user_id)
        update_value(path, TOKEN_KEY, token)
    except OSError as error:
        return _fail(f"could not write the settings file ({type(error).__name__})")
    print("Saved the bot token and user ID.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Save the bot token and user ID.")
    parser.add_argument("--check", action="store_true", help="exit 0 if both are already set")
    parser.add_argument("--path", type=Path, default=None, help="settings file (for tests)")
    args = parser.parse_args(argv)
    path = args.path or settings_path()
    if args.check:
        return 0 if credentials_set(path) else 1
    return _save(path)


if __name__ == "__main__":
    sys.exit(main())
