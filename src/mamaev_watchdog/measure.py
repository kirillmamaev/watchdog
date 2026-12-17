"""Calibration helper: python -m mamaev_watchdog.measure

Prints the camera's light readings for the current scene and the mode the bot
would pick. Stop the service first, because only one program can use the camera.
"""

import os
import time

from mamaev_watchdog.config import DEFAULT_CAMERA_TUNING, DEFAULT_NIGHT_LUX_THRESHOLD
from mamaev_watchdog.light import choose_mode
from mamaev_watchdog.settings_file import read_value, settings_path

FIELDS = ("Lux", "ExposureTime", "AnalogueGain", "ColourGains")


def measure() -> None:
    from picamera2 import Picamera2

    # Run by hand, so read the settings file, not just the service's environment.
    path = settings_path()
    raw = (
        os.environ.get("WATCHDOG_NIGHT_LUX_THRESHOLD")
        or read_value(path, "WATCHDOG_NIGHT_LUX_THRESHOLD")
        or ""
    ).strip()
    threshold = float(raw) if raw else DEFAULT_NIGHT_LUX_THRESHOLD
    tuning = (read_value(path, "WATCHDOG_CAMERA_TUNING") or "").strip() or DEFAULT_CAMERA_TUNING

    picam2 = Picamera2(tuning=Picamera2.load_tuning_file(tuning))
    try:
        picam2.configure(picam2.create_still_configuration(main={"size": (1296, 972)}))
        picam2.start()
        time.sleep(1.0)
        metadata = picam2.capture_metadata()
    finally:
        try:
            picam2.stop()
        finally:
            picam2.close()

    for field in FIELDS:
        print(f"{field}: {metadata.get(field)}")
    print(f"Mode at threshold {threshold}: {choose_mode(metadata, threshold).value}")


if __name__ == "__main__":
    measure()
