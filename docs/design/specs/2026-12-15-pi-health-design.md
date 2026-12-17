# Watchdog Pi health alerts and the /status command

Date: 2026-12-15
Status: approved by the owner on 2026-12-15

## Intent

The watchdog watches the room, but nothing watches the Pi. A weak power supply, heat or a failing SD card can crash the Pi or corrupt its card, and today the owner only finds out when the watchdog has already gone quiet. The owner wants:

- automatic checks of the Pi's health, at an interval they set, with a Telegram message when a problem appears or clears;
- a `/status` command that sends the full status together with a fresh photo. It replaces `/photo`.

Recon on 2026-12-15 found a live problem: `vcgencmd get_throttled` returned `0x50005` (under-voltage now, throttled now, both also since boot), the kernel logged "Undervoltage detected!", the CPU ran at 600 MHz instead of 1200, and the Pi had recently rebooted for an unknown reason.

## Goals

- A health check runs every `WATCHDOG_HEALTH_CHECK_MINUTES` (default 60) and messages the owner only when a problem appears or clears (owner's choice A: no routine reports).
- Problems checked: weak power (under-voltage), heat, low disk space, read-only SD card.
- `/status` replies with one photo, taken now, with the status as its caption. If the photo fails, the status goes as text with a note.
- `/photo` is removed. `/status` takes over its eyes reaction.

## Non-goals

- Routine status reports (hourly or daily) when nothing changed. The owner picked "only on change".
- Wi-Fi signal: the Pi is wired (`eth0`). The status shows nothing about Wi-Fi.
- Fixing anything automatically (no reboots, no power changes).
- Keeping a history of problems. No new files.
- Eyes changes beyond moving the `/photo` reaction to `/status`.
- Inline buttons under alerts: a separate, later feature.

## Anti-goals

- Repeated alerts for the same ongoing problem.
- Any new SD card writes (the checks only read).
- A health check that can block or crash the bot (a failing `vcgencmd` must not break anything).
- Losing photo quality or the day/night logic that `/photo` has today.

## Constraints

- Everything the checks need is readable without `sudo`: the Pi user is in the `video` group, so `vcgencmd` works.
- Tests run on a Mac: the readers (subprocess, `/sys`, `/proc`, `statvfs`) are injectable and faked in tests.
- `/status` uses the camera the same way `/photo` does today: through `CameraManager`, in a thread with the capture timeout, and a hang is a freeze. It works while guarding.
- Owner's private chat only (`access_guard`), the watchdog name in every message, and the repo rules in `AGENTS.md`.
- Telegram captions are limited to 1024 characters. The status must fit.

## Approaches

1. **Health module in the bot (picked).** It reads what the Pi already reports (`vcgencmd get_throttled`, the thermal zone, free disk space, mount options). A background task runs it every N minutes, and `/status` runs it on demand. Alerts use the bot's existing sending and retry.
2. **Watching the kernel log** for "Undervoltage detected" lines: instant, but it doesn't fit an interval setting, depends on log wording and covers only power.
3. **A separate systemd timer and script:** it needs its own copy of the bot token and Telegram code, and has to share the camera with the bot for `/status`.

## Design

### The setting

- `WATCHDOG_HEALTH_CHECK_MINUTES`, default `60`, allowed 1 to 1440. Parsed in `config.py` like `WATCHDOG_GUARD_CHECK_SECONDS`: a bad value is a config error (the service stops with a clear message). Listed in `deploy/watchdog.env.example` and the README.
- A change needs a service restart, like the other config settings.

### Readings

| Reading | Source | Notes |
|---|---|---|
| Throttle flags | `vcgencmd get_throttled` | Bit 0 under-voltage now, bit 1 ARM frequency capped now, bit 2 throttled now, bit 3 soft temperature limit now; bits 16-19 the same "since boot". |
| Temperature | `/sys/class/thermal/thermal_zone0/temp` | Millidegrees. |
| CPU speed | `/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq` | kHz. Shown only in `/status`. |
| Free disk | `os.statvfs("/")` | Bytes available to the user. |
| Read-only | `/proc/mounts`, the `/` entry | `ro` in its options. |
| Free memory | `/proc/meminfo`, `MemAvailable` | Shown only in `/status`. |
| Uptime | `/proc/uptime` | Shown only in `/status`. |

Any reading that fails (missing command, timeout of 5 s on `vcgencmd`, unreadable file) is "unknown". Unknown is shown as such in `/status`, logged once as a warning, and never raises an alert or clears one.

### Problems

Each check works out which problems are active now:

- **Power:** under-voltage now (bit 0). Clears at a check where bit 0 is off.
  - **Dips between checks (builder's call):** the checker remembers the last "since boot" flag (bit 16). If it turns on between two checks while bit 0 is off at the check, one alert says the power dipped since the last check. Nothing clears it (it's already over).
  - **Dips before the bot started (builder's call):** at the first check after a **new Pi boot** (the boot ID changed, which `restore_and_greet` already knows), if bit 16 is on and bit 0 is off, one alert says it dipped since the Pi started. After a bot-only restart (deploy, crash) this alert isn't repeated, matching today's quiet restarts.
  - Limit to document: once the "since boot" flag is on, later dips that come and go between checks aren't seen, because the flag can't be reset without a reboot. Shorter intervals catch more.
- **Heat:** temperature 75°C or more, or the soft temperature limit active now (bit 3). Clears when the temperature is below 70°C and bit 3 is off.
- **Disk:** less than 1 GB free. Clears at 1.5 GB or more (so it doesn't flap around the line).
- **Read-only:** `/` mounted read-only. Clears when it's writable again.

### Alerts

One message per problem when it appears, and one when it clears. Exact texts (with the watchdog name):

- Power: `{name}: the power supply is too weak (under-voltage), so the Pi has slowed down to protect itself. Use a better power supply or a shorter, thicker cable (5.1 V, 2.5 A).`
- Power, since boot: `{name}: the power supply dipped too low (under-voltage) since the Pi started. Check the power supply and cable (5.1 V, 2.5 A).`
- Power, between checks: `{name}: the power supply dipped too low (under-voltage) since the last check. Check the power supply and cable (5.1 V, 2.5 A).`
- Heat: `{name}: the Pi is too hot ({temp}°C) and may slow down or crash. Give it more air or a heatsink.`
- Disk: `{name}: only {free} free on the SD card.` (`{free}` like `850 MB`)
- Read-only: `{name}: the SD card has switched to read-only, so guard mode and settings can't be saved. The card may be failing: back it up and replace it.`
- Cleared: `{name}: power OK again.`, `{name}: temperature OK again ({temp}°C).`, `{name}: disk space OK again ({free} free).`, `{name}: the SD card is writable again.`

Timing:

- The first check runs right after the startup greeting, then every N minutes.
- Which problems are active is kept in RAM only. After a bot restart (deploy, crash) the first check announces problems that are still active again. Accepted: it's at most one message per problem per restart, and it's still true.
- If a message can't be sent (no internet), it waits in a small outbox and is sent after the next good Telegram probe (the existing `on_probe_ok` path). If a problem cleared before its alert went out, both messages are dropped.

### /status

- Replies with one photo, captured exactly like `/photo` today (day or night mode, the running camera while guarding, capture timeout and freeze handling). The caption holds the status below.
- If the capture fails or hangs: the status as a text message, ending with `Photo failed: camera error.` A hang still records a freeze and restarts the bot, after the text is sent.
- The eyes get `Event("status")`, which plays today's photo reaction (wide stare, `*` flash, blink). The `photo` event is renamed `status` in `link.EVENTS` and the animator's reactions.

Caption layout (example, every line always present, "unknown" where a reading failed):

```
Watchdog status, 15 Dec 2026 12:30:05
Guard: on, camera can see the room
Telegram: OK
Power: too weak now (under-voltage)
CPU: 62°C, 600 MHz (slowed down)
Disk: 24 GB free, memory 700 MB free
Up: 3 h 12 min
Light: 85 lux, night photo
Last motion: 14:02:11
Problems: power
```

- `Guard:` is `off`, `on, camera can see the room`, or `on, camera blocked`.
- `Power:` is `OK`, `too weak now (under-voltage)`, or `OK now, dipped since boot`.
- `CPU:` adds `(slowed down)` when bit 1 or bit 2 is set now.
- `Light:` comes from the photo just taken (lux and day or night). Without a photo: the camera's last known light level, or `unknown`.
- `Last motion:` the wall-clock time of the last motion detected since guard started, burst or follow (builder's call), kept in RAM; `none since guard started`; or `-` when resting.
- `Problems:` lists active problems by name, or `none`.
- **`/status` only reads (builder's call).** It takes fresh readings for the caption and works out the `Problems:` line from them, using the stored state for the clear-thresholds (72°C after a heat alert still counts as hot). It never changes the stored state and never sends alerts: only the scheduled check does, so the two can't race or double-alert.

### /photo removed

- Removed from the handlers, the Telegram command list (`set_my_commands`), `/help` and the README. `/status` takes its place in the list: `("status", "Status and a photo now")`.
- Typing `/photo` gets the normal "Unknown command" reply.

### Logs

One info line per check result change ("Health: power problem", "Health: power OK"), a debug line per check. Nothing per check above debug when nothing changed.

## Left to the builder

- Module and function names (suggested `pi_health.py`, so it isn't confused with the existing `health.py`, which tracks Telegram health).
- How the outbox and the problem state are laid out, and how the check task is started and cancelled alongside the heartbeat task.
- Number formatting details (MB or GB, minutes and hours in the uptime), as long as the caption stays short.
- README updates: a "Pi health" section, the setting in the settings table, `/status` in the command table, `/photo` removed, and the reinstall guide's checks using `/status`.
