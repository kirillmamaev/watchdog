"""Messages the watchdog sends when it comes back online."""

from mamaev_watchdog.names import DEFAULT_NAME


def _minutes(n: int) -> str:
    n = max(1, n)
    return f"{n} minute" if n == 1 else f"{n} minutes"


def _guard_mode(guarding: bool) -> str:
    return f"Guard mode is {'on' if guarding else 'off'}."


def startup_message(
    problem: str | None,
    guarding: bool,
    rebooted: bool,
    froze: bool,
    paused: bool,
    warnings: list[str],
    name: str = DEFAULT_NAME,
) -> str:
    """The hello message. It doesn't say when the watchdog went offline: that isn't stored."""
    if problem == "missing":
        text = f"Hello, {name} is online. " + _guard_mode(guarding)
    elif problem == "damaged":
        text = (
            f"Hello, {name} is back online. It couldn't read its saved guard mode, so it's "
            "resting. Send /guard to start guarding again."
        )
    elif rebooted:
        text = f"Hello, {name} restarted and is back online. " + _guard_mode(guarding)
    else:
        text = f"Hello, {name} is back online. " + _guard_mode(guarding)
    if froze:
        text += f" {name} restarted after the camera froze."
    if paused:
        text += " The camera keeps freezing, so guard mode is paused. Send /guard to try again."
    for warning in warnings:
        text += " " + warning.strip()
    return text


def recovery_message(
    minutes: int,
    guarding: bool,
    missed_motion: int,
    name: str = DEFAULT_NAME,
    missed_blind: int = 0,
) -> str:
    text = f"{name} is back online after {_minutes(minutes)} without internet. "
    text += _guard_mode(guarding)
    if missed_motion > 0:
        times = "1 time" if missed_motion == 1 else f"{missed_motion} times"
        text += f" Motion was detected {times} while offline."
    if missed_blind > 0:
        times = "1 time" if missed_blind == 1 else f"{missed_blind} times"
        text += f" The camera was blocked {times} while offline."
    return text
