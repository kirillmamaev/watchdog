"""The watchdog's name, shown in its messages. Set with /rename or in the settings file."""

DEFAULT_NAME = "Watchdog"
NAME_KEY = "WATCHDOG_NAME"
MAX_NAME_LENGTH = 32


class InvalidName(ValueError):
    """A name can't be used. The message says why."""


def clean_name(raw: str) -> str:
    name = " ".join(raw.split())  # one line, single spaces
    if not name:
        raise InvalidName("the name is empty")
    if len(name) > MAX_NAME_LENGTH:
        raise InvalidName(f"the name is longer than {MAX_NAME_LENGTH} characters")
    if any(c in name for c in "\"'\\"):
        # The settings file is also read by systemd, where these change how lines are read.
        raise InvalidName("the name can't contain quotes or backslashes")
    return name
