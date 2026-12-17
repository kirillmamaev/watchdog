"""The photo type and the camera interface."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from mamaev_watchdog.light import Mode

# A normal capture takes about 2 seconds. A camera call taking longer than this is a
# freeze: the camera is assumed hung and the bot restarts.
CAMERA_TIMEOUT_S = 30.0


@dataclass(frozen=True)
class Photo:
    jpeg: bytes
    mode: Mode
    taken_at: datetime
    lux: float | None = None  # light level when the photo was taken


class Camera(Protocol):
    """Takes one photo (PiCamera)."""

    def capture(self) -> Photo: ...


class ManagedCamera(Camera, Protocol):
    """The camera the bot and the guard loop use: CameraManager, or a fake in tests."""

    on_light_change: Callable[[float], None] | None  # called with lux on a noticeable change

    @property
    def guarding(self) -> bool: ...

    def light(self) -> float | None: ...

    def start_guarding(self) -> None: ...

    def stop(self) -> None: ...

    def frame(self) -> Any: ...
