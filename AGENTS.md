# watchdog

A Raspberry Pi watchdog: a Telegram bot with a camera (photos, guard mode with motion bursts) and animated ASCII eyes on the Pi's screen, if it has one. A personal project, open to anyone who wants to run their own. Read `README.md` first: it's the full reinstall and operating guide.

## Rules

- **No personal names** anywhere in code, docs, tests or commit messages. Write "the owner" (pronoun: they) or "your Pi user". The only exception is the author credit (the author's name, email and GitHub handle) in `LICENSE`, `pyproject.toml` and the README's licence section. Don't repeat it anywhere else: write "the author credit".
- **Landing work:** do the owner's own work on a branch. When the owner says so, squash it into one commit on `main`, push it (`git push origin main`), then delete the branch. Contributions from others come as pull requests, which the owner reviews.
- **No hard-coded machine values:** every hardware- or machine-specific value (host, screen, display, font, camera tuning file, light levels) is a setting with a default, asked by `scripts/setup.sh` or the camera tool (`python -m mamaev_watchdog.camera_setup`). Never hard-code one in code or scripts.
- **Shell scripts stay bash 3.2-compatible** (macOS's bash): no associative arrays, no `${var,,}`, no `mapfile`. Never `source` `watchdog.local.env`: parse its `KEY=value` lines (`scripts/lib/common.sh`).
- **Wording:** messages talk about the camera view, never "the room": the Pi may be anywhere.

## Privacy and secrets

This repo is public. The global privacy rules apply. For this project:

- Placeholders: bot token `123456789:replace-with-your-bot-token`, Telegram IDs `000000000` and `123456789`. Example host `watchdog.lan`, example IP `192.168.1.50`.
- Never commit `watchdog.env` or `watchdog.local.env` (any `*.local.env`).
- Camera frames and photos from a real Pi, and logs from it, are private.
- Light levels and test results can stay as examples ("a dark room", "a lamp on").

## The Pi

- Reach it with `ssh <WATCHDOG_HOST>`, the host in `watchdog.local.env` in the repo root (default `watchdog.lan`). An alias in `~/.ssh/config` sets the user and key. `scripts/deploy.sh` reads the same file; `WATCHDOG_HOST` in the environment wins.
- `sudo` needs the owner's password, so agents can't run it. System changes go into `scripts/setup-pi.sh` (idempotent, `[ok]`/`[changed]`/`[skip]` per step, and it must still run on its own with its defaults), which the owner runs, usually through `scripts/setup.sh`.
- Deploy with `scripts/deploy.sh`. It never uses `sudo`; it restarts the bot service and the eyes. With `WATCHDOG_SCREEN=no` it removes the eyes block from `~/.profile` instead.
- A deploy restarts the bot, which ends an active snooze, drops the tamper reference pictures and restarts guarding with its start delay. Ask before deploying while the owner may be testing.
- Logs: `journalctl --user-unit mamaev-watchdog` (bot) and `journalctl -t mamaev-eyes` (eyes). Both are in RAM and lost on reboot.

## Code

- Python package `mamaev_watchdog` (installed as `mamaev-watchdog`), in `src/`. Never name it `watchdog` (PyPI clash).
- Set up on your computer: `python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'`.
- Test and lint: `.venv/bin/pytest -q` and `.venv/bin/ruff check . && .venv/bin/ruff format --check .`.
- One test: `.venv/bin/pytest tests/test_tamper.py::<test_name> -q`.
- Bot tests share the `context` fixture from `tests/conftest.py`: the real `BotState` with fakes (`context.state`), a fake bot, a waiting guard loop and the snooze on fake time (`context.fake_time`). Build state only with `make_state` (`tests/fakes.py`), which calls the production factory: never by hand. Shared fakes and helpers (`FakeManager`, `FakeSender`, `FakeReader`, `FakeTime`, `make_state`, `context_for`, `make_update`) are in `tests/fakes.py`. Test files never import from each other.
- Try the eyes on your computer: `.venv/bin/python -m mamaev_watchdog.eyes` in an 80x24 terminal.
- Camera setup on the Pi (stops and restarts the service itself): `~/mamaev-watchdog/.venv/bin/python -m mamaev_watchdog.camera_setup`. One light reading, with the service stopped: `~/mamaev-watchdog/.venv/bin/python -m mamaev_watchdog.measure`.
- The bot token and user ID reach the Pi only through `python -m mamaev_watchdog.credentials`, over SSH stdin: never in a command line, never printed, never on the user's computer.
- `picamera2`, numpy and Pillow come from apt on the Pi. Never import `picamera2` at module level, so tests run on any computer with fakes. CI (`.github/workflows/test.yml`) runs the tests and lint on Python 3.11 and 3.13.
- Only the owner's private chat gets replies, photos or alerts (`access_guard` in `bot.py`). Group chats get nothing, even from the owner. Keep this for every new command.
- One owner of the camera: `CameraManager`. Camera calls run in threads with a timeout; a hung call restarts the bot.
- The bot and the eyes are separate processes. The bot sends events and a status heartbeat over a Unix datagram socket (`link.py`), fire-and-forget: the eyes can never block or break the bot.
- The eyes aren't a systemd service. A loop in `~/.profile` (`deploy/eyes-profile.sh`) runs them on tty1.
- The socket lives in `$XDG_RUNTIME_DIR`, or `~/.cache` without it. Never in `/tmp`.

## How it fits together

- **Startup:** `__main__.py` loads `config.py`. A bad setting exits with code 2, which systemd never restarts (`RestartPreventExitStatus=2`). `build_application` in `bot.py` makes the shared state with `new_bot_state` (`runtime.py`), stores it in `app.bot_data` under one key and adds the handlers. Handlers get it with `bot_state(context)`. `BotState` is a typed dataclass: add a field (with a type, and in `new_bot_state` if it comes from the config) rather than a loose key, and don't add `.get`-style fallbacks for fields the factory always sets. `access_guard` runs before every other handler (group -1).
- **Background tasks:** `_post_init` starts `heartbeat` (`health.py`: the Telegram probe and the status sent to the eyes), `restore_and_greet` and `health_loop` (`pi_health.py`). `/guard` starts `state.guard_loop` as `state.guard_task`. `_post_shutdown` cancels each task field (heartbeat, guard, health, blind retry and the snooze timer): add every new task there.
- **Waiting messages** (`notices.py`): `state.outbox`, an `Outbox` in RAM, holds the greeting, free-text notices (merged into one message) and health messages until Telegram takes them, in order (a notice joins the first notice still waiting, up to Telegram's 4,096 characters). A message Telegram refuses for good (`BadRequest`, `Forbidden`) is logged and dropped. Add with `add`, `add_notice` or `add_health`, then `await flush_outbox(state, bot)`; `on_probe_ok` flushes after every good probe. Don't send these directly or keep a second queue: that's how a message overtakes, overwrites or deletes another.
- **Guard loop** (`guard.py`): each frame goes to `MotionDetector` (`motion.py`), then `GuardLogic` picks a burst or a follow-up. Frames without motion go to `SceneWatch` (`tamper.py`). The detection code is pure numpy and takes the time as an argument; the loop gets `clock`, `sleep` and `to_thread` from `GuardContext`, so tests drive it with fakes and no real waiting.
- **Snooze** (`snooze.py`): `state.snooze`, a `Snooze`, holds back motion and tamper alerts (`hold_motion`, `hold_tamper`) and calls back once with what it held when its timer ends. It gets `clock` and `sleep` injected, so tests run it on fake time.
- **Camera hang:** a hung capture thread can't be cancelled, so `_exit_for_restart` calls `os._exit(1)` and systemd restarts the bot.
- **Across restarts:** only the guard mode (`state.py`) and the settings file survive. The snooze and the tamper reference pictures are in RAM only.
- **Eyes:** `animator.py` is pure logic with the time passed in; `app.py` draws with curses. The eyes read the settings file themselves (`eyes/settings.py`), not through `config.py`.
- **Logging:** keep `httpx` and `httpcore` at WARNING and `telegram` at INFO or above, even at DEBUG. Otherwise the bot token ends up in the journal.

## SD card wear

- No scheduled writes to the SD card. The state file (`~/.local/state/mamaev-watchdog/state.json`) is written only when something changes; resuming the same mode writes nothing.
- Logs go to the journal (RAM), never to files. Photos stay in memory.
- Measure before and after changes that might write: compare `mmcblk0` sectors in `/proc/diskstats` over a few minutes.

## Settings

- `~/.config/mamaev-watchdog/watchdog.env` on the Pi is the source of truth. It holds the bot token: never print it, log it or send it anywhere.
- Commands that change settings (`/ignore`, `/rename`) edit only their own line, atomically (`settings_file.update_value`). Every setting is listed in `deploy/watchdog.env.example` and the README, and every optional one has a default.

## Docs

- Design docs go in `docs/design/specs/YYYY-MM-DD-<topic>-design.md` and plans in `docs/design/plans/YYYY-MM-DD-<topic>.md`, whatever a planning tool's default folder is. Owner decisions made later are appended to the design doc.
- Designs, plans and their appended decisions are published too: the global privacy rules and the examples under "Privacy and secrets" apply. Re-read a doc for this before committing it.
- Keep the README complete enough to rebuild a Pi from a blank SD card.
