from mamaev_watchdog.config import DEFAULT_NIGHT_LUX_THRESHOLD
from mamaev_watchdog.light import Mode, choose_mode


def test_bright_is_day():
    assert choose_mode({"Lux": 120.0}, 5.0) is Mode.DAY


def test_threshold_is_day():
    assert choose_mode({"Lux": 5.0}, 5.0) is Mode.DAY


def test_dark_is_night():
    assert choose_mode({"Lux": 0.4}, 5.0) is Mode.NIGHT


def test_missing_lux_is_night():
    assert choose_mode({}, 5.0) is Mode.NIGHT


# Measured in the owner's room on 2026-12-14 with the IR LEDs always on.
def test_measured_dark_room_is_night_at_default_threshold():
    assert choose_mode({"Lux": 60.0}, DEFAULT_NIGHT_LUX_THRESHOLD) is Mode.NIGHT


def test_measured_lamp_lit_room_is_day_at_default_threshold():
    assert choose_mode({"Lux": 251.0}, DEFAULT_NIGHT_LUX_THRESHOLD) is Mode.DAY
