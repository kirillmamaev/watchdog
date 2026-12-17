"""The Pi's own health: power, heat, disk space and the SD card.

Readings come from what the Pi already reports, without sudo and without
writing anything: `vcgencmd get_throttled`, /sys and /proc, and statvfs.
A reading that fails is None ("unknown"): it never raises an alert or clears one.

HealthWatch turns readings into messages, only when a problem appears or clears.
The problem state lives in RAM.
"""

import logging
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

# vcgencmd get_throttled bits
UNDER_VOLTAGE_NOW = 1 << 0
FREQ_CAPPED_NOW = 1 << 1
THROTTLED_NOW = 1 << 2
SOFT_TEMP_LIMIT_NOW = 1 << 3
UNDER_VOLTAGE_SINCE_BOOT = 1 << 16

HOT_C = 75.0
COOL_C = 70.0
LOW_DISK = 1_000_000_000
DISK_OK = 1_500_000_000
VCGENCMD_TIMEOUT_S = 5

POWER = "power"
HEAT = "heat"
DISK = "disk"
READ_ONLY = "read-only"
PROBLEMS = (POWER, HEAT, DISK, READ_ONLY)

ADVICE = "Check the power supply and cable (5.1 V, 2.5 A)."
TEXTS = {
    (POWER, "appear"): (
        "{name}: the power supply is too weak (under-voltage), so the Pi has slowed down to "
        "protect itself. Use a better power supply or a shorter, thicker cable (5.1 V, 2.5 A)."
    ),
    (POWER, "clear"): "{name}: power OK again.",
    (HEAT, "appear"): (
        "{name}: the Pi is too hot ({temp}°C) and may slow down or crash. "
        "Give it more air or a heatsink."
    ),
    (HEAT, "clear"): "{name}: temperature OK again ({temp}°C).",
    (HEAT, "appear-no-temp"): (
        "{name}: the Pi is too hot and may slow down or crash. Give it more air or a heatsink."
    ),
    (DISK, "appear"): "{name}: only {free} free on the SD card.",
    (DISK, "clear"): "{name}: disk space OK again ({free} free).",
    (READ_ONLY, "appear"): (
        "{name}: the SD card has switched to read-only, so guard mode and settings can't be "
        "saved. The card may be failing: back it up and replace it."
    ),
    (READ_ONLY, "clear"): "{name}: the SD card is writable again.",
}
DIP_SINCE_CHECK = (
    "{name}: the power supply dipped too low (under-voltage) since the last check. " + ADVICE
)
DIP_SINCE_BOOT = (
    "{name}: the power supply dipped too low (under-voltage) since the Pi started. " + ADVICE
)


@dataclass(frozen=True)
class Readings:
    throttled: int | None
    temp_c: float | None
    cpu_mhz: int | None
    disk_free: int | None  # bytes
    read_only: bool | None
    mem_free: int | None  # bytes
    uptime_s: float | None


def format_bytes(n: int) -> str:
    if n < 10**9:
        return f"{round(n / 10**6)} MB"
    return f"{round(n / 10**9)} GB"


def format_uptime(seconds: float) -> str:
    minutes = int(seconds // 60)
    days, minutes = divmod(minutes, 24 * 60)
    hours, minutes = divmod(minutes, 60)
    if days:
        return f"{days} d {hours} h"
    if hours:
        return f"{hours} h {minutes} min"
    return f"{minutes} min"


class PiReader:
    def __init__(
        self,
        root: Path = Path("/"),
        run: Callable = subprocess.run,
        statvfs: Callable = os.statvfs,
    ) -> None:
        self.root = root
        self.run = run
        self.statvfs = statvfs
        self._warned: set[str] = set()

    def _failed(self, what: str) -> None:
        if what in self._warned:
            logger.debug("Could not read %s", what, exc_info=True)
        else:
            self._warned.add(what)
            logger.warning("Could not read %s", what, exc_info=True)

    def _text(self, relative: str) -> str:
        return (self.root / relative).read_text()

    def _throttled(self) -> int | None:
        try:
            out = self.run(
                ["vcgencmd", "get_throttled"],
                capture_output=True,
                text=True,
                timeout=VCGENCMD_TIMEOUT_S,
            ).stdout
            return int(out.strip().split("=", 1)[1], 16)
        except Exception:
            self._failed("throttle flags")
            return None

    def _temp(self) -> float | None:
        try:
            return int(self._text("sys/class/thermal/thermal_zone0/temp").strip()) / 1000
        except Exception:
            self._failed("temperature")
            return None

    def _cpu(self) -> int | None:
        try:
            khz = self._text("sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq")
            return int(khz.strip()) // 1000
        except Exception:
            self._failed("CPU speed")
            return None

    def _disk(self) -> int | None:
        try:
            st = self.statvfs(str(self.root))
            return st.f_bavail * st.f_frsize
        except Exception:
            self._failed("free disk space")
            return None

    def _read_only(self) -> bool | None:
        try:
            for line in self._text("proc/mounts").splitlines():
                parts = line.split()
                if len(parts) >= 4 and parts[1] == "/":
                    return "ro" in parts[3].split(",")
            raise ValueError("no / mount")
        except Exception:
            self._failed("mount options")
            return None

    def _mem(self) -> int | None:
        try:
            for line in self._text("proc/meminfo").splitlines():
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
            raise ValueError("no MemAvailable")
        except Exception:
            self._failed("free memory")
            return None

    def _uptime(self) -> float | None:
        try:
            return float(self._text("proc/uptime").split()[0])
        except Exception:
            self._failed("uptime")
            return None

    def read(self) -> Readings:
        return Readings(
            throttled=self._throttled(),
            temp_c=self._temp(),
            cpu_mhz=self._cpu(),
            disk_free=self._disk(),
            read_only=self._read_only(),
            mem_free=self._mem(),
            uptime_s=self._uptime(),
        )


class HealthWatch:
    def __init__(self, name: str) -> None:
        self.name = name
        self.active: set[str] = set()
        self.first_check_done = False
        self._since_boot: bool | None = None  # bit 16 at the last check

    def rename(self, name: str) -> None:
        self.name = name

    def _is_active(self, problem: str, r: Readings, was: bool) -> bool | None:
        """Is the problem active for these readings? None when the reading is unknown."""
        if problem == POWER:
            return None if r.throttled is None else bool(r.throttled & UNDER_VOLTAGE_NOW)
        if problem == HEAT:
            soft = r.throttled is not None and bool(r.throttled & SOFT_TEMP_LIMIT_NOW)
            if r.temp_c is None:
                return True if soft else None
            if was:
                if r.temp_c >= COOL_C or soft:
                    return True
                # Clearing needs both: cool enough and the soft limit known to be off.
                return None if r.throttled is None else False
            return r.temp_c >= HOT_C or soft
        if problem == DISK:
            if r.disk_free is None:
                return None
            return r.disk_free < DISK_OK if was else r.disk_free < LOW_DISK
        return r.read_only  # READ_ONLY

    def problems(self, r: Readings) -> list[str]:
        """Active problems for these readings, without changing the stored state."""
        out = []
        for problem in PROBLEMS:
            was = problem in self.active
            now = self._is_active(problem, r, was)
            if now if now is not None else was:
                out.append(problem)
        return out

    def _text(self, problem: str, kind: str, r: Readings) -> str:
        if problem == HEAT and kind == "appear" and r.temp_c is None:
            kind = "appear-no-temp"
        temp = f"{r.temp_c:.0f}" if r.temp_c is not None else "?"
        free = format_bytes(r.disk_free) if r.disk_free is not None else "?"
        return TEXTS[(problem, kind)].format(name=self.name, temp=temp, free=free)

    def check_events(self, r: Readings, new_boot: bool = False) -> list[tuple[str, str, str]]:
        """Update the stored state; return (problem, kind, text) for each message to send."""
        events = []
        for problem in PROBLEMS:
            was = problem in self.active
            now = self._is_active(problem, r, was)
            if now is None or now == was:
                continue
            if now:
                self.active.add(problem)
                events.append((problem, "appear", self._text(problem, "appear", r)))
            else:
                self.active.discard(problem)
                events.append((problem, "clear", self._text(problem, "clear", r)))
            logger.info("Health: %s %s", problem, "problem" if now else "OK")

        if r.throttled is not None:
            since_boot = bool(r.throttled & UNDER_VOLTAGE_SINCE_BOOT)
            under_now = bool(r.throttled & UNDER_VOLTAGE_NOW)
            if since_boot and not under_now:
                if not self.first_check_done and new_boot:
                    events.append((POWER, "once", DIP_SINCE_BOOT.format(name=self.name)))
                elif self._since_boot is False:
                    events.append((POWER, "once", DIP_SINCE_CHECK.format(name=self.name)))
            self._since_boot = since_boot
            # "Since the Pi started" needs a known reading, so wait for one.
            self.first_check_done = True
        logger.debug("Health check: %s", r)
        return events
