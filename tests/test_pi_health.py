import subprocess
from dataclasses import replace
from types import SimpleNamespace

from mamaev_watchdog.pi_health import (
    HealthWatch,
    PiReader,
    Readings,
    format_bytes,
    format_uptime,
)

HEALTHY = Readings(
    throttled=0,
    temp_c=50.0,
    cpu_mhz=1200,
    disk_free=24 * 10**9,
    read_only=False,
    mem_free=700 * 10**6,
    uptime_s=600.0,
)
POWER = (
    "Rex: the power supply is too weak (under-voltage), so the Pi has slowed down to protect "
    "itself. Use a better power supply or a shorter, thicker cable (5.1 V, 2.5 A)."
)
DIP_CHECK = (
    "Rex: the power supply dipped too low (under-voltage) since the last check. "
    "Check the power supply and cable (5.1 V, 2.5 A)."
)
DIP_BOOT = (
    "Rex: the power supply dipped too low (under-voltage) since the Pi started. "
    "Check the power supply and cable (5.1 V, 2.5 A)."
)


def R(**kw) -> Readings:
    return replace(HEALTHY, **kw)


def texts(watch: HealthWatch, r: Readings, new_boot: bool = False) -> list[str]:
    """The message texts of one health check."""
    return [text for *_, text in watch.check_events(r, new_boot)]


def fake_run(stdout):
    def run(args, **kwargs):
        assert args == ["vcgencmd", "get_throttled"]
        assert kwargs["timeout"] == 5
        return SimpleNamespace(stdout=stdout, returncode=0)

    return run


def fake_statvfs(path):
    return SimpleNamespace(f_bavail=6_000_000, f_frsize=4096)


def broken_statvfs(path):
    raise OSError("no such file")


def fake_root(tmp_path, options="rw,noatime"):
    files = {
        "sys/class/thermal/thermal_zone0/temp": "61224\n",
        "sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq": "600000\n",
        "proc/mounts": f"proc /proc proc rw 0 0\n/dev/mmcblk0p2 / ext4 {options} 0 0\n",
        "proc/meminfo": "MemTotal:  926000 kB\nMemAvailable:     719696 kB\n",
        "proc/uptime": "420.50 300.00\n",
    }
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return tmp_path


def test_reader_parses_everything(tmp_path):
    root = fake_root(tmp_path)
    r = PiReader(root=root, run=fake_run("throttled=0x50005\n"), statvfs=fake_statvfs).read()
    assert r == Readings(0x50005, 61.224, 600, 24_576_000_000, False, 736_968_704, 420.5)


def test_reader_sees_read_only(tmp_path):
    root = fake_root(tmp_path, options="ro,noatime")
    r = PiReader(root=root, run=fake_run("throttled=0x0\n"), statvfs=fake_statvfs).read()
    assert r.read_only is True


def test_reader_survives_missing_vcgencmd(tmp_path):
    def run(*a, **k):
        raise FileNotFoundError("vcgencmd")

    r = PiReader(root=fake_root(tmp_path), run=run, statvfs=fake_statvfs).read()
    assert r.throttled is None
    assert r.temp_c == 61.224


def test_reader_survives_vcgencmd_timeout(tmp_path):
    def run(*a, **k):
        raise subprocess.TimeoutExpired("vcgencmd", 5)

    assert (
        PiReader(root=fake_root(tmp_path), run=run, statvfs=fake_statvfs).read().throttled is None
    )


def test_reader_survives_missing_files(tmp_path):
    r = PiReader(root=tmp_path / "nothing", run=fake_run("garbage"), statvfs=broken_statvfs).read()
    assert r == Readings(None, None, None, None, None, None, None)


def test_healthy_pi_sends_nothing():
    w = HealthWatch("Rex")
    assert texts(w, R(), new_boot=True) == []
    assert texts(w, R()) == []


def test_power_appears_and_clears_once():
    w = HealthWatch("Rex")
    assert texts(w, R(throttled=0x50005)) == [POWER]
    assert texts(w, R(throttled=0x50005)) == []
    assert texts(w, R(throttled=0x50000)) == ["Rex: power OK again."]


def test_dip_between_checks_is_reported_once():
    w = HealthWatch("Rex")
    texts(w, R(throttled=0))
    assert texts(w, R(throttled=0x10000)) == [DIP_CHECK]
    assert texts(w, R(throttled=0x10000)) == []


def test_since_boot_only_after_new_boot():
    assert texts(HealthWatch("Rex"), R(throttled=0x50000), new_boot=False) == []
    assert texts(HealthWatch("Rex"), R(throttled=0x50000), new_boot=True) == [DIP_BOOT]


def test_since_boot_only_on_first_check():
    w = HealthWatch("Rex")
    texts(w, R(throttled=0), new_boot=True)
    assert w.first_check_done
    assert texts(w, R(throttled=0x10000), new_boot=True) == [DIP_CHECK]


def test_heat_hysteresis():
    w = HealthWatch("Rex")
    assert texts(w, R(temp_c=76.0)) == [
        "Rex: the Pi is too hot (76°C) and may slow down or crash. Give it more air or a heatsink."
    ]
    assert texts(w, R(temp_c=72.0)) == []
    assert w.problems(R(temp_c=72.0)) == ["heat"]
    assert texts(w, R(temp_c=69.0)) == ["Rex: temperature OK again (69°C)."]


def test_soft_temperature_limit_counts_as_heat():
    assert HealthWatch("Rex").problems(R(temp_c=60.0, throttled=0x8)) == ["heat"]


def test_heat_stays_while_soft_limit_on():
    w = HealthWatch("Rex")
    texts(w, R(temp_c=76.0))
    assert texts(w, R(temp_c=65.0, throttled=0x8)) == []


def test_disk_hysteresis():
    w = HealthWatch("Rex")
    assert texts(w, R(disk_free=850_000_000)) == ["Rex: only 850 MB free on the SD card."]
    assert texts(w, R(disk_free=1_200_000_000)) == []
    assert texts(w, R(disk_free=1_600_000_000)) == ["Rex: disk space OK again (2 GB free)."]


def test_read_only_appears_and_clears():
    w = HealthWatch("Rex")
    assert texts(w, R(read_only=True)) == [
        "Rex: the SD card has switched to read-only, so guard mode and settings can't be saved. "
        "The card may be failing: back it up and replace it."
    ]
    assert texts(w, R(read_only=False)) == ["Rex: the SD card is writable again."]


def test_unknown_reading_changes_nothing():
    w = HealthWatch("Rex")
    texts(w, R(temp_c=80.0))
    assert texts(w, R(temp_c=None, throttled=None)) == []
    assert w.problems(R(temp_c=None)) == ["heat"]


def test_unknown_throttled_keeps_since_boot_memory():
    w = HealthWatch("Rex")
    texts(w, R(throttled=0x10000))
    texts(w, R(throttled=None))
    assert texts(w, R(throttled=0x10000)) == []


def test_problems_does_not_change_state():
    w = HealthWatch("Rex")
    assert w.problems(R(temp_c=80.0)) == ["heat"]
    assert texts(w, R(temp_c=80.0)) != []


def test_problems_listed_in_order():
    r = R(throttled=1, temp_c=80.0, disk_free=1, read_only=True)
    assert HealthWatch("Rex").problems(r) == ["power", "heat", "disk", "read-only"]


def test_rename_used_in_messages():
    w = HealthWatch("Rex")
    w.rename("Shed")
    assert texts(w, R(read_only=True))[0].startswith("Shed: ")


def test_format_bytes_and_uptime():
    assert format_bytes(850_000_000) == "850 MB"
    assert format_bytes(24_400_000_000) == "24 GB"
    assert format_uptime(420) == "7 min"
    assert format_uptime(3 * 3600 + 12 * 60) == "3 h 12 min"
    assert format_uptime(2 * 86400 + 4 * 3600) == "2 d 4 h"


# -- minor fixes ---------------------------------------------------------------


def test_since_boot_waits_for_a_known_throttle_reading():
    w = HealthWatch("Rex")
    assert texts(w, R(throttled=None), new_boot=True) == []
    assert texts(w, R(throttled=0x50000), new_boot=True) == [DIP_BOOT]


def test_heat_does_not_clear_while_flags_unknown():
    w = HealthWatch("Rex")
    texts(w, R(temp_c=76.0))
    assert texts(w, R(temp_c=68.0, throttled=None)) == []
    assert w.problems(R(temp_c=68.0, throttled=None)) == ["heat"]
    assert texts(w, R(temp_c=68.0, throttled=0)) == ["Rex: temperature OK again (68°C)."]


def test_heat_alert_without_temperature():
    w = HealthWatch("Rex")
    assert texts(w, R(temp_c=None, throttled=0x8)) == [
        "Rex: the Pi is too hot and may slow down or crash. Give it more air or a heatsink."
    ]
