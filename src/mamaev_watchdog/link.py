"""Messages from the bot to the eyes over a local Unix datagram socket.

The bot sends and forgets: if the eyes aren't running, nothing happens. The
eyes bind the socket and drain it on every frame. Unknown or broken messages
are ignored, so new message types can be added later.
"""

import json
import logging
import os
import socket
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

EVENTS = ("status", "help", "unknown", "stranger", "guard", "rest", "ignore", "motion")
MAX_MESSAGE_BYTES = 512


@dataclass(frozen=True)
class Event:
    name: str
    x: float | None = None  # motion only: 0..1 across the camera picture
    y: float | None = None  # motion only: 0..1 down the camera picture
    burst: bool = False  # motion only: this check started a photo burst


@dataclass(frozen=True)
class Status:
    telegram_ok: bool
    guarding: bool = False
    light: float | None = None  # light level in lux, if the camera measured it recently
    blind: bool = False  # guarding, and the camera view is blocked


Message = Event | Status


def default_socket_path() -> Path:
    runtime = os.environ.get("XDG_RUNTIME_DIR")  # set by systemd login: trust it
    if not runtime and os.path.isdir(f"/run/user/{os.getuid()}"):
        runtime = f"/run/user/{os.getuid()}"
    if runtime:
        return Path(runtime) / "mamaev-watchdog" / "eyes.sock"
    # No runtime dir (for example on a Mac): use a private folder in the home
    # directory, never a shared one like /tmp where another user could plant it.
    return Path.home() / ".cache" / "mamaev-watchdog" / "eyes.sock"


def encode(message: Message) -> bytes:
    if isinstance(message, Event):
        data: dict = {"type": "event", "name": message.name}
        if message.name == "motion":
            data.update(x=message.x, y=message.y, burst=message.burst)
    else:
        data = {
            "type": "status",
            "telegram": "ok" if message.telegram_ok else "down",
            "guarding": message.guarding,
        }
        if message.light is not None:
            data["lux"] = message.light
        if message.blind:
            data["blind"] = True
    return json.dumps(data).encode()


def _unit(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and 0 <= value <= 1


def decode(data: bytes) -> Message | None:
    if len(data) > MAX_MESSAGE_BYTES:
        return None
    try:
        obj = json.loads(data)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(obj, dict):
        return None
    if obj.get("type") == "event" and obj.get("name") == "motion":
        x, y, burst = obj.get("x"), obj.get("y"), obj.get("burst", False)
        if _unit(x) and _unit(y) and isinstance(burst, bool):
            return Event("motion", x=float(x), y=float(y), burst=burst)
        return None
    if obj.get("type") == "event" and obj.get("name") in EVENTS:
        return Event(obj["name"])
    if obj.get("type") == "status" and obj.get("telegram") in ("ok", "down"):
        guarding = obj.get("guarding", False)
        lux = obj.get("lux")
        lux_ok = lux is None or (
            isinstance(lux, int | float) and not isinstance(lux, bool) and lux >= 0
        )
        blind = obj.get("blind", False)
        if isinstance(guarding, bool) and lux_ok and isinstance(blind, bool):
            light = float(lux) if lux is not None else None
            return Status(obj["telegram"] == "ok", guarding=guarding, light=light, blind=blind)
    return None


class EyesSender:
    """Bot side. send() never blocks and never raises."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_socket_path()
        self._sock: socket.socket | None = None

    def send(self, message: Message) -> None:
        try:
            if self._sock is None:
                self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
                self._sock.setblocking(False)
            self._sock.sendto(encode(message), str(self.path))
        except OSError as error:
            logger.debug("Eyes not reachable: %s", error)


class EyesReceiver:
    """Eyes side. Binds the socket, replacing a stale file left by a crash."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_socket_path()
        self._sock: socket.socket | None = None

    def open(self) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path.unlink(missing_ok=True)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        sock.bind(str(self.path))
        sock.setblocking(False)
        self._sock = sock

    def receive_all(self) -> list[Message]:
        messages: list[Message] = []
        if self._sock is None:
            return messages
        while True:
            try:
                data = self._sock.recv(MAX_MESSAGE_BYTES + 1)
            except (BlockingIOError, InterruptedError):
                return messages
            message = decode(data)
            if message is not None:
                messages.append(message)

    def close(self) -> None:
        if self._sock is not None:
            self._sock.close()
            self._sock = None
        self.path.unlink(missing_ok=True)

    def __enter__(self) -> "EyesReceiver":
        self.open()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
