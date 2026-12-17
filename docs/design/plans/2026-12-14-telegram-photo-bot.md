# Telegram Photo Bot Implementation Plan

**Goal:** A Telegram bot on the Raspberry Pi that replies to `/photo` from one allowed user with a fresh day or night photo.

**Architecture:** One Python process (`python -m mamaev_watchdog`) runs a `python-telegram-bot` long-polling application. Pure logic (config, day/night choice, caption, access guard, handlers) is tested on the Mac with a fake camera. `PiCamera` wraps `picamera2` and is only exercised on the Pi. A systemd **user** service runs it, and `scripts/deploy.sh` copies the code over SSH.

**Tech Stack:** Python 3.13 on the Pi (3.11+ supported), `python-telegram-bot` 22.x, `picamera2` (apt, Pi only), Pillow (apt dependency of picamera2), pytest + pytest-asyncio, ruff, systemd user units, rsync over SSH.

**Spec:** `docs/design/specs/2026-12-14-telegram-photo-bot-design.md`

## Global Constraints

- Python import package: `mamaev_watchdog`. Distribution name: `mamaev-watchdog`. Never `watchdog` (clashes with the PyPI package). Service, app folder and config folder all use `mamaev-watchdog`.
- `requires-python = ">=3.11"`. Pi runs 3.13.5. Mac dev venv uses the Homebrew `python3`.
- `picamera2` comes from apt (`python3-picamera2`), never pip. It must not be imported at module top level anywhere, so the package and tests import on the Mac.
- Pi venv: `~/mamaev-watchdog/.venv`, created with `--system-site-packages`.
- Config: env file `~/.config/mamaev-watchdog/watchdog.env` on the Pi, mode `600`, loaded by systemd `EnvironmentFile=`. Never committed. Example in repo: `deploy/watchdog.env.example`.
- Env keys: `WATCHDOG_BOT_TOKEN` (required), `WATCHDOG_ALLOWED_USER_ID` (required, int), `WATCHDOG_NIGHT_LUX_THRESHOLD` (float, default `5.0` until calibrated in Task 6), `WATCHDOG_LOG_LEVEL` (default `INFO`).
- Long polling timeout: 30 seconds. Only `message` updates are requested.
- NoIR tuning file `ov5647_noir.json` is always loaded.
- Capture size `1296x972`. Day settle about 1 second. Night: frame duration up to 1 second, total request about 10 seconds.
- Day budget about 5 seconds, night about 10 seconds, camera off between requests.
- Photos are never written to disk. JPEG bytes live in memory only.
- Non-allowed users get no reply. Log their user ID only, never message text.
- User-facing text uses straight quotes and hyphens, no em or en dashes.
- No `sudo` inside `deploy.sh` or the app. System changes live only in `scripts/setup-pi.sh`, which the owner runs with `sudo` by hand.
- `README.md` is the single, complete guide for reinstalling on a brand new Pi from this repo.
- Commits follow Conventional Commits, lowercase description, no signatures. Work on branch `feat/telegram-photo-bot`.

## Review Focus

1. **A stranger sends `/photo`:** no reply of any kind, a log line with their user ID, and no camera start. Pinned in Task 3 (`test_guard_blocks_other_user`).
2. **Two `/photo` commands in quick succession:** both get a photo, captures never overlap. Pinned in Task 3 (`test_photo_requests_are_serialised`).
3. **Camera fails or is busy** (for example, `rpicam-still` running in an SSH session): the owner gets "Camera error, see logs", the bot keeps serving, the camera is released. Pinned in Task 3 (`test_photo_camera_error_replies_and_survives`) and Task 4 (`close()` in `finally`).
4. **Bad or missing config** (no token, user ID not a number, threshold not a number): startup fails with a message that names the key, not a traceback deep in the library. Pinned in Task 1.
5. **Updates with no user** (channel posts, service messages, `effective_user is None`): ignored without an exception. Pinned in Task 3 (`test_guard_blocks_update_without_user`).

---

## File Structure

| File | Responsibility |
| --- | --- |
| `pyproject.toml` | Package metadata, deps, pytest and ruff config |
| `.gitignore` | `.venv/`, caches, `*.env` (keeps `*.env.example`) |
| `src/mamaev_watchdog/__init__.py` | Package marker, `__version__ = "0.1.0"` |
| `src/mamaev_watchdog/config.py` | `Config` and `load_config` from an env mapping |
| `src/mamaev_watchdog/light.py` | `Mode` and `choose_mode` from camera metadata |
| `src/mamaev_watchdog/photo.py` | `Photo`, `Camera` protocol, `format_caption` |
| `src/mamaev_watchdog/camera.py` | `PiCamera`, the only `picamera2` user |
| `src/mamaev_watchdog/bot.py` | Handlers, access guard, `build_application` |
| `src/mamaev_watchdog/__main__.py` | Entry point: config, logging, run polling |
| `src/mamaev_watchdog/measure.py` | On-Pi calibration: prints metadata for one capture |
| `deploy/mamaev-watchdog.service` | systemd user unit |
| `deploy/watchdog.env.example` | Config template |
| `scripts/deploy.sh` | Copy to Pi, install, restart service |
| `README.md` | Setup, deploy, operate, troubleshoot |
| `tests/test_config.py`, `tests/test_light.py`, `tests/test_photo.py`, `tests/test_bot.py` | Unit tests (Mac) |

---

### Task 1: Project scaffold and config loading

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `src/mamaev_watchdog/__init__.py`, `src/mamaev_watchdog/config.py`, `deploy/watchdog.env.example`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces:
  - `class ConfigError(Exception)`
  - `@dataclass(frozen=True) class Config: bot_token: str; allowed_user_id: int; night_lux_threshold: float = 5.0; log_level: str = "INFO"`
  - `def load_config(env: Mapping[str, str]) -> Config`

- [ ] **Step 1: Create `pyproject.toml`**

Build backend `hatchling`, `src` layout. Dependencies: `python-telegram-bot>=22,<23`. Optional `dev` extra: `pytest`, `pytest-asyncio`, `ruff`. Pillow is not a dependency: on the Pi it comes with `python3-picamera2`, and only `camera.py` uses it, inside `capture`. `[tool.pytest.ini_options] asyncio_mode = "auto"`, `testpaths = ["tests"]`. `[tool.ruff] line-length = 100`, `target-version = "py311"`.

- [ ] **Step 2: Create the dev venv**

Run: `python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'`
Expected: installs without errors.

- [ ] **Step 3: Write the failing tests in `tests/test_config.py`**

```python
import pytest

from mamaev_watchdog.config import Config, ConfigError, load_config

BASE = {"WATCHDOG_BOT_TOKEN": "123:abc", "WATCHDOG_ALLOWED_USER_ID": "42"}

def test_loads_required_and_defaults():
    assert load_config(BASE) == Config(bot_token="123:abc", allowed_user_id=42,
                                       night_lux_threshold=5.0, log_level="INFO")

def test_loads_optional_values():
    cfg = load_config({**BASE, "WATCHDOG_NIGHT_LUX_THRESHOLD": "12.5",
                       "WATCHDOG_LOG_LEVEL": "debug"})
    assert cfg.night_lux_threshold == 12.5
    assert cfg.log_level == "DEBUG"

@pytest.mark.parametrize("missing", ["WATCHDOG_BOT_TOKEN", "WATCHDOG_ALLOWED_USER_ID"])
def test_missing_required_key_names_it(missing):
    env = {k: v for k, v in BASE.items() if k != missing}
    with pytest.raises(ConfigError, match=missing):
        load_config(env)

def test_blank_token_is_missing():
    with pytest.raises(ConfigError, match="WATCHDOG_BOT_TOKEN"):
        load_config({**BASE, "WATCHDOG_BOT_TOKEN": "  "})

@pytest.mark.parametrize("key,value", [("WATCHDOG_ALLOWED_USER_ID", "abc"),
                                       ("WATCHDOG_NIGHT_LUX_THRESHOLD", "dark")])
def test_bad_number_names_key(key, value):
    with pytest.raises(ConfigError, match=key):
        load_config({**BASE, key: value})
```

- [ ] **Step 4: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_config.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'mamaev_watchdog.config'`

- [ ] **Step 5: Implement `load_config(env: Mapping[str, str]) -> Config` in `src/mamaev_watchdog/config.py`**

Strip values. Upper-case the log level. Every `ConfigError` message names the key.

- [ ] **Step 6: Create `.gitignore` and `deploy/watchdog.env.example`**

`.gitignore`: `.venv/`, `__pycache__/`, `*.egg-info/`, `.pytest_cache/`, `.ruff_cache/`, `*.env`, `!*.env.example`. The example file lists the four keys with placeholder values and a one-line comment each (how to get the token from BotFather, how to get the user ID from `@userinfobot`).

- [ ] **Step 7: Run tests and lint**

Run: `.venv/bin/pytest -v && .venv/bin/ruff check .`
Expected: all PASS, `All checks passed!`

- [ ] **Step 8: Commit**

```bash
git add pyproject.toml .gitignore src tests deploy/watchdog.env.example
git commit -m "feat(config): scaffold package and load config from env"
```

---

### Task 2: Day/night choice, photo type and caption

**Files:**
- Create: `src/mamaev_watchdog/light.py`, `src/mamaev_watchdog/photo.py`
- Test: `tests/test_light.py`, `tests/test_photo.py`

**Interfaces:**
- Produces:
  - `class Mode(str, Enum): DAY = "day"; NIGHT = "night"` in `light.py`
  - `def choose_mode(metadata: Mapping[str, Any], lux_threshold: float) -> Mode` in `light.py`
  - `@dataclass(frozen=True) class Photo: jpeg: bytes; mode: Mode; taken_at: datetime` in `photo.py`
  - `class Camera(Protocol): def capture(self) -> Photo: ...` in `photo.py`
  - `def format_caption(photo: Photo) -> str` in `photo.py`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_light.py
def test_bright_is_day():         assert choose_mode({"Lux": 120.0}, 5.0) is Mode.DAY
def test_threshold_is_day():      assert choose_mode({"Lux": 5.0}, 5.0) is Mode.DAY
def test_dark_is_night():         assert choose_mode({"Lux": 0.4}, 5.0) is Mode.NIGHT
def test_missing_lux_is_night():  assert choose_mode({}, 5.0) is Mode.NIGHT

# tests/test_photo.py
def test_caption_day():
    p = Photo(jpeg=b"x", mode=Mode.DAY, taken_at=datetime(2026, 12, 14, 9, 5, 7))
    assert format_caption(p) == "Day photo, 14 Dec 2026 09:05:07"

def test_caption_night():
    p = Photo(jpeg=b"x", mode=Mode.NIGHT, taken_at=datetime(2026, 12, 14, 23, 0, 0))
    assert format_caption(p) == "Night photo, 14 Dec 2026 23:00:00"
```

Missing `Lux` means NIGHT, because a longer exposure is the safer failure. If Task 6 shows `Lux` is unreliable under IR, extend `choose_mode` there (spec allows exposure time, analogue gain or colour as extra signals).

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_light.py tests/test_photo.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `choose_mode`, `Photo`, `Camera`, `format_caption`**

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest -v && .venv/bin/ruff check .`
Expected: all PASS

- [ ] **Step 5: Commit**

```bash
git add src/mamaev_watchdog/light.py src/mamaev_watchdog/photo.py tests/test_light.py tests/test_photo.py
git commit -m "feat(camera): pick day or night mode and format photo caption"
```

---

### Task 3: Bot handlers and access guard

**Files:**
- Create: `src/mamaev_watchdog/bot.py`
- Test: `tests/test_bot.py`

**Interfaces:**
- Consumes: `Config` (Task 1), `Camera`, `Photo`, `format_caption` (Task 2)
- Produces:
  - `HELP_TEXT: str`, exact copy:
    `"Watchdog commands:\n/photo - take a photo now\n/help - show this list"`
  - `UNKNOWN_TEXT: str = "Unknown command.\n\n" + HELP_TEXT`
  - `CAMERA_ERROR_TEXT: str = "Camera error, see logs."`
  - `COMMANDS: list[tuple[str, str]] = [("photo", "Take a photo now"), ("help", "Show commands")]`
  - `async def guard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None` - raises `ApplicationHandlerStop` unless `update.effective_user` is the allowed user. Reads the allowed ID from `context.bot_data["allowed_user_id"]`.
  - `async def help_command(update, context) -> None` - replies `HELP_TEXT` (used for `/start` and `/help`)
  - `async def unknown(update, context) -> None` - replies `UNKNOWN_TEXT`
  - `async def photo_command(update, context) -> None` - uses `context.bot_data["camera"]: Camera` and `context.bot_data["capture_lock"]: asyncio.Lock`
  - `def build_application(config: Config, camera: Camera) -> Application`

Handler wiring in `build_application`: `TypeHandler(Update, guard)` in group `-1`. In group `0`: `CommandHandler(["start", "help"], help_command)`, `CommandHandler("photo", photo_command)`, then `MessageHandler(filters.ALL, unknown)`. `post_init` calls `bot.set_my_commands(COMMANDS)`. `bot_data` holds `allowed_user_id`, `camera`, and a new `asyncio.Lock()`.

`photo_command`: send chat action `UPLOAD_PHOTO`, then under the lock run `camera.capture` via `asyncio.to_thread`, then `reply_photo(photo=photo.jpeg, caption=format_caption(photo))`. On any exception from `capture`, log it with `logger.exception` and reply `CAMERA_ERROR_TEXT`.

- [ ] **Step 1: Write the failing tests in `tests/test_bot.py`**

Build updates with `unittest.mock.MagicMock`: `update.effective_user.id`, `update.effective_message.reply_text = AsyncMock()`, `reply_photo = AsyncMock()`, `update.effective_chat.send_action = AsyncMock()`. `context.bot_data` is a real dict. `FakeCamera` returns a fixed `Photo` and counts calls. `SlowCamera` sleeps 0.05 s in `capture` and records overlap with a counter.

```python
async def test_guard_allows_owner():                 # no exception
async def test_guard_blocks_other_user(caplog):      # raises ApplicationHandlerStop; "999" in caplog.text; no reply calls
async def test_guard_blocks_update_without_user():   # effective_user=None -> raises ApplicationHandlerStop, no AttributeError
async def test_help_replies_help_text():             # reply_text.assert_awaited_once_with(HELP_TEXT)
async def test_unknown_replies_unknown_text():       # reply_text.assert_awaited_once_with(UNKNOWN_TEXT)
async def test_photo_sends_jpeg_with_caption():      # reply_photo awaited with photo=b"jpeg", caption="Day photo, 14 Dec 2026 09:05:07"; send_action awaited with ChatAction.UPLOAD_PHOTO
async def test_photo_camera_error_replies_and_survives():
    # camera.capture raises RuntimeError("busy"): reply_text awaited with CAMERA_ERROR_TEXT,
    # reply_photo not awaited, a second call with a working camera still sends a photo
async def test_photo_requests_are_serialised():
    # asyncio.gather of two photo_command calls with SlowCamera: max_concurrent == 1, two photos sent
def test_build_application_wires_handlers():
    # build_application(Config("123:abc", 42), FakeCamera()):
    # app.bot_data["allowed_user_id"] == 42; group -1 has one TypeHandler; group 0 has 3 handlers
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_bot.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'mamaev_watchdog.bot'`

- [ ] **Step 3: Implement `bot.py` as described in Interfaces**

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest -v && .venv/bin/ruff check .`
Expected: all PASS

- [ ] **Step 5: Commit**

```bash
git add src/mamaev_watchdog/bot.py tests/test_bot.py
git commit -m "feat(bot): add photo command with owner-only access guard"
```

---

### Task 4: Pi camera and entry point

**Files:**
- Create: `src/mamaev_watchdog/camera.py`, `src/mamaev_watchdog/__main__.py`, `src/mamaev_watchdog/measure.py`
- Test: `tests/test_photo.py` (import-safety test added)

**Interfaces:**
- Consumes: `Mode`, `choose_mode` (Task 2), `Photo` (Task 2), `Config`, `load_config`, `ConfigError` (Task 1), `build_application` (Task 3)
- Produces:
  - `class PiCamera:` `__init__(self, lux_threshold: float, size: tuple[int, int] = (1296, 972), tuning_file: str = "ov5647_noir.json", day_settle_s: float = 1.0, night_max_frame_us: int = 1_000_000, night_settle_s: float = 4.0)` and `capture(self) -> Photo`
  - `def main() -> int` in `__main__.py`
  - `def measure() -> None` in `measure.py`, run as `python -m mamaev_watchdog.measure`

`PiCamera.capture` sequence, imports `picamera2` inside the method:
1. `Picamera2(tuning=Picamera2.load_tuning_file(tuning_file))`, still configuration with `main={"size": size}`, start.
2. Sleep `day_settle_s`, read `capture_metadata()`, `mode = choose_mode(metadata, lux_threshold)`.
3. If NIGHT: `set_controls({"FrameDurationLimits": (33_333, night_max_frame_us)})`, sleep `night_settle_s`.
4. `capture_image("main")`, convert to `"L"` for NIGHT or `"RGB"` for DAY, save as JPEG quality 85 into a `BytesIO`.
5. `stop()` and `close()` in a `finally`, so a failed capture releases the camera.
6. Return `Photo(jpeg=..., mode=mode, taken_at=datetime.now())`.

`main()`: `load_config(os.environ)`. On `ConfigError`, print the message to stderr and return `2`. Set up logging at `config.log_level` with format `"%(levelname)s %(name)s: %(message)s"` (journald adds timestamps). Set `httpx` logger to `WARNING`, so the bot token in request URLs is never logged. Then `build_application(config, PiCamera(config.night_lux_threshold)).run_polling(timeout=30, allowed_updates=["message"])`. Return `0`. Module ends with `raise SystemExit(main())` under `if __name__ == "__main__":`.

`measure()`: start the camera with the NoIR tuning, settle 1 second, print `Lux`, `ExposureTime`, `AnalogueGain` and `ColourGains` from metadata, and the mode `choose_mode` would pick with the configured threshold (env or default).

- [ ] **Step 1: Write the failing import-safety test**

```python
def test_camera_module_imports_without_picamera2():
    import mamaev_watchdog.camera as cam
    assert cam.PiCamera(lux_threshold=5.0)  # constructing must not touch picamera2
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/test_photo.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'mamaev_watchdog.camera'`

- [ ] **Step 3: Implement `camera.py`, `__main__.py`, `measure.py`**

- [ ] **Step 4: Run tests and lint**

Run: `.venv/bin/pytest -v && .venv/bin/ruff check .`
Expected: all PASS

- [ ] **Step 5: Check the config error path on the Mac**

Run: `env -i PATH="$PATH" .venv/bin/python -m mamaev_watchdog; echo "exit=$?"`
Expected: a line naming `WATCHDOG_BOT_TOKEN`, then `exit=2`

- [ ] **Step 6: Commit**

```bash
git add src/mamaev_watchdog/camera.py src/mamaev_watchdog/__main__.py src/mamaev_watchdog/measure.py tests/test_photo.py
git commit -m "feat(camera): capture day and night photos with picamera2"
```

---

### Task 5: Deploy to the Pi and run as a service

**Files:**
- Create: `deploy/mamaev-watchdog.service`, `scripts/deploy.sh`, `scripts/setup-pi.sh`
- Modify: `README.md`

**Interfaces:**
- Consumes: `python -m mamaev_watchdog` (Task 4), `deploy/watchdog.env.example` (Task 1)

`deploy/mamaev-watchdog.service` (user unit):
```ini
[Unit]
Description=Watchdog Telegram photo bot
After=network-online.target
Wants=network-online.target

[Service]
EnvironmentFile=%h/.config/mamaev-watchdog/watchdog.env
ExecStart=%h/mamaev-watchdog/.venv/bin/python -m mamaev_watchdog
Restart=on-failure
RestartSec=10

[Install]
WantedBy=default.target
```

`scripts/deploy.sh` (bash, `set -euo pipefail`, host from `WATCHDOG_HOST`, default `watchdog.lan`):
1. `rsync -a --delete` the repo to `~/mamaev-watchdog/`, excluding `.git/`, `.venv/`, caches, `tests/`, `docs/`, `*.env`.
2. Over SSH: create `~/mamaev-watchdog/.venv` with `--system-site-packages` if missing, then `.venv/bin/pip install --upgrade ~/mamaev-watchdog`.
3. Copy the unit to `~/.config/systemd/user/`, `systemctl --user daemon-reload`, `enable`.
4. If `~/.config/mamaev-watchdog/watchdog.env` is missing: copy the example there with mode `600`, print "Fill in ~/.config/mamaev-watchdog/watchdog.env on the Pi, then run deploy again", and exit `1` without starting.
5. Otherwise `systemctl --user restart mamaev-watchdog`, wait 3 seconds, print `systemctl --user is-active mamaev-watchdog` and the last 10 journal lines.

`scripts/setup-pi.sh` (bash, `set -euo pipefail`). One-time system setup for a fresh Pi. The owner runs it from the Mac with:
`scp scripts/setup-pi.sh watchdog.lan:/tmp/ && ssh -t watchdog.lan 'sudo bash /tmp/setup-pi.sh'`
Requirements:
- Exit with a clear message unless run as root via `sudo` (`EUID` is 0 and `SUDO_USER` is set and not `root`). The target user is `SUDO_USER`.
- **Idempotent:** a second run changes nothing and says so per step. Print one line per step: `[ok]` (already set), `[changed]`, or `[skip]` with the reason.
- Steps, in order:
  1. `apt-get update`, then `apt-get install -y --no-install-recommends python3-picamera2 python3-venv rsync`.
  2. `systemctl enable --now ssh`.
  3. Key-only SSH: **refuse** (`[skip]` with a warning, continue other steps) if the target user's `~/.ssh/authorized_keys` is missing or empty, to prevent a lockout. Otherwise write `/etc/ssh/sshd_config.d/10-key-only.conf` with exactly `PasswordAuthentication no`, `KbdInteractiveAuthentication no`, `PubkeyAuthentication yes`, `PermitRootLogin no`. Run `sshd -t` before `systemctl restart ssh`. If `sshd -t` fails, remove the file and exit `1`.
  4. `loginctl enable-linger "$SUDO_USER"`.
  5. Display rotation: append ` video=HDMI-A-1:1280x720@60,rotate=180` to the single line of `/boot/firmware/cmdline.txt` only if no `video=HDMI-A-1:` is present. Back up to `cmdline.txt.bak` first. Values come from variables at the top of the script (`DISPLAY_MODE`, `DISPLAY_ROTATE`), so another screen only needs an edit there.
  6. Console font: set `FONTFACE="TerminusBold"` and `FONTSIZE="16x32"` in `/etc/default/console-setup`.
  7. End: print `Reboot needed` if step 5 or 6 changed anything, and the camera list from `rpicam-hello --list-cameras` (`[skip]` if no camera found, with a hint to check the ribbon cable).
- No hostname, password or Wi-Fi changes. Imager sets those (README covers it).

- [ ] **Step 1: Write the unit file, `scripts/deploy.sh` and `scripts/setup-pi.sh`, then `chmod +x scripts/*.sh`**

- [ ] **Step 2: Lint the scripts**

Run: `for f in scripts/*.sh; do bash -n "$f"; done && (command -v shellcheck >/dev/null && shellcheck scripts/*.sh || true)`
Expected: no output

- [ ] **Step 3: Write `README.md`**

Goal: someone with this repo, a Mac, a blank SD card and a Pi 3 with the camera can get to a working bot by following it top to bottom. Every command is copy-pasteable. Commands that need `sudo` say so. Sections:
1. **What it does:** one paragraph, plus the hardware list (Pi 3 Model B, OV5647 NoIR camera with 2 IR LED boards, small HDMI screen, 32 GB A1/A2 SD card, 5V 2.5A power supply).
2. **Write the SD card:** Raspberry Pi Imager, device Pi 3, OS "Raspberry Pi OS Lite (64-bit)" Trixie. Customisation: hostname `watchdog`, your Pi user, Wi-Fi (2.4 GHz only) and country, locale. Services tab: SSH on, public-key only, paste `~/.ssh/watchdog_ed25519.pub`. Click **Yes** to apply the settings. Windows note: allow `rpi-imager.exe` through Controlled Folder Access. Click **Cancel** if Windows offers to format the card.
3. **SSH from the Mac:** create the key if needed (`ssh-keygen -t ed25519 -f ~/.ssh/watchdog_ed25519 -C watchdog`), the `~/.ssh/config` block for `watchdog.lan` (`User <your-pi-user>`, `IdentityFile ~/.ssh/watchdog_ed25519`, `IdentitiesOnly yes`), first boot takes 3-5 minutes, finding the Pi's IP (`arp -a`, router list), clearing an old host key (`ssh-keygen -R watchdog.lan`).
4. **Update the OS:** `sudo apt update && sudo apt full-upgrade -y && sudo reboot`.
5. **System setup:** the `setup-pi.sh` command, what each step does, and that a reboot is needed after the first run. Followed by the same steps as manual commands, for when the script can't be used.
6. **Telegram:** create the bot with BotFather (`/newbot`), get the user ID from `@userinfobot`. The token is a secret: never commit it or paste it into chats.
7. **Deploy:** `scripts/deploy.sh` (first run creates the config file), fill in `~/.config/mamaev-watchdog/watchdog.env` on the Pi with `nano`, run deploy again. Check with `/photo` from the phone.
8. **Operate:** status, logs, restart, stop (`systemctl --user ...`, `journalctl --user -u mamaev-watchdog -f`). Updating: edit code on the Mac, run `scripts/deploy.sh`.
9. **Calibrate:** stop the service, `~/mamaev-watchdog/.venv/bin/python -m mamaev_watchdog.measure` in daylight, lamp-on and dark scenes, set `WATCHDOG_NIGHT_LUX_THRESHOLD`.
10. **Development:** Mac venv, `pytest`, `ruff`, repo layout table.
11. **Troubleshooting:** "Connection refused" on SSH (settings not applied, rewrite card), "Permission denied (publickey)" (wrong key, check `~/.ssh/config`), screen upside down or tiny text (rerun `setup-pi.sh`, edit its display variables), camera not found (ribbon cable, `rpicam-hello --list-cameras`), "Camera error" in Telegram (camera busy, check logs), bot silent (wrong token or user ID, check logs), pink day photos (normal for NoIR), black night photos (IR LEDs not lit).

- [ ] **Step 4: Ask the owner to run the setup script on the current Pi**

The current Pi already has key-only SSH, display rotation and the font, so this also tests idempotency.
The owner runs the `scp ... && ssh -t ... sudo bash /tmp/setup-pi.sh` command, then runs it a second time. Expected: the first run shows `[changed]` only for packages and linger, and `[ok]` for SSH, display and font. The second run shows no `[changed]` lines.
Verify: `ssh watchdog.lan 'python3 -c "import picamera2; print(\"ok\")"; loginctl show-user "$USER" -p Linger; grep -c "video=HDMI-A-1:" /boot/firmware/cmdline.txt'`
Expected: `ok`, `Linger=yes`, `1`
The owner also creates the bot in BotFather and gets their user ID.

- [ ] **Step 5: First deploy creates the config file**

Run: `scripts/deploy.sh`
Expected: message to fill in the env file, exit `1`. The owner fills in the token and user ID on the Pi (secrets are never pasted into this session).

- [ ] **Step 6: Second deploy starts the service**

Run: `scripts/deploy.sh`
Expected: `active` and journal lines with no errors.

- [ ] **Step 7: End-to-end check with the owner**

The owner sends `/photo`, `/help` and `hello` from their phone. Expected: a photo with a caption, the help text, and the unknown-command text. Then the owner runs `sudo reboot` on the Pi. Expected: about 1 minute later, `/photo` works again with nobody logged in.

- [ ] **Step 8: Commit**

```bash
git add deploy/mamaev-watchdog.service scripts/deploy.sh scripts/setup-pi.sh README.md
git commit -m "feat(deploy): add pi setup, deploy script and user service"
```

---

### Task 6: Calibrate on the Pi (open checks from the spec)

**Files:**
- Modify: `src/mamaev_watchdog/config.py` (default threshold), `deploy/watchdog.env.example`, `README.md`, and `src/mamaev_watchdog/light.py` + `tests/test_light.py` only if `Lux` proves unreliable
- Modify: `docs/design/specs/2026-12-14-telegram-photo-bot-design.md` (record results under Open checks)

This task needs the owner to switch the room lights. Stop the service first so the camera is free: `ssh watchdog.lan systemctl --user stop mamaev-watchdog`.

- [ ] **Step 1: Measure three scenes**

Run on each: `ssh watchdog.lan '~/mamaev-watchdog/.venv/bin/python -m mamaev_watchdog.measure'`
Scenes: daylight, room lamp on at night, lights off in darkness. Record `Lux`, `ExposureTime`, `AnalogueGain` for each.

- [ ] **Step 2: Check the IR LEDs**

In the dark scene, the owner looks at the LEDs (a faint red glow shows they're on) and a `/photo` result shows the room. If the photo is black, **stop and ask the owner** (GPIO control is out of scope).

- [ ] **Step 3: Pick the threshold or extend `choose_mode`**

If `Lux` separates the dark scene from the two lit scenes, set the default threshold halfway between them on a log scale. If not, add a test to `tests/test_light.py` that pins the measured dark scene metadata to NIGHT and the lit scenes to DAY, then extend `choose_mode` with the signal that separates them.

- [ ] **Step 4: Check timing**

Restart the service, send `/photo` in day and dark scenes, time from send to photo arriving. Expected: about 5 seconds by day, about 10 seconds at night. If night is well over 10 seconds, lower `night_settle_s` first, then `night_max_frame_us`. Never keep the camera on without the owner's agreement.

- [ ] **Step 5: Run tests, deploy, record results, commit**

Run: `.venv/bin/pytest -v && .venv/bin/ruff check . && scripts/deploy.sh`
Expected: all PASS, service `active`.

```bash
git add -A src tests deploy README.md docs/design/specs
git commit -m "fix(camera): calibrate night threshold from room measurements"
```
