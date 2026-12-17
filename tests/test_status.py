from datetime import datetime

from mamaev_watchdog.pi_health import Readings
from mamaev_watchdog.status import status_caption

NOW = datetime(2026, 12, 15, 12, 30, 5)
UNKNOWN = Readings(None, None, None, None, None, None, None)


def test_caption_matches_spec_example():
    text = status_caption(
        name="Watchdog",
        now=NOW,
        readings=Readings(0x50005, 62.3, 600, 24 * 10**9, False, 700 * 10**6, 3 * 3600 + 12 * 60),
        problems=["power"],
        guarding=True,
        blind=False,
        telegram_ok=True,
        lux=85.0,
        mode="night",
        last_motion=datetime(2026, 12, 15, 14, 2, 11),
    )
    assert text == (
        "Watchdog status, 15 Dec 2026 12:30:05\n"
        "Guard: on, camera view clear\n"
        "Telegram: OK\n"
        "Power: too weak now (under-voltage)\n"
        "CPU: 62°C, 600 MHz (slowed down)\n"
        "Disk: 24 GB free, memory 700 MB free\n"
        "Up: 3 h 12 min\n"
        "Light: 85 lux, night photo\n"
        "Last motion: 14:02:11\n"
        "Problems: power"
    )


def test_caption_all_unknown_resting():
    text = status_caption(
        name="Rex",
        now=NOW,
        readings=UNKNOWN,
        problems=[],
        guarding=False,
        blind=False,
        telegram_ok=True,
        lux=None,
        mode=None,
        last_motion=None,
    )
    assert "Guard: off" in text
    assert "Power: unknown" in text
    assert "CPU: unknown, unknown" in text
    assert "Disk: unknown free, memory unknown free" in text
    assert "Up: unknown" in text
    assert "Light: unknown" in text
    assert "Last motion: -" in text
    assert text.endswith("Problems: none")


def test_caption_blind_and_dipped_since_boot():
    text = status_caption(
        name="Rex",
        now=NOW,
        readings=Readings(0x10000, 50.0, 1200, 24 * 10**9, False, 7 * 10**8, 60),
        problems=[],
        guarding=True,
        blind=True,
        telegram_ok=False,
        lux=300.0,
        mode=None,
        last_motion=None,
    )
    assert "Guard: on, camera view blocked" in text
    assert "Telegram: down" in text
    assert "Power: OK now, dipped since boot" in text
    assert "CPU: 50°C, 1200 MHz\n" in text
    assert "Light: 300 lux\n" in text
    assert "Last motion: none since guard started" in text


def test_caption_power_ok():
    text = status_caption(
        name="Rex",
        now=NOW,
        readings=Readings(0, 50.0, 1200, 24 * 10**9, False, 7 * 10**8, 60),
        problems=[],
        guarding=False,
        blind=False,
        telegram_ok=True,
        lux=None,
        mode=None,
        last_motion=None,
    )
    assert "Power: OK\n" in text


def test_caption_fits_telegram():
    text = status_caption(
        name="N" * 32,
        now=NOW,
        readings=Readings(0x5000F, 85.5, 1200, 999 * 10**9, True, 999 * 10**6, 999 * 86400),
        problems=["power", "heat", "disk", "read-only"],
        guarding=True,
        blind=True,
        telegram_ok=False,
        lux=99999.0,
        mode="night",
        last_motion=NOW,
    )
    assert len(text) <= 1024


def test_last_motion_on_another_day_shows_the_date():
    text = status_caption(
        name="Rex",
        now=NOW,
        readings=UNKNOWN,
        problems=[],
        guarding=True,
        blind=False,
        telegram_ok=True,
        lux=None,
        mode=None,
        last_motion=datetime(2026, 12, 14, 23, 59, 1),
    )
    assert "Last motion: 14 Dec 23:59:01" in text


def test_caption_camera_not_working():
    text = status_caption(
        name="Rex",
        now=NOW,
        readings=UNKNOWN,
        problems=[],
        guarding=True,
        blind=False,
        telegram_ok=True,
        lux=None,
        mode=None,
        last_motion=None,
        camera_failing=True,
    )
    assert "Guard: on, camera not working" in text
