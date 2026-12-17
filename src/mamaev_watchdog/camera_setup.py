"""Camera setup: python -m mamaev_watchdog.camera_setup

Asks about the camera, measures the light in a dark and a bright scene, and
suggests the tuning file and light levels. Nothing is written until you agree.
The bot is stopped while this runs, because only one program can use the camera.
"""

import math
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from mamaev_watchdog.config import (
    DEFAULT_CAMERA_TUNING,
    DEFAULT_NIGHT_LUX_THRESHOLD,
    NO_WORDS,
    TUNING_NAME_RULE,
    YES_WORDS,
    valid_tuning_name,
)
from mamaev_watchdog.eyes.settings import EyesSettings
from mamaev_watchdog.settings_file import read_value, settings_path, update_value

TUNING_DIRS = ("/usr/share/libcamera/ipa/rpi/vc4", "/usr/share/libcamera/ipa/rpi/pisp")
SERVICE = "mamaev-watchdog"
MIN_RATIO = 1.5
NUMBER_KEYS = frozenset(
    {
        "WATCHDOG_NIGHT_LUX_THRESHOLD",
        "WATCHDOG_EYES_PUPIL_DARK_LUX",
        "WATCHDOG_EYES_PUPIL_BRIGHT_LUX",
    }
)
# What the bot and the eyes use when a key is unset or blank.
DEFAULTS = {
    "WATCHDOG_CAMERA_TUNING": DEFAULT_CAMERA_TUNING,
    "WATCHDOG_NIGHT_LONG_EXPOSURE": "no",
    "WATCHDOG_NIGHT_LUX_THRESHOLD": str(DEFAULT_NIGHT_LUX_THRESHOLD),
    "WATCHDOG_EYES_PUPIL_DARK_LUX": str(EyesSettings().pupil_dark_lux),
    "WATCHDOG_EYES_PUPIL_BRIGHT_LUX": str(EyesSettings().pupil_bright_lux),
}


@dataclass(frozen=True)
class LightSuggestion:
    night_threshold: int
    eyes_dark: int
    eyes_bright: int


class CameraProbe(Protocol):
    def model(self) -> str | None: ...
    def tuning_files(self) -> list[str]: ...
    def lux(self, tuning_file: str) -> float: ...


class ServiceControl(Protocol):
    def stop(self) -> None: ...
    def start(self) -> None: ...


def suggest_tuning(model: str, noir: bool, available: list[str]) -> str:
    if noir and f"{model}_noir.json" in available:
        return f"{model}_noir.json"
    if f"{model}.json" in available:
        return f"{model}.json"
    return DEFAULT_CAMERA_TUNING


def _tens(value: float) -> int:
    """Round to the nearest 10 (halves up), at least 10."""
    return max(10, int(value / 10 + 0.5) * 10)


def suggest_light(dark_lux: float, bright_lux: float) -> LightSuggestion | None:
    if bright_lux < dark_lux * MIN_RATIO:
        return None
    threshold = _tens(math.sqrt(max(dark_lux, 1) * bright_lux))
    eyes_dark = _tens(dark_lux * 1.6)
    eyes_bright = _tens(bright_lux * 1.2)
    if eyes_dark >= eyes_bright:
        eyes_bright = eyes_dark + 10
    return LightSuggestion(threshold, eyes_dark, eyes_bright)


def _yes(answer: str, default: bool) -> bool:
    answer = answer.strip().lower()
    return default if not answer else answer.startswith("y")


def _ask_reading(ask: Callable[[str], str], camera: CameraProbe, tuning: str, scene: str) -> float:
    while True:
        answer = ask(f"{scene} Press Enter to measure, or type a lux reading: ").strip()
        if not answer:
            return camera.lux(tuning)
        try:
            return float(answer)
        except ValueError:
            print("Type a number, or press Enter to measure.")


def _ask_tuning(ask: Callable[[str], str], model: str, available: list[str], suggested: str) -> str:
    own = [name for name in available if name.startswith((f"{model}.", f"{model}_"))]
    if own:
        print(f"Tuning files for {model}: {', '.join(own)}")
    while True:
        tuning = ask(f"Tuning file [{suggested}]: ").strip() or suggested
        if not valid_tuning_name(tuning):
            print(f"Type {TUNING_NAME_RULE}, like {suggested}.")
            continue
        if available and tuning not in available:
            print(f"Note: {tuning} is not in the list of tuning files on this Pi.")
        return tuning


def _plan(ask: Callable[[str], str], camera: CameraProbe, model: str) -> dict[str, str]:
    """Ask the questions and return the settings to write (key -> new value)."""
    plan: dict[str, str] = {}
    noir = _yes(ask("Is the camera a NoIR one (no infrared filter)? [Y/n] "), True)
    available = camera.tuning_files()
    suggested = suggest_tuning(model, noir, available)
    tuning = _ask_tuning(ask, model, available, suggested)
    plan["WATCHDOG_CAMERA_TUNING"] = tuning

    has_ir = _yes(ask("Will infrared lights light the view at night? [Y/n] "), True)
    plan["WATCHDOG_NIGHT_LONG_EXPOSURE"] = "no" if has_ir else "yes"

    dark = _ask_reading(ask, camera, tuning, "Make the view as dark as it gets at night.")
    bright = _ask_reading(ask, camera, tuning, "Make the view as bright as it gets by day.")
    light = suggest_light(dark, bright)
    if light is None:
        print("The two readings are too close to tell apart: light levels are left as they are.")
    else:
        plan["WATCHDOG_NIGHT_LUX_THRESHOLD"] = str(light.night_threshold)
        plan["WATCHDOG_EYES_PUPIL_DARK_LUX"] = str(light.eyes_dark)
        plan["WATCHDOG_EYES_PUPIL_BRIGHT_LUX"] = str(light.eyes_bright)
    return plan


def _same(key: str, old: str, new: str) -> bool:
    if key in NUMBER_KEYS:
        try:
            return float(old) == float(new)
        except ValueError:
            return False
    if key == "WATCHDOG_NIGHT_LONG_EXPOSURE":
        old = old.lower()
        return (old in YES_WORDS and new == "yes") or (old in NO_WORDS and new == "no")
    return old == new


def _changes(plan: dict[str, str], path: Path) -> list[tuple[str, str, str]]:
    changes = []
    for key, new in plan.items():
        old = (read_value(path, key) or "").strip()
        # An unset or blank key means its default, so the default isn't a change.
        if _same(key, old or DEFAULTS[key], new):
            continue
        changes.append((key, old or "(not set)", new))
    return changes


def run(ask: Callable[[str], str], camera: CameraProbe, service: ServiceControl, path: Path) -> int:
    service.stop()
    try:
        model = camera.model()
        if model is None:
            print("No camera found. Check the ribbon cable and that the camera is enabled.")
            return 1
        print(f"Camera: {model}")
        try:
            plan = _plan(ask, camera, model)
        except Exception as error:
            print(f"Camera error: {error}")
            return 1
        changes = _changes(plan, path)
        if not changes:
            print("Nothing to change.")
            return 0
        for key, old, new in changes:
            print(f"{key}: {old} -> {new}")
        if not _yes(ask("Save these settings? [Y/n] "), True):
            print("Nothing saved.")
            return 0
        for key, _old, new in changes:
            update_value(path, key, new)
        print("Saved. Restarting the bot to use them.")
        return 0
    finally:
        service.start()


class PicameraProbe:
    def model(self) -> str | None:
        from picamera2 import Picamera2

        cameras = Picamera2.global_camera_info()
        return str(cameras[0]["Model"]) if cameras else None

    def tuning_files(self) -> list[str]:
        names = {p.name for d in TUNING_DIRS for p in Path(d).glob("*.json")}
        return sorted(names)

    def lux(self, tuning_file: str) -> float:
        from picamera2 import Picamera2

        picam2 = Picamera2(tuning=Picamera2.load_tuning_file(tuning_file))
        try:
            picam2.configure(picam2.create_still_configuration(main={"size": (1296, 972)}))
            picam2.start()
            time.sleep(1.0)
            return float(picam2.capture_metadata()["Lux"])
        finally:
            try:
                picam2.stop()
            finally:
                picam2.close()


class SystemdService:
    def stop(self) -> None:
        subprocess.run(["systemctl", "--user", "stop", SERVICE], check=False)

    def start(self) -> None:
        subprocess.run(["systemctl", "--user", "start", SERVICE], check=False)


def main() -> int:
    try:
        return run(input, PicameraProbe(), SystemdService(), settings_path())
    except KeyboardInterrupt:
        print("\nStopped. Nothing saved.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
