# Open source: a generic, configurable watchdog

Status: approved, 2026-12-16.

## Intent

The watchdog was built for one Pi: a Raspberry Pi 3 at `watchdog.lan`, an OV5647 NoIR camera with IR LEDs, and a 1280x720 HDMI screen turned upside down. The owner wants to open-source it, so anyone can clone the repo and run their own watchdog on their own Pi, with a different hostname, a different camera, a different screen or no screen at all.

Success: someone with a Pi, a camera and a Telegram account follows the README, answers a few setup questions on their computer, and gets a working watchdog, without editing code or scripts. The owner's own Pi keeps working exactly as now, with every setup answer left at its default.

## Goals

- Every value tied to the owner's Pi or computer is a setting with the current value as its default.
- One interactive setup script on the user's computer asks for the Pi address, the screen and the camera, remembers the answers, and drives the Pi side over SSH.
- The screen is optional. Without one, there's no console auto-login, no display settings and no eyes.
- A camera setup tool on the Pi picks a tuning file for the attached camera and measures light levels to suggest the night threshold and the eyes' light levels.
- An MIT licence, and a README written for a new user.
- A public repo with a fresh history and no secrets or private details.

## Non-goals

- Renaming anything. `mamaev_watchdog`, `mamaev-watchdog`, `mamaev-eyes` and the folder names stay: the owner is the author.
- Native Windows setup. The scripts are bash; on Windows, WSL works. The README says so.
- Promising support for every Pi model or camera. The README lists the tested reference build and says other models should work through the camera tool.
- Other chat platforms than Telegram, multiple owners, or a web UI.

## Anti-goals

- The owner's Pi changing behaviour, settings or files when setup runs with the defaults.
- A setup that edits the Pi without saying what it changed (`[ok]` / `[changed]` / `[skip]` stays).
- The bot token ever being printed, logged, stored on the user's computer or committed.
- New scheduled writes to the SD card.

## Constraints

- AGENTS.md rules stay: owner-only private chat, no SD card writes on a schedule, the token never logged, `picamera2` never imported at module level, the eyes never block the bot, test-first.
- `scripts/setup-pi.sh` keeps running on the Pi under `sudo`, idempotent. It must still work on its own (with its defaults) for anyone who runs it by hand.
- `scripts/deploy.sh` keeps working with no setup file (defaults: `watchdog.lan`, screen on) and keeps the `WATCHDOG_HOST` override.

## Approaches

Where the setup questions are asked:

- **A. One setup script on the user's computer (chosen by the owner).** `scripts/setup.sh` asks everything, saves the answers in a git-ignored local file, runs the Pi part over SSH and lets `deploy.sh` read the same file. One place for all answers; the host is asked once.
- **B. Questions on the Pi.** `setup-pi.sh` would ask about the screen on the Pi, and `deploy.sh` would ask for the host or take `WATCHDOG_HOST`. Simpler, but the answers live in two places and the host is repeated.

Repo:

- **A. A new public repo with one fresh commit (chosen by the owner).** No private details in old commits (a LAN IP address, an employer org name in an old AGENTS.md line), no work-in-progress history. The current repo stays private as an archive.
- **B. Make the current repo public.** Keeps the history, but also those details.

Licence: **MIT (chosen by the owner).** GPL-3.0 (copyleft) and Apache-2.0 (patent clause) were considered. python-telegram-bot is LGPL-3.0 and picamera2 is BSD-2-Clause; both are fine to use from MIT code.

## Design

### 1. Local setup file

- `watchdog.local.env` in the repo root, `KEY=value` lines, git-ignored (add `*.local.env` to `.gitignore`). `deploy.sh` already never copies `*.env` files.
- Keys: `WATCHDOG_HOST` (default `watchdog.lan`), `WATCHDOG_SCREEN` (`yes`/`no`, default `yes`), `WATCHDOG_DISPLAY_CONNECTOR` (`HDMI-A-1`), `WATCHDOG_DISPLAY_MODE` (`1280x720@60`), `WATCHDOG_DISPLAY_ROTATE` (`180`), `WATCHDOG_CONSOLE_FONTFACE` (`TerminusBold`), `WATCHDOG_CONSOLE_FONTSIZE` (`16x32`).
- It holds no secrets. The bot token and user ID never go in it.
- A committed `watchdog.local.env.example` documents the keys.

### 2. `scripts/setup.sh` (new, runs on the user's computer)

Flow, each question showing its default in brackets (the saved answer if the file exists, otherwise the owner's current value):

1. `Pi address [watchdog.lan]:` then checks `ssh -o BatchMode=yes <host> true` and, on failure, prints the README's SSH key steps and stops.
2. `Is there a screen on the Pi? [Y/n]:` If yes: connector, resolution and refresh (`1280x720@60`), rotation (`0`, `90`, `180`, `270`), console font face and size (the Terminus sizes the Pi console offers). It then checks the eyes fit: columns = width / font width and rows = height / font height (swapped for 90 and 270) must be at least 77 x 17 (`BLOCK_WIDTH` x `BLOCK_HEIGHT` in `eyes/render.py`). If not, it warns and suggests a smaller font, and asks again.
3. Saves the answers to `watchdog.local.env` and prints them.
4. Copies `setup-pi.sh` to the Pi and runs it with `ssh -t <host> 'sudo SCREEN=... DISPLAY_CONNECTOR=... ... bash ~/setup-pi.sh'`, so the user types the `sudo` password once. (Copy it to the home folder, not `/tmp`, matching the socket rule; remove it after.)
5. Runs `scripts/deploy.sh`.
6. If the Pi's settings file has no bot token or user ID yet (deploy reports this), asks for the user ID and the token with hidden input (`read -s`) and writes them into `~/.config/mamaev-watchdog/watchdog.env` on the Pi through SSH stdin, never on the command line or on disk on the computer, then runs deploy again. (Owner decision, 2026-12-16: setup asks for both.) Deploy exits 3 on a first install (it created the settings file), so setup asks without checking; on any other non-zero exit setup stops. After a good deploy it checks with `credentials --check` and asks only if something is missing.
7. `Set up the camera now? [Y/n]:` runs the camera tool on the Pi with `ssh -t`. The default is yes when setup just saved the token and user ID, and no on a re-run, because the tool stops the bot.
8. Prints what to do next: send `/status` in Telegram.

Running it again is safe: saved answers are the defaults, and the Pi side is idempotent.

### 3. `scripts/setup-pi.sh` (changed)

- Display values come from environment variables (`DISPLAY_CONNECTOR`, `DISPLAY_MODE`, `DISPLAY_ROTATE`, `CONSOLE_FONTFACE`, `CONSOLE_FONTSIZE`), defaulting to today's values, and `SCREEN` (`yes` default).
- `SCREEN=no`: skip the display mode, rotation and console font steps; turn console auto-login off if it's on (`raspi-config nonint do_boot_behaviour B1`), report `[changed]`, and ask for a reboot. Display settings left from an earlier run (the `video=` entry and the console font) stay and are reported as `[skip]`: harmless without a screen (builder's call). `SCREEN=yes` keeps today's steps.
- The usage comment stops naming `watchdog.lan` as the only host.

### 4. `scripts/deploy.sh` (changed)

- Reads `watchdog.local.env` if present (simple `KEY=value` parsing, not `source`, so the file can't run code). `WATCHDOG_HOST` from the environment still wins.
- `WATCHDOG_SCREEN=no`: removes the eyes block from `~/.profile` (the marker-based removal it already does, without appending) and stops any running eyes. `yes`: today's behaviour.
- Exit codes: 0 deployed, 3 first install (the settings file was just created and the bot isn't started), anything else a failure. A failed copy or a failed step on the Pi exits 1, so 3 always means a first install. Run on its own it tells you to fill in the file and deploy again; setup sets `WATCHDOG_FROM_SETUP=1`, and then it says setup asks for the token and user ID next.

### 5. Camera settings and the camera tool

- New setting `WATCHDOG_CAMERA_TUNING`, default `ov5647_noir.json`, read by `config.py` and passed to `CameraManager` and its one-shot `PiCamera` (today `PiCamera` is built with the default tuning file and `__main__.py` passes only the threshold). `measure.py` uses it too. Listed in `deploy/watchdog.env.example` and the README.
- New setting `WATCHDOG_NIGHT_LONG_EXPOSURE` (`yes`/`no`, default `no`), passed to `PiCamera(night_long_exposure=...)`, for cameras without IR lights whose night photos come out black.
- New module `src/mamaev_watchdog/camera_setup.py`, run on the Pi as `~/mamaev-watchdog/.venv/bin/python -m mamaev_watchdog.camera_setup` (no sudo):
  1. Stops the bot service (only one program can use the camera) and starts it again at the end, also on errors or Ctrl-C.
  2. Detects the camera model with `Picamera2.global_camera_info()`. No camera: says so, points to the README, exits.
  3. Lists the tuning files libcamera has for that sensor and suggests one: `<model>_noir.json` if the user says it's a NoIR camera (no IR filter) and the file exists, otherwise `<model>.json`. For an OV5647 the suggestion stays `ov5647_noir.json`. The user can type another name: it must pass the same file-name rule as `config.py` (ending in `.json`) or the tool asks again; a valid name not in the list is kept with a note, for custom tuning files.
  4. Asks whether there are IR lights. No: suggests `WATCHDOG_NIGHT_LONG_EXPOSURE=yes`.
  5. Measures light: "Make it as dark as it gets at night, then press Enter", then "Now as bright as it gets", reading `Lux` from the camera metadata with the chosen tuning file. Suggests the night threshold as the geometric mean of the two readings (the owner's 60 and 251 lux give about 120, today's default) and the eyes' dark and bright light levels from the same readings, chosen so the owner's readings reproduce today's defaults (100 and 300) within rounding.
  6. Shows each setting as old -> new and writes the accepted ones with `settings_file.update_value`, one line each. Numbers compare as numbers (`120.0` equals `120`), and an unset key whose default equals the suggestion isn't a change, so a file already at the suggested values is left untouched.
- The suggestion logic (tuning file choice, threshold and eyes levels from two readings) lives in pure functions with unit tests; only the thin interactive shell touches the camera.

### 6. Licence and package metadata

- `LICENSE`: MIT, with a `Copyright (c) 2026` line for the author credit (the author's name).
- `pyproject.toml`: `license = "MIT"`, `authors` with the author's name and email, and a project URL for `https://github.com/kirillmamaev/watchdog`.
- README: a short licence and author section at the end.

### 7. README

Rewritten for a new user, keeping it complete enough to rebuild a Pi from a blank SD card:

- What it is, the reference build it was tested on (Pi 3, OV5647 NoIR camera with IR LEDs, 1280x720 HDMI screen) and what else should work.
- Quick start: Imager settings, the SSH key (including a passphrase with `UseKeychain yes` / `AddKeysToAgent yes` on macOS, and adding a key to a Pi that's already set up), creating the Telegram bot, then `scripts/setup.sh`.
- Every place that shows `watchdog.lan` says it's the default and how to change it (`WATCHDOG_HOST` in `watchdog.local.env`).
- Screen and no-screen setups, the eyes fit check, and the camera tool.
- The owner's measured values stay as worked examples, labelled as such.
- The owner's real LAN IP address, used as an example today, becomes `192.168.1.50`, in the README and in `scripts/deploy.sh`'s comment.

### 8. AGENTS.md

- Remove the line naming the owner's employer GitHub org, and other personal-setup assumptions.
- Names rule: no personal names in code, tests, docs or commit messages, except the author credit in `LICENSE`, `pyproject.toml` and the README's licence section.
- The Pi section: reach it with `ssh <WATCHDOG_HOST>` from `watchdog.local.env` (default `watchdog.lan`); deploy reads the same file.
- Add: every hardware or machine-specific value is a setting with a default and is asked by `scripts/setup.sh` or the camera tool, never hard-coded.
- Add: the repo is public, so never commit secrets, real IP addresses, `*.local.env` or settings files; check `git diff --cached` before committing.
- Landing work: unchanged for the owner's own work (branch, squash to `main`, push); contributions from others come as pull requests, which the owner reviews.

### 9. Continuous integration

A minimal GitHub Actions workflow (`.github/workflows/test.yml`) runs `pytest -q`, `ruff check .` and `ruff format --check .` on pushes and pull requests, on Python 3.11 and 3.13, with numpy and Pillow from pip (no picamera2: the tests use fakes). No CONTRIBUTING or SECURITY files for now. (Design call: outside pull requests need tests run without the owner doing it by hand.)

### 10. Publishing

1. Finish and merge all of the above on the current private repo, tests and lint green, and deploy to the owner's Pi to confirm nothing changed.
2. Secrets and privacy check of the final tree, file by file: no token-like strings (`\d{8,10}:[A-Za-z0-9_-]{30,}`), private keys, real user IDs, real IP or MAC addresses, emails other than the author's, employer names, `*.env` files other than the examples, or `.superpowers/` scratch files. Also run the same patterns over the new repo's single commit before pushing.
3. The owner renames the current GitHub repo (for example to `watchdog-private`) and creates an empty public `watchdog` repo. Agents can't change GitHub repo settings here.
4. Create the public history: an orphan branch with the final tree as one commit (`feat: initial public release`). Push it to the new repo over SSH.
5. Local remotes: the old repo becomes `private`, the new one `origin`.

## Owner decisions

- 2026-12-16: setup asks for the bot token and user ID.
- 2026-12-16: the design docs and plans under `docs/design/` go into the public repo, with the local temp path in `plans/2026-12-14-eyes-ui.md` replaced by "a throwaway prototype".
- 2026-12-16: AGENTS.md gets a "Privacy and secrets" section: never commit secrets or personal data; the author credit is the only named exception.
- 2026-12-16: design approved.

## Left to the builder

- Exact prompt wording, input validation and how the scripts parse `yes`/`no`.
- The exact formula for the eyes' light levels, within the constraint above.
- How the camera tool finds libcamera's tuning folder (it differs between Pi models) and how it lists files.
- Splitting the work into tasks and commits.
