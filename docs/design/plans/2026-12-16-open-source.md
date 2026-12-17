# Open Source Release Implementation Plan

**Goal:** Make every Pi- and computer-specific value configurable through one setup script and a camera tool, add the MIT licence and generic docs, then publish a clean public repo.

**Architecture:** Bot settings that describe hardware (`WATCHDOG_CAMERA_TUNING`, `WATCHDOG_NIGHT_LONG_EXPOSURE`) join `config.py` and the Pi's `watchdog.env`. Setup answers about how to reach and set up the Pi live in a git-ignored `watchdog.local.env` on the user's computer, read by `scripts/setup.sh` and `scripts/deploy.sh` through one small shared bash library. Two small Python entry points run on the Pi: `camera_setup` (interactive camera tuning and light measurement) and `credentials` (writes the token and user ID from stdin).

**Tech Stack:** Python 3.11+ (pytest, ruff), bash (must run on macOS bash 3.2 and Pi OS bash 5), picamera2 on the Pi, GitHub Actions.

**Spec:** `docs/design/specs/2026-12-16-open-source-design.md`

## Global Constraints

- AGENTS.md applies in full, especially "Privacy and secrets": no secrets, real IDs, real IP or MAC addresses, local computer paths, employer names or details of who lives where in code, tests, docs, plans or commit messages. The only named person is the author credit (the author's name, email and GitHub handle), in `LICENSE`, `pyproject.toml` and the README licence section, and nowhere else.
- Example addresses: `watchdog.lan` (the default) and `192.168.1.50`.
- Names stay: `mamaev_watchdog`, `mamaev-watchdog`, `mamaev-eyes`, `~/.config/mamaev-watchdog/`.
- Defaults are today's values: host `watchdog.lan`, screen `yes`, connector `HDMI-A-1`, mode `1280x720@60`, rotation `180`, font `TerminusBold` `16x32`, tuning `ov5647_noir.json`, long exposure `no`, night threshold `120`, eyes light levels `100` and `300`. Setup with all defaults must change nothing on the owner's Pi.
- The bot token is never printed, logged, put in a command line (`argv`), written on the user's computer or committed. Prompts use hidden input.
- Bash scripts must work on macOS bash 3.2: no associative arrays, no `${var,,}`, no `mapfile`. Never `source` the local settings file: parse `KEY=value` lines.
- `setup-pi.sh` stays idempotent with `[ok]` / `[changed]` / `[skip]`, and runs on its own with its defaults. `deploy.sh` works with no local file and keeps the `WATCHDOG_HOST` override.
- No new scheduled SD card writes. `picamera2` never imported at module level.
- Australian English, straight quotes, hyphens. Conventional Commits, lowercase, no signatures. Tests and lint: `.venv/bin/pytest -q`, `.venv/bin/ruff check . && .venv/bin/ruff format --check .`.

## Review Focus

1. Re-running `setup.sh` on an already set-up Pi with every default accepted: every `setup-pi.sh` step reports `[ok]`, the settings file keeps its token, and the camera tool writes nothing unless the user accepts a change. (Task 2 tests that `camera_setup` writes nothing when every prompt is declined; Task 6 has the owner's manual run.)
2. A local settings file with spaces, quotes, CRLF line endings, comments or `$(...)` in a value: values are read literally and nothing runs. (Task 4 test `test_read_local_env_never_runs_code`.)
3. The token typed into setup containing shell characters (`$`, quotes, spaces) or being blank: it arrives byte for byte, or setup asks again; it never appears in output. (Task 3 tests.)
4. The camera tool interrupted with Ctrl-C or failing to open the camera: the bot service is started again. (Task 2 test `test_service_restarted_after_interrupt`.)
5. Rotation `90` or `270` with a screen just big enough one way: the fit check swaps columns and rows. (Task 4 test `test_eyes_fit_swaps_for_portrait`.)

---

### Task 1: Camera settings

**Files:**
- Modify: `src/mamaev_watchdog/config.py`, `src/mamaev_watchdog/camera.py`, `src/mamaev_watchdog/__main__.py`, `src/mamaev_watchdog/measure.py`, `deploy/watchdog.env.example`, `README.md` (settings table)
- Test: `tests/test_config.py`, `tests/test_camera.py`, `tests/test_main.py`

**Interfaces:**
- Produces: `Config.camera_tuning: str = DEFAULT_CAMERA_TUNING` (`"ov5647_noir.json"`), `Config.night_long_exposure: bool = False`; `config.parse_yes_no(key: str, raw: str, default: bool) -> bool` (accepts `yes/no/true/false/1/0/on/off`, case-insensitive, blank means default, else `ConfigError` naming the key); `CameraManager(lux_threshold, one_shot=None, tuning_file=DEFAULT_CAMERA_TUNING, night_long_exposure=False, ...)` passes both to the default `PiCamera`.

- [ ] **Step 1: Write the failing tests**

```python
def test_camera_tuning_defaults_to_ov5647_noir():
    assert load_config(BASE).camera_tuning == "ov5647_noir.json"

def test_camera_tuning_is_read():
    assert load_config({**BASE, "WATCHDOG_CAMERA_TUNING": "imx708.json"}).camera_tuning == "imx708.json"

@pytest.mark.parametrize("bad", ["imx708", "../x.json", "a b.json"])
def test_camera_tuning_must_be_a_json_file_name(bad):
    with pytest.raises(ConfigError, match="WATCHDOG_CAMERA_TUNING"):
        load_config({**BASE, "WATCHDOG_CAMERA_TUNING": bad})

@pytest.mark.parametrize("raw,expected", [("", False), ("yes", True), ("NO", False), ("1", True), ("off", False)])
def test_night_long_exposure(raw, expected):
    assert load_config({**BASE, "WATCHDOG_NIGHT_LONG_EXPOSURE": raw}).night_long_exposure is expected

def test_night_long_exposure_rejects_other_words():
    with pytest.raises(ConfigError, match="WATCHDOG_NIGHT_LONG_EXPOSURE"):
        load_config({**BASE, "WATCHDOG_NIGHT_LONG_EXPOSURE": "maybe"})

def test_camera_manager_passes_tuning_and_exposure_to_its_one_shot_camera():  # tests/test_camera.py
    m = CameraManager(120, tuning_file="imx708.json", night_long_exposure=True)
    assert (m.tuning_file, m.one_shot.tuning_file, m.one_shot.night_long_exposure) == ("imx708.json", "imx708.json", True)

def test_main_passes_camera_settings(run_main):  # tests/test_main.py: CameraManager built with config.camera_tuning and config.night_long_exposure
```

Use the existing `BASE` env dict in `tests/test_config.py` (or add one with a placeholder token `123456789:replace-me` and user ID `123456789`), and the existing `run_main` fixture.

- [ ] **Step 2: Run them**

Run: `.venv/bin/pytest tests/test_config.py tests/test_camera.py tests/test_main.py -q`
Expected: the new tests fail (no attribute `camera_tuning`, unexpected keyword `night_long_exposure`).

- [ ] **Step 3: Implement**
  - Tuning name rule: matches `^[A-Za-z0-9_.-]+\.json$` and contains no `..`.
  - `__main__.py`: `CameraManager(config.night_lux_threshold, tuning_file=config.camera_tuning, night_long_exposure=config.night_long_exposure)`.
  - `measure.py`: take the tuning file from `read_value(settings_path(), "WATCHDOG_CAMERA_TUNING")` or the default; also read the threshold from the settings file, not only the environment (it's run by hand, without the service's environment).
  - `deploy/watchdog.env.example` and the README settings table: both settings with a one-line explanation each.

- [ ] **Step 4: Run all tests and lint.** Expected: all pass, ruff clean.

- [ ] **Step 5: Commit** `feat(camera): make the tuning file and night long exposure settings`

### Task 2: Camera setup tool

**Files:**
- Create: `src/mamaev_watchdog/camera_setup.py`
- Test: `tests/test_camera_setup.py`

**Interfaces:**
- Consumes: `DEFAULT_CAMERA_TUNING` (Task 1), `settings_file.read_value`, `settings_file.update_value`, `settings_path()`.
- Produces: `python -m mamaev_watchdog.camera_setup` and these pure functions:
  - `suggest_tuning(model: str, noir: bool, available: list[str]) -> str`
  - `suggest_light(dark_lux: float, bright_lux: float) -> LightSuggestion | None` with `LightSuggestion(night_threshold: int, eyes_dark: int, eyes_bright: int)`
  - `run(ask: Callable[[str], str], camera: CameraProbe, service: ServiceControl, path: Path) -> int` (the interactive flow, everything injected). `CameraProbe` has `model() -> str | None`, `tuning_files() -> list[str]`, `lux(tuning_file: str) -> float`. `ServiceControl` has `stop() -> None`, `start() -> None`.

Light rule (pins today's defaults from the owner's measurements, 60 and 251 lux): `None` if `bright_lux < dark_lux * 1.5` (too close to tell apart). Otherwise round each to the nearest 10, with a minimum of 10: threshold = `sqrt(max(dark, 1) * bright)`, eyes dark = `dark * 1.6`, eyes bright = `bright * 1.2`; then if eyes dark >= eyes bright, set eyes bright to eyes dark + 10.

Tuning rule: if `noir` and `f"{model}_noir.json"` is available, that; else `f"{model}.json"` if available; else `DEFAULT_CAMERA_TUNING`.

- [ ] **Step 1: Write the failing tests**

```python
def test_owner_measurements_give_todays_defaults():
    assert suggest_light(60, 251) == LightSuggestion(120, 100, 300)

def test_readings_too_close_give_no_suggestion():
    assert suggest_light(100, 140) is None

def test_dark_zero_still_suggests():
    s = suggest_light(0, 200)
    assert s.night_threshold >= 10 and s.eyes_dark == 10 and s.eyes_bright == 240

@pytest.mark.parametrize("model,noir,files,expected", [
    ("ov5647", True, ["ov5647.json", "ov5647_noir.json"], "ov5647_noir.json"),
    ("imx708", False, ["imx708.json", "imx708_noir.json"], "imx708.json"),
    ("imx708", True, ["imx708.json"], "imx708.json"),
    ("unknown", False, [], "ov5647_noir.json"),
])
def test_suggest_tuning(model, noir, files, expected):
    assert suggest_tuning(model, noir, files) == expected

def test_accepting_everything_writes_the_suggestions(tmp_path): ...
    # answers: "" (tuning default), "y" (NoIR), "y" (IR lights), Enter, Enter (dark 60, bright 251), "y" (save)
    # settings file then has WATCHDOG_CAMERA_TUNING=ov5647_noir.json, WATCHDOG_NIGHT_LUX_THRESHOLD=120,
    # WATCHDOG_EYES_PUPIL_DARK_LUX=100, WATCHDOG_EYES_PUPIL_BRIGHT_LUX=300, and other lines unchanged

def test_declining_writes_nothing(tmp_path): ...   # final "n": file bytes unchanged

def test_no_ir_lights_suggests_long_exposure(tmp_path): ...   # WATCHDOG_NIGHT_LONG_EXPOSURE=yes written

def test_no_camera_exits_1_and_restarts_service(tmp_path): ...   # model() None: return 1, service.start called

def test_service_restarted_after_interrupt(tmp_path): ...   # ask raises KeyboardInterrupt mid-flow: start called, file unchanged

def test_never_prints_the_token(tmp_path, capsys): ...   # settings file has a token; it appears nowhere in output
```

- [ ] **Step 2: Run them.** Expected: fail with `ModuleNotFoundError`.

- [ ] **Step 3: Implement**
  - The interactive `run` shows each change as `KEY: old -> new` and asks once to save; writes with `update_value`, one key at a time.
  - `main()` builds the real probe and service: `Picamera2.global_camera_info()` for the model (imported inside the method), tuning files globbed from `/usr/share/libcamera/ipa/rpi/vc4` and `/usr/share/libcamera/ipa/rpi/pisp`, lux from one capture's metadata with the chosen tuning file (as `measure.py` does), and `systemctl --user stop/start mamaev-watchdog`.
  - Exit codes: 0 done (saved or declined), 1 no camera or camera error.

- [ ] **Step 4: Run all tests and lint.** Expected: all pass.

- [ ] **Step 5: Commit** `feat(camera): add a camera setup tool that picks the tuning file and light levels`

### Task 3: Credentials writer

**Files:**
- Create: `src/mamaev_watchdog/credentials.py`
- Test: `tests/test_credentials.py`

**Interfaces:**
- Produces: `python -m mamaev_watchdog.credentials --check` (exit 0 if the settings file has a real token and a positive user ID, else 1; prints nothing about the values) and `python -m mamaev_watchdog.credentials` (reads two lines from stdin, user ID then token; validates; writes both with `update_value`; prints `Saved the bot token and user ID.` or an error naming what's wrong, never the values; exit 0 or 2). Pure helper `credentials_set(path: Path) -> bool`.

Validation: user ID a positive integer; token matches `^[0-9]{5,}:[A-Za-z0-9_-]{20,}$` and doesn't contain `TOKEN_PLACEHOLDER`.

- [ ] **Step 1: Write the failing tests**

```python
def test_check_fails_on_the_example_file(tmp_path): ...   # copy of deploy/watchdog.env.example: credentials_set False
def test_writes_token_and_id_and_keeps_other_lines(tmp_path): ...
def test_rejects_a_bad_token_without_echoing_it(tmp_path, capsys): ...   # "12345:short": exit 2, value not in output, file unchanged
def test_rejects_a_non_numeric_user_id(tmp_path, capsys): ...
def test_file_stays_private(tmp_path): ...   # mode 0o600 after writing
```

Tests use made-up tokens of the right shape, such as `123456789:` followed by 35 `A` characters. Never a real one.

- [ ] **Step 2: Run them.** Expected: fail with `ModuleNotFoundError`.
- [ ] **Step 3: Implement.** Take the settings path from `settings_path()`, overridable by a `--path` argument for tests.
- [ ] **Step 4: Run all tests and lint.** Expected: all pass.
- [ ] **Step 5: Commit** `feat: add a credentials writer that reads the token from stdin`

### Task 4: Shared script library and local settings file

**Files:**
- Create: `scripts/lib/common.sh`, `watchdog.local.env.example`
- Modify: `.gitignore` (add `*.local.env`; `!*.env.example` already covers the example)
- Test: `tests/test_scripts.py` (pytest runs `bash -c 'source scripts/lib/common.sh; ...'` with `subprocess`)

**Interfaces:**
- Produces bash functions:
  - `read_local_env FILE` prints nothing. It sets shell variables only for the keys `WATCHDOG_HOST WATCHDOG_SCREEN WATCHDOG_DISPLAY_CONNECTOR WATCHDOG_DISPLAY_MODE WATCHDOG_DISPLAY_ROTATE WATCHDOG_CONSOLE_FONTFACE WATCHDOG_CONSOLE_FONTSIZE`, and only when the variable isn't already set in the environment (so `WATCHDOG_HOST=... scripts/deploy.sh` still wins). Strips CR, surrounding quotes and whitespace; ignores comments and unknown keys; never evaluates a value.
  - `apply_local_defaults` sets every key above that's still empty to its Global Constraints default.
  - `eyes_fit MODE ROTATE FONTSIZE` exits 0 if the eyes fit (at least 77 columns and 17 rows), else 1, printing `COLSxROWS` on stdout either way. MODE is `WIDTHxHEIGHT@HZ` (the `@HZ` is optional), FONTSIZE is `WxH`, and rotation 90 or 270 swaps width and height.
  - `write_local_env FILE` writes the seven keys in a fixed order with a header comment.

- [ ] **Step 1: Write the failing tests**

```python
def test_read_local_env_never_runs_code(tmp_path): ...   # value "$(touch PWNED)" read literally; no PWNED file
def test_read_local_env_handles_quotes_crlf_and_comments(tmp_path): ...
def test_environment_wins_over_the_file(tmp_path): ...
def test_defaults_fill_missing_keys(tmp_path): ...   # no file: WATCHDOG_HOST=watchdog.lan, WATCHDOG_SCREEN=yes, ...
def test_eyes_fit_owner_screen(): ...   # 1280x720@60 180 16x32 -> exit 0, prints 80x22
def test_eyes_fit_too_small(): ...   # 640x480 0 16x32 -> exit 1, prints 40x15
def test_eyes_fit_swaps_for_portrait(): ...   # 720x1280 90 8x16 -> 160x45 fits; 1280x720 90 16x32 -> 45x40 doesn't
def test_write_then_read_round_trips(tmp_path): ...
def test_example_file_matches_the_defaults(): ...   # watchdog.local.env.example has every key with its default
```

- [ ] **Step 2: Run them.** Expected: fail (no such file).
- [ ] **Step 3: Implement** with bash 3.2-compatible code (`while IFS= read -r line`, `case`, `${line%%=*}`).
- [ ] **Step 4: Run all tests and lint.** Expected: all pass. Also `bash -n scripts/lib/common.sh`.
- [ ] **Step 5: Commit** `feat(scripts): add a shared library for the local setup file and the eyes fit check`

### Task 5: setup-pi.sh and deploy.sh take the answers

**Files:**
- Modify: `scripts/setup-pi.sh`, `scripts/deploy.sh`
- Test: `tests/test_scripts.py` (static checks only; the scripts need a Pi)

**Interfaces:**
- Consumes: `read_local_env`, `apply_local_defaults` (Task 4).
- Produces: `setup-pi.sh` reads `SCREEN`, `DISPLAY_CONNECTOR`, `DISPLAY_MODE`, `DISPLAY_ROTATE`, `CONSOLE_FONTFACE`, `CONSOLE_FONTSIZE` from its environment, defaulting to today's values. `deploy.sh` reads the local file (repo root `watchdog.local.env`) through the library.

- [ ] **Step 1: Write the failing static tests**

```python
def test_setup_pi_defaults_match_todays_values(): ...   # each `${VAR:-default}` default equals the Global Constraints value
def test_scripts_parse(): ...   # bash -n on setup-pi.sh, deploy.sh, setup.sh (when present), lib/common.sh
def test_deploy_never_copies_local_env(): ...   # rsync excludes cover watchdog.local.env ('*.env')
```

- [ ] **Step 2: Run them.** Expected: the defaults test fails (today the values are hard-coded).
- [ ] **Step 3: Implement**
  - `setup-pi.sh`: `SCREEN=no` skips the display mode/rotation and font steps with `[skip] no screen`. If auto-login is on, it turns it off with `raspi-config nonint do_boot_behaviour B1`, removes nothing else, prints `[changed]` and sets `REBOOT_NEEDED=1`. `SCREEN=yes` keeps today's steps. The usage comment shows `<host>` (default `watchdog.lan`) and copies the script to `~/setup-pi.sh`, not `/tmp`.
  - `deploy.sh`: source `lib/common.sh`, `read_local_env`, `apply_local_defaults`, and use `WATCHDOG_HOST`. Pass `WATCHDOG_SCREEN` into the remote heredoc. With `no`, it removes the eyes block from `~/.profile` (the existing `awk`, without appending), stops running eyes and prints `Eyes: off (no screen)`. With `yes`, it behaves as today. The example IP in the usage comment becomes `192.168.1.50`.
- [ ] **Step 4: Run all tests and lint.** Expected: all pass.
- [ ] **Step 5: Commit** `feat(scripts): let setup-pi and deploy take the screen and host answers`

### Task 6: scripts/setup.sh

**Files:**
- Create: `scripts/setup.sh`
- Test: `tests/test_scripts.py` (prompt defaults with a fake `ssh` on `PATH`)

**Interfaces:**
- Consumes: Task 4's library, Task 5's scripts, Task 3's `credentials` module, Task 2's `camera_setup` module.

Flow, as in the spec section 2. Every prompt shows its default in brackets (the saved value, or the Global Constraints default). Steps:
1. Ask for the Pi address, then check `ssh -o BatchMode=yes -o ConnectTimeout=10 <host> true`. On failure, print the README section name for SSH keys and exit 1.
2. Ask about the screen (and its settings), then run the `eyes_fit` loop.
3. Save with `write_local_env`.
4. Copy `setup-pi.sh` with `scp ... <host>:setup-pi.sh`, then run `ssh -t <host> "sudo SCREEN=... ... bash ~/setup-pi.sh; rm -f ~/setup-pi.sh"` (values quoted with `printf %q`).
5. Run `scripts/deploy.sh`, tolerating its first-run exit 1.
6. Check `ssh <host> '~/mamaev-watchdog/.venv/bin/python -m mamaev_watchdog.credentials --check'`. If that fails:
   - ask for the user ID;
   - ask for the token with `read -rs`, asking again if blank;
   - send them with `printf '%s\n%s\n' "$user_id" "$token" | ssh <host> '... -m mamaev_watchdog.credentials'`;
   - `unset token`, then run deploy again.
7. `Set up the camera now? [Y/n]` runs `ssh -t <host> '... -m mamaev_watchdog.camera_setup'`.
8. Print "Send /status to your bot in Telegram".

Use `set -euo pipefail` and never `set -x`.

- [ ] **Step 1: Write the failing tests**

```python
def test_setup_shows_saved_answers_as_defaults(tmp_path): ...
    # fake ssh/scp scripts on PATH record their argv; feed Enter to every prompt with a saved file;
    # assert the recorded setup-pi command carries the saved values and the file is unchanged
def test_token_never_in_any_command_line_or_output(tmp_path): ...
    # credentials --check fails in the fake; type id and token; assert the token appears in no recorded argv,
    # not in stdout/stderr, and arrives on the fake's stdin byte for byte (token contains $ and quotes)
def test_blank_token_is_asked_again(tmp_path): ...
```

- [ ] **Step 2: Run them.** Expected: fail (no script).
- [ ] **Step 3: Implement.** Keep the script's functions small and put every reusable piece in `lib/common.sh`.
- [ ] **Step 4: Run all tests and lint.** Expected: all pass.
- [ ] **Step 5: Commit** `feat(scripts): add an interactive setup script for the user's computer`
- [ ] **Step 6: Owner check on the real Pi.** The owner runs `scripts/setup.sh`, accepts every default, types the `sudo` password, and declines saving in the camera tool. Expected:
  - `setup-pi.sh` prints only `[ok]` lines;
  - deploy prints `Service: active` and `Eyes: restarted`;
  - credentials are not asked for;
  - `watchdog.local.env` holds the defaults;
  - `/status` works.

  Agents can't do this step, because it needs the owner's `sudo` password.

### Task 7: Continuous integration

**Files:**
- Create: `.github/workflows/test.yml`

- [ ] **Step 1: Write the workflow.** On push and pull request, a Python matrix of `3.11` and `3.13` on `ubuntu-latest`: `pip install -e '.[dev]'`, then `pytest -q`, `ruff check .` and `ruff format --check .`. No secrets, no other permissions (`permissions: contents: read`).
- [ ] **Step 2: Check it locally.** `.venv/bin/python -c "import yaml"` may not exist, so check that the file parses with `ruby -ryaml -e 'YAML.load_file(".github/workflows/test.yml")'` (macOS ships Ruby), and run the same commands it runs locally. Expected: all pass. It first runs for real on the public repo.
- [ ] **Step 3: Commit** `ci: run the tests and lint on pushes and pull requests`

### Task 8: Licence, metadata and docs

**Files:**
- Create: `LICENSE`
- Modify: `pyproject.toml`, `README.md`, `AGENTS.md`

- [ ] **Step 1: `LICENSE`.** The standard MIT text with a `Copyright (c) 2026` line for the author credit (the author's name).
- [ ] **Step 2: `pyproject.toml`.**
  - `license = "MIT"` and `license-files = ["LICENSE"]`, if the build backend version supports it (check with `.venv/bin/pip install -e '.[dev]'`; otherwise use the classifier `License :: OSI Approved :: MIT License`);
  - `authors` with the author's name and email;
  - `[project.urls] Homepage = "https://github.com/kirillmamaev/watchdog"`.
- [ ] **Step 3: README rewrite.** Follow spec section 7:
  - Quick start: Imager, SSH key (passphrase and Keychain, adding a key to an existing Pi), Telegram bot, `scripts/setup.sh`.
  - Reference build and other hardware; the screen and no-screen setups; the camera tool; the settings tables including the new settings.
  - Every `watchdog.lan` explained as the default (`WATCHDOG_HOST` in `watchdog.local.env`); `192.168.1.50` as the example IP; Windows users pointed to WSL.
  - The owner's measurements labelled as examples ("a dark room with IR LEDs").
  - The Development file table with the new modules; a licence and author section at the end.
  - Keep it complete enough to rebuild a Pi from a blank SD card.
- [ ] **Step 4: AGENTS.md.** Follow spec section 8:
  - The Pi section uses `ssh <WATCHDOG_HOST>` from `watchdog.local.env` (default `watchdog.lan`).
  - Add a rule: hardware- or machine-specific values are settings asked by `scripts/setup.sh` or the camera tool, never hard-coded.
  - Landing work: contributions from others come as pull requests.
  - Shell scripts must stay bash 3.2-compatible.
- [ ] **Step 5: Privacy read-through.** Re-read the README, AGENTS.md and all of `docs/design/` against AGENTS.md "Privacy and secrets". Run `grep -rIn -E '\b10\.[0-9]+\.[0-9]+\.[0-9]+|/Users/|/private/tmp|claude-[0-9]' --exclude-dir=.venv --exclude-dir=.git .`. Expected: no matches except the rule text in AGENTS.md.
- [ ] **Step 6: Run all tests and lint.** Expected: all pass.
- [ ] **Step 7: Commit** `docs: add the mit licence and rewrite the readme for new users`

### Task 9: Land, deploy and verify on the owner's Pi

- [ ] **Step 1:** When the owner says so, squash `feat/open-source` onto `main` and push to the private repo over SSH.
- [ ] **Step 2:** Deploy (`scripts/deploy.sh`) after asking the owner, because it restarts the bot. Check the journal for errors and that `/status` works.

### Task 10: Secrets check and public repo

- [ ] **Step 1: Final tree scan.** Check every tracked file (`git ls-files`):

```bash
git ls-files -z | xargs -0 grep -nIE '[0-9]{8,10}:[A-Za-z0-9_-]{30,}|PRIVATE KEY|10\.[0-9]+\.[0-9]+\.[0-9]+|172\.(1[6-9]|2[0-9]|3[01])\.|192\.168\.(?!1\.50)|([0-9a-f]{2}:){5}[0-9a-f]{2}|/Users/|/private/tmp|claude-[0-9]+' 
git ls-files | grep -E '(^|/)\.superpowers/|\.local\.env$|(^|/)watchdog\.env$|\.pem$|\.key$|id_'
AUTHOR_EMAIL="$(sed -n 's/^authors = .*email = "\([^"]*\)".*/\1/p' pyproject.toml)"
git ls-files -z | xargs -0 grep -nIoE '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}' | grep -vF "${AUTHOR_EMAIL}" | grep -vE '@(pytest|dataclass|AGENTS|tty1)'
```

(Use `grep -P` or a Python script for the `192.168.` lookahead: macOS grep has no lookahead.)

Expected: no matches, other than placeholder IDs in tests. Then read every non-code file once, by eye, for names, places, employer names and home details.

- [ ] **Step 2: Owner actions on GitHub** (agents can't change repo settings here):
  - rename the current repo, for example to `watchdog-private`;
  - create an empty public repo at `https://github.com/kirillmamaev/watchdog` (no README, licence or `.gitignore`, so nothing conflicts).
- [ ] **Step 3: Build the public history.**
  - `git checkout --orphan public main`, then commit everything as `feat: initial public release`.
  - Run the Step 1 scan again on `git show --stat HEAD` and on the commit message.
- [ ] **Step 4: Push after the owner confirms.**
  - `git remote rename origin private`;
  - `git remote add origin git@github.com:kirillmamaev/watchdog.git`;
  - `git push origin public:main`.

  Then check on GitHub that the Actions workflow passes.
- [ ] **Step 5: Local tidy-up.** Make `main` track the public `origin/main` (`git branch -f main public`, then `git switch main`, `git branch -u origin/main`), delete `public`, and keep the `private` remote as the archive.
