"""Decide between day and night capture settings."""

from collections.abc import Mapping
from enum import StrEnum
from typing import Any


class Mode(StrEnum):
    DAY = "day"
    NIGHT = "night"


def choose_mode(metadata: Mapping[str, Any], lux_threshold: float) -> Mode:
    """Pick the mode from camera frame metadata.

    A missing light reading counts as night: the photo comes out black and white,
    and with PiCamera(night_long_exposure=True) also gets the longer exposure,
    which is the safer failure when the scene might be dark.
    """
    lux = metadata.get("Lux")
    if lux is None or lux < lux_threshold:
        return Mode.NIGHT
    return Mode.DAY
