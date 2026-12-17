# Guard Mode Implementation Plan

**Goal:** `/guard` and `/rest` commands that watch the camera for motion and send photo bursts, with a numbered ignore grid, guard mode remembered across restarts, back-online messages and stern eyes that watch where motion happens.

**Architecture:** The bot owns the camera through a `CameraManager` (off, or running while guarding). A guard loop (an asyncio task) grabs a small frame every `WATCHDOG_GUARD_CHECK_SECONDS`, a pure `MotionDetector` (numpy) decides motion, and a pure `GuardLogic` turns results into "burst", "follow" or nothing. Guard mode and freeze history live in a small JSON state file. The ignore list lives in the settings file and `/ignore` edits that one line atomically. The eyes get new events and a `guarding` flag in the status heartbeat.

**Tech Stack:** Python 3.11+, python-telegram-bot 22.x, picamera2 + numpy + Pillow (apt on the Pi; numpy and Pillow in the Mac dev extra only), pytest, ruff.

**Spec:** `docs/design/specs/2026-12-14-guard-mode-design.md`

## Global Constraints

- No personal names in code, docs, tests or commits. "The owner", they/them.
- numpy and Pillow are **not** runtime dependencies in `pyproject.toml` (the Pi gets them from apt with `python3-picamera2`). Add them to the `dev` extra so tests run on the Mac. `picamera2` is never imported at module level.
- Grid: 8 columns x 6 rows, cells 1-48, left to right, top to bottom.
- Settings (in `~/.config/mamaev-watchdog/watchdog.env`): `WATCHDOG_GUARD_CHECK_SECONDS` (default `0.5`, 0.2-60, bad = config error exit 2), `WATCHDOG_GUARD_SENSITIVITY` (`low`|`medium`|`high`, default `medium`, bad = exit 2), `WATCHDOG_GUARD_IGNORE_CELLS` (default empty, bad = keep last valid list and warn, never exit).
- Sensitivity thresholds (share of watched pixels changed): low `0.03`, medium `0.01`, high `0.005`.
- Start delay `10` s. Burst `3` photos `1` s apart, one album, caption `Motion detected, %d %b %Y %H:%M:%S` on the first photo. Quiet until `60` s without motion. Eyes stop following `3` s after the last motion event.
- Camera error retry every `30` s. Freeze = a camera call that doesn't return within `30` s: record it, exit for restart. `3` freezes within `900` s = pause guard mode.
- State file `~/.local/state/mamaev-watchdog/state.json`: `guarding`, `last_seen` (ISO 8601, updated every `60` s), `freezes` (list of ISO times). Missing or damaged = resting. All writes atomic (temp file in the same folder, then `os.replace`), mode 600.
- The settings file keeps every other line byte-for-byte when `/ignore` edits it. Mode 600.
- Exact user-facing texts are in the spec's tables and are copied verbatim into the tasks below.
- The bot never blocks on the eyes, the state file or the settings file in a way that can stop it serving commands.
- Commits: Conventional Commits, branch `feat/guard-mode`.

## Review Focus

1. **Power cut mid-write of the state or settings file:** the file is either the old or the new version, never empty or half-written. Pinned in Task 3 (`test_update_value_is_atomic_on_failure`) and Task 4 (`test_save_state_is_atomic_on_failure`).
2. **A person standing still after the burst:** frame differencing stops seeing them; the quiet period may end and the next movement gives a new burst. This is acceptable and must not crash or spam. Pinned in Task 6 (`test_new_burst_after_quiet_period`, `test_no_burst_during_quiet_period`).
3. **Lamp switched on or off while guarding:** no burst, detection resumes after a few seconds. Pinned in Task 5 (`test_brightness_jump_is_light_change`, `test_whole_frame_change_is_light_change`).
4. **All 48 cells ignored, or ignore list with duplicates and spaces:** no crash, no motion ever with all cells ignored, normalised list in replies. Pinned in Task 3 (`test_parse_cells_*`) and Task 5 (`test_all_cells_ignored_never_moves`).
5. **The internet drops during a burst:** the album send fails, the bot keeps guarding, counts the missed motion and reports it when back online. Pinned in Task 9 (`test_failed_album_counts_missed_motion`, `test_recovery_message_mentions_missed_motion`).

---

## File Structure

| File | Responsibility |
| --- | --- |
| `src/mamaev_watchdog/bot.py` | Modify: rename `guard` to `access_guard`; new commands; wiring |
| `src/mamaev_watchdog/link.py` | Modify: motion event with position, new event names, `guarding` in status |
| `src/mamaev_watchdog/config.py` | Modify: check seconds and sensitivity |
| `src/mamaev_watchdog/settings_file.py` | Settings file path, parsing, safe single-line update |
| `src/mamaev_watchdog/cells.py` | Parse and format ignore-cell lists |
| `src/mamaev_watchdog/state.py` | Guard state file: load, save, freezes |
| `src/mamaev_watchdog/motion.py` | `MotionDetector` (pure numpy) |
| `src/mamaev_watchdog/guard.py` | `GuardLogic` (start delay, burst, quiet period) and the async guard loop |
| `src/mamaev_watchdog/camera.py` | Modify: `CameraManager` (off / guarding), shared JPEG encoding |
| `src/mamaev_watchdog/grid.py` | Draw the numbered grid on a photo (Pillow) |
| `src/mamaev_watchdog/online.py` | Back-online message texts |
| `src/mamaev_watchdog/health.py` | Modify: report recovery from "down" |
| `src/mamaev_watchdog/eyes/shapes.py`, `render.py`, `animator.py`, `app.py`, `settings.py` | Modify: stern shape, overlay colour and multi-row overlay, guarding mode |
| `deploy/watchdog.env.example`, `README.md`, `pyproject.toml` | Modify |
| `tests/...` | One test file per new module; existing files extended |

---

### Task 1: Rename the owner-only check to `access_guard`

**Files:**
- Modify: `src/mamaev_watchdog/bot.py:39,164`, `tests/test_bot.py`

- [ ] **Step 1: Rename the function and its registration; rename the 5 `test_guard_*` tests to `test_access_guard_*` and every `guard` reference in `tests/test_bot.py` to `access_guard`.** No other change.
- [ ] **Step 2: Run the suite.** Run: `.venv/bin/pytest -q && .venv/bin/ruff check .` Expected: same count as before the change (156), all PASS. `grep -n "\bguard\b" src/mamaev_watchdog/bot.py` prints nothing.
- [ ] **Step 3: Commit**

```bash
git add src/mamaev_watchdog/bot.py tests/test_bot.py
git commit -m "refactor(bot): rename the owner-only check to access_guard"
```

---

### Task 2: Link protocol additions

**Files:**
- Modify: `src/mamaev_watchdog/link.py`
- Test: `tests/test_link.py`

**Interfaces:**
- Produces:
  - `EVENTS = ("photo", "help", "unknown", "stranger", "guard", "rest", "grid", "ignore", "motion")`
  - `@dataclass(frozen=True) class Event: name: str; x: float | None = None; y: float | None = None; burst: bool = False`
  - `@dataclass(frozen=True) class Status: telegram_ok: bool; guarding: bool = False`
  - Wire: motion = `{"type": "event", "name": "motion", "x": float, "y": float, "burst": bool}`; other events unchanged; status adds `"guarding": bool` (missing on decode = `False`, so old senders still work).

- [ ] **Step 1: Write the failing tests**

```python
def test_motion_event_round_trip():
    m = Event("motion", x=0.25, y=0.75, burst=True)
    assert decode(encode(m)) == m
    assert json.loads(encode(m)) == {"type": "event", "name": "motion", "x": 0.25, "y": 0.75, "burst": True}

def test_plain_events_keep_old_wire_format():
    assert json.loads(encode(Event("guard"))) == {"type": "event", "name": "guard"}

def test_status_carries_guarding():
    assert json.loads(encode(Status(True, guarding=True))) == {"type": "status", "telegram": "ok", "guarding": True}
    assert decode(b'{"type":"status","telegram":"ok"}') == Status(True, guarding=False)

@pytest.mark.parametrize("data", [
    b'{"type":"event","name":"motion"}', b'{"type":"event","name":"motion","x":2,"y":0.5}',
    b'{"type":"event","name":"motion","x":"a","y":0.5}', b'{"type":"status","telegram":"ok","guarding":"yes"}',
])
def test_decode_rejects_bad_motion_and_status(data):
    assert decode(data) is None
```

- [ ] **Step 2: Run to verify they fail.** Run: `.venv/bin/pytest tests/test_link.py -q` Expected: FAIL (unexpected keyword `x`, `guarding`).
- [ ] **Step 3: Implement.** Motion needs numeric `x`, `y` in 0..1 (bool not accepted as a number) and an optional bool `burst`.
- [ ] **Step 4: Run tests and lint.** Run: `.venv/bin/pytest -q && .venv/bin/ruff check .` Expected: all PASS.
- [ ] **Step 5: Commit** `feat(link): add motion position, guard events and guarding status`

---

### Task 3: Settings: config values, ignore cells, safe settings-file edits

**Files:**
- Create: `src/mamaev_watchdog/settings_file.py`, `src/mamaev_watchdog/cells.py`
- Modify: `src/mamaev_watchdog/config.py`, `src/mamaev_watchdog/eyes/settings.py` (import `SETTINGS_FILE`, `parse_env_file` from `settings_file`), `deploy/watchdog.env.example`, `pyproject.toml` (dev extra: `numpy`, `pillow`)
- Test: `tests/test_settings_file.py`, `tests/test_cells.py`, `tests/test_config.py`

**Interfaces:**
- Produces:
  - `settings_file.SETTINGS_FILE = "~/.config/mamaev-watchdog/watchdog.env"`, `settings_file.settings_path() -> Path` (expanded), `parse_env_file(text: str) -> dict[str, str]` (moved unchanged from `eyes/settings.py`)
  - `settings_file.read_value(path: Path, key: str) -> str | None` - `None` if the file or key is missing
  - `settings_file.update_value(path: Path, key: str, value: str) -> None` - replaces the first `KEY=` line (ignoring leading spaces) or appends `KEY=value` (adding a newline first if the file doesn't end with one); other lines byte-for-byte; temp file in the same folder, `os.chmod(tmp, 0o600)`, `os.replace`; on any exception the temp file is removed and the original is untouched
  - `cells.GRID_COLUMNS = 8`, `cells.GRID_ROWS = 6`, `cells.CELL_COUNT = 48`
  - `class CellsError(ValueError)`
  - `cells.parse_cells(text: str) -> frozenset[int]` - `""`, `"none"` (any case) = empty; comma-separated numbers and `a-b` ranges, spaces allowed; raises `CellsError` with a short message naming the bad part (`"'foo' isn't a cell number"`, `"cell 99 is outside 1-48"`, `"range 9-3 goes backwards"`)
  - `cells.format_cells(cells: frozenset[int]) -> str` - sorted, consecutive runs of 3+ as ranges: `{9,10,17,18,19,20}` -> `"9, 10, 17-20"`; empty -> `"none"`
  - `config.Config` gains `guard_check_seconds: float = 0.5`, `guard_sensitivity: str = "medium"`; `load_config` validates per Global Constraints (messages name the key)

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_cells.py
def test_parse_cells_numbers_and_ranges(): assert parse_cells(" 9, 10 ,17-20") == frozenset({9, 10, 17, 18, 19, 20})
def test_parse_cells_duplicates_collapse(): assert parse_cells("3,3,1-3") == frozenset({1, 2, 3})
@pytest.mark.parametrize("text", ["", "  ", "none", "NONE"])
def test_parse_cells_empty(text): assert parse_cells(text) == frozenset()
@pytest.mark.parametrize("text,fragment", [("9,foo", "foo"), ("99", "99"), ("0", "0"), ("9-3", "9-3"), ("1-", "1-")])
def test_parse_cells_errors_name_the_bad_part(text, fragment):
    with pytest.raises(CellsError, match=re.escape(fragment)): parse_cells(text)
def test_format_cells(): assert format_cells(frozenset({9, 10, 17, 18, 19, 20})) == "9, 10, 17-20"
def test_format_cells_empty(): assert format_cells(frozenset()) == "none"
def test_all_48(): assert format_cells(parse_cells("1-48")) == "1-48"

# tests/test_settings_file.py
def test_update_replaces_only_that_line(tmp_path):
    p = tmp_path / "w.env"; p.write_text("# c\nWATCHDOG_BOT_TOKEN=1:x\nWATCHDOG_GUARD_IGNORE_CELLS=1\nZ=2\n"); p.chmod(0o600)
    update_value(p, "WATCHDOG_GUARD_IGNORE_CELLS", "9,10")
    assert p.read_text() == "# c\nWATCHDOG_BOT_TOKEN=1:x\nWATCHDOG_GUARD_IGNORE_CELLS=9,10\nZ=2\n"
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
def test_update_appends_when_missing_and_no_trailing_newline(tmp_path):
    p = tmp_path / "w.env"; p.write_text("A=1")
    update_value(p, "B", "2"); assert p.read_text() == "A=1\nB=2\n"
def test_update_value_is_atomic_on_failure(tmp_path, monkeypatch):
    p = tmp_path / "w.env"; p.write_text("A=1\n")
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError): update_value(p, "A", "2")
    assert p.read_text() == "A=1\n" and list(tmp_path.iterdir()) == [p]
def test_read_value(tmp_path):
    p = tmp_path / "w.env"; p.write_text("A = '1'\n")
    assert read_value(p, "A") == "1" and read_value(p, "B") is None and read_value(tmp_path / "x", "A") is None

# tests/test_config.py additions
def test_guard_defaults(): c = load_config(BASE); assert (c.guard_check_seconds, c.guard_sensitivity) == (0.5, "medium")
@pytest.mark.parametrize("value", ["0.1", "61", "fast", "nan"])
def test_bad_check_seconds(value):
    with pytest.raises(ConfigError, match="WATCHDOG_GUARD_CHECK_SECONDS"): load_config({**BASE, "WATCHDOG_GUARD_CHECK_SECONDS": value})
def test_bad_sensitivity():
    with pytest.raises(ConfigError, match="WATCHDOG_GUARD_SENSITIVITY"): load_config({**BASE, "WATCHDOG_GUARD_SENSITIVITY": "max"})
def test_sensitivity_case_insensitive(): assert load_config({**BASE, "WATCHDOG_GUARD_SENSITIVITY": "High"}).guard_sensitivity == "high"
```

- [ ] **Step 2: Run to verify they fail.** Run: `.venv/bin/pip install -q -e '.[dev]' && .venv/bin/pytest tests/test_cells.py tests/test_settings_file.py tests/test_config.py -q` Expected: FAIL (`ModuleNotFoundError`, then config assertion failures).
- [ ] **Step 3: Implement; add the three settings with comments to `deploy/watchdog.env.example`** (the ignore line explains `/grid` and `/ignore`).
- [ ] **Step 4: Run tests and lint.** Run: `.venv/bin/pytest -q && .venv/bin/ruff check .` Expected: all PASS (eyes settings tests unchanged and passing).
- [ ] **Step 5: Commit** `feat(config): add guard settings, ignore cells and safe settings edits`

---

### Task 4: Guard state file

**Files:**
- Create: `src/mamaev_watchdog/state.py`
- Test: `tests/test_state.py`

**Interfaces:**
- Produces:
  - `STATE_FILE = "~/.local/state/mamaev-watchdog/state.json"`, `state_path() -> Path`
  - `FREEZE_WINDOW_S = 900.0`, `FREEZE_LIMIT = 3`
  - `@dataclass class GuardState: guarding: bool = False; last_seen: datetime | None = None; freezes: list[datetime] = field(default_factory=list)`
  - `load_state(path: Path) -> tuple[GuardState, str | None]` - second value: `None` (loaded), `"missing"` (no file) or `"damaged"` (unreadable, bad JSON, wrong types). Missing/damaged give `GuardState()` (resting).
  - `save_state(path: Path, state: GuardState) -> None` - atomic, creates the folder (mode 700), file mode 600
  - `recent_freezes(state: GuardState, now: datetime) -> int` - freezes within `FREEZE_WINDOW_S`
  - `record_freeze(state: GuardState, now: datetime) -> None` - appends `now`, drops entries older than the window

- [ ] **Step 1: Write the failing tests**

```python
def test_missing_is_resting(tmp_path): assert load_state(tmp_path / "s.json") == (GuardState(), "missing")
@pytest.mark.parametrize("text", ["", "{", "[]", '{"guarding": "yes"}', '{"guarding": true, "last_seen": "soon"}'])
def test_damaged_is_resting(tmp_path, text):
    p = tmp_path / "s.json"; p.write_text(text); assert load_state(p) == (GuardState(), "damaged")
def test_round_trip(tmp_path):
    p = tmp_path / "d" / "s.json"; t = datetime(2026, 12, 14, 21, 3, tzinfo=UTC)
    s = GuardState(guarding=True, last_seen=t, freezes=[t]); save_state(p, s)
    assert load_state(p) == (s, None) and stat.S_IMODE(p.stat().st_mode) == 0o600
def test_save_state_is_atomic_on_failure(tmp_path, monkeypatch):
    p = tmp_path / "s.json"; save_state(p, GuardState(guarding=True)); before = p.read_text()
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("x")))
    with pytest.raises(OSError): save_state(p, GuardState())
    assert p.read_text() == before and sorted(x.name for x in tmp_path.iterdir()) == ["s.json"]
def test_freezes_window():
    t0 = datetime(2026, 12, 14, 21, 0, tzinfo=UTC); s = GuardState()
    for m in (0, 5, 10): record_freeze(s, t0 + timedelta(minutes=m))
    assert recent_freezes(s, t0 + timedelta(minutes=10)) == 3
    assert recent_freezes(s, t0 + timedelta(minutes=16)) == 1
```

- [ ] **Step 2: Run to verify they fail.** Run: `.venv/bin/pytest tests/test_state.py -q` Expected: FAIL `ModuleNotFoundError`.
- [ ] **Step 3: Implement** (timezone-aware UTC datetimes, ISO strings in the file).
- [ ] **Step 4: Run tests and lint.** Expected: all PASS.
- [ ] **Step 5: Commit** `feat(state): remember guard mode and camera freezes`

---

### Task 5: Motion detector

**Files:**
- Create: `src/mamaev_watchdog/motion.py`
- Test: `tests/test_motion.py`

**Interfaces:**
- Consumes: `GRID_COLUMNS`, `GRID_ROWS` (Task 3)
- Produces:
  - `THRESHOLDS = {"low": 0.03, "medium": 0.01, "high": 0.005}`, `PIXEL_DELTA = 25`, `LIGHT_CHANGE_SHARE = 0.5`, `LIGHT_CHANGE_MEAN = 30.0`, `LIGHT_SETTLE_S = 3.0`
  - `@dataclass(frozen=True) class MotionResult: motion: bool; x: float = 0.5; y: float = 0.5; light_change: bool = False; share: float = 0.0`
  - `class MotionDetector:` `__init__(self, sensitivity: str = "medium", ignored: frozenset[int] = frozenset())`, `set_ignored(self, ignored: frozenset[int]) -> None`, `reset(self) -> None`, `check(self, frame: np.ndarray, now: float) -> MotionResult`

Algorithm (frame: 2-D `uint8` greyscale, any size, typically 160x120):
1. First frame after construction or `reset()`: store as reference, return `MotionResult(False)`.
2. While `now < settle_until`: store the frame as reference, return no motion.
3. `changed = abs(frame.astype(int16) - reference) > PIXEL_DELTA`. Watched mask = all pixels outside ignored cells (cell of pixel `(r, c)` = `(r * GRID_ROWS // h) * GRID_COLUMNS + (c * GRID_COLUMNS // w) + 1`).
4. Light change if `changed.mean() > LIGHT_CHANGE_SHARE` or `abs(frame.mean() - reference.mean()) > LIGHT_CHANGE_MEAN`: reference = frame, `settle_until = now + LIGHT_SETTLE_S`, return `MotionResult(False, light_change=True)`.
5. `share` = changed and watched / watched (0 if nothing watched). Motion if `share >= THRESHOLDS[sensitivity]`. Position = mean column and row of changed watched pixels / width and height.
6. Reference = frame (differencing between consecutive checks).

- [ ] **Step 1: Write the failing tests**

Helpers: `still = np.full((120, 160), 100, np.uint8)`; `with_box(r0, r1, c0, c1, value=200)` returns `still` with that rectangle set.

```python
def test_first_frame_is_reference(): assert not MotionDetector().check(still, 0).motion
def test_same_frame_no_motion():
    d = MotionDetector(); d.check(still, 0); assert not d.check(still, 1).motion
def test_person_sized_change_is_motion_with_position():
    d = MotionDetector(); d.check(still, 0)
    r = d.check(with_box(40, 100, 120, 150), 1)          # right side of the picture
    assert r.motion and r.x > 0.7 and 0.4 < r.y < 0.75
def test_tiny_change_below_medium_threshold():
    d = MotionDetector(); d.check(still, 0); assert not d.check(with_box(0, 5, 0, 5), 1).motion
def test_high_sensitivity_catches_smaller_change():
    box = with_box(0, 12, 0, 12)                         # 144 px = 0.75% of 19200
    for sens, expected in (("medium", False), ("high", True)):
        d = MotionDetector(sens); d.check(still, 0); assert d.check(box, 1).motion is expected
def test_ignored_cells_are_not_watched():
    d = MotionDetector(ignored=frozenset({8, 16, 24, 32, 40, 48})); d.check(still, 0)   # right column
    assert not d.check(with_box(0, 120, 141, 160), 1).motion
def test_all_cells_ignored_never_moves():
    d = MotionDetector(ignored=frozenset(range(1, 49))); d.check(still, 0)
    assert not d.check(with_box(0, 120, 0, 160, 255), 1).motion
def test_brightness_jump_is_light_change():
    d = MotionDetector(); d.check(still, 0)
    r = d.check(np.full((120, 160), 160, np.uint8), 1); assert r.light_change and not r.motion
def test_whole_frame_change_is_light_change():
    d = MotionDetector(); d.check(still, 0)
    noisy = still.copy(); noisy[:, ::2] = 200                 # half the picture, mean +50
    assert d.check(noisy, 1).light_change
def test_settles_after_light_change():
    d = MotionDetector(); d.check(still, 0); bright = np.full((120, 160), 160, np.uint8)
    d.check(bright, 1)
    assert not d.check(with_box(40, 100, 0, 40, 250), 2).motion        # still settling
    d.check(bright, 4.5)
    assert d.check(np.where(with_box(40, 100, 0, 40) == 200, 250, 160).astype(np.uint8), 5.5).motion
def test_set_ignored_applies_immediately():
    d = MotionDetector(); d.check(still, 0); d.set_ignored(frozenset(range(1, 49)))
    assert not d.check(with_box(40, 100, 120, 150), 1).motion
```

- [ ] **Step 2: Run to verify they fail.** Run: `.venv/bin/pytest tests/test_motion.py -q` Expected: FAIL `ModuleNotFoundError`.
- [ ] **Step 3: Implement** (cache the watched mask per frame shape and ignored set).
- [ ] **Step 4: Run tests and lint.** Expected: all PASS.
- [ ] **Step 5: Commit** `feat(motion): detect motion between frames with an ignore grid`

---

### Task 6: Guard logic and camera manager

**Files:**
- Create: `src/mamaev_watchdog/guard.py` (logic only in this task)
- Modify: `src/mamaev_watchdog/camera.py`
- Test: `tests/test_guard.py`, `tests/test_camera.py`

**Interfaces:**
- Consumes: `MotionResult` (Task 5), `Photo`, `Mode`, `choose_mode` (existing)
- Produces:
  - `guard.START_DELAY_S = 10.0`, `BURST_SIZE = 3`, `BURST_GAP_S = 1.0`, `QUIET_S = 60.0`
  - `@dataclass(frozen=True) class Action: kind: str  # "none" | "burst" | "follow"; x: float = 0.5; y: float = 0.5`
  - `class GuardLogic:` `__init__(self, started: float)`, `on_result(self, result: MotionResult, now: float) -> Action`
    - before `started + START_DELAY_S`: always `"none"` (results ignored)
    - motion and not in quiet period: `"burst"` (enter quiet period)
    - motion in quiet period: `"follow"` (and the 60 s quiet countdown restarts)
    - no motion: `"none"`; the quiet period ends once `now - last_motion >= QUIET_S`
  - `camera.encode_jpeg(image, mode: Mode) -> bytes` (factored from `PiCamera.capture`: `"L"` at night, `"RGB"` by day, quality 85)
  - `class CameraManager:` `__init__(self, lux_threshold: float, one_shot: Camera | None = None)` (`one_shot` defaults to `PiCamera(lux_threshold)`)
    - `guarding: bool` property
    - `start_guarding(self) -> None` - opens picamera2 with a video configuration: `main` 1296x972, `lores` 160x120 `YUV420`, NoIR tuning, frame duration limited to about 5 fps
    - `stop(self) -> None` - stop and close (stop in `try`, close in `finally`); safe to call twice
    - `frame(self) -> np.ndarray` - greyscale `lores` frame (Y plane, `[:120, :160]`); only while guarding
    - `capture(self) -> Photo` - while guarding: from the running camera (`capture_metadata`, `choose_mode`, `capture_image("main")`, `encode_jpeg`); otherwise `one_shot.capture()`
    - all camera calls run in worker threads (the caller uses `asyncio.to_thread`); methods are guarded by a `threading.Lock`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_guard.py  (M = MotionResult(True, 0.8, 0.5), N = MotionResult(False))
def test_nothing_during_start_delay(): assert GuardLogic(started=0).on_result(M, 9.9) == Action("none")
def test_first_motion_bursts(): assert GuardLogic(started=0).on_result(M, 10).kind == "burst"
def test_no_burst_during_quiet_period():
    g = GuardLogic(0); g.on_result(M, 10)
    assert g.on_result(M, 11) == Action("follow", 0.8, 0.5) and g.on_result(M, 60).kind == "follow"
def test_quiet_period_restarts_while_motion_continues():
    g = GuardLogic(0); g.on_result(M, 10); g.on_result(M, 60); assert g.on_result(M, 115).kind == "follow"
def test_new_burst_after_quiet_period():
    g = GuardLogic(0); g.on_result(M, 10); g.on_result(N, 30)
    assert g.on_result(M, 70).kind == "burst"
def test_no_motion_is_none(): g = GuardLogic(0); assert g.on_result(N, 20) == Action("none")

# tests/test_camera.py additions (FakePicamera2 from the existing file, extended with
# create_video_configuration, capture_array returning np.zeros((180, 160), np.uint8),
# capture_image returning a PIL image, set_controls)
def test_manager_one_shot_when_not_guarding():  # fake one_shot camera is called, picamera2 not opened
def test_manager_frame_is_lores_y_plane(fake_picamera2):  # start_guarding(); frame().shape == (120, 160)
def test_manager_capture_uses_running_camera(fake_picamera2):  # start_guarding(); capture() returns a Photo; only one Picamera2 instance created
def test_manager_stop_closes_even_if_stop_fails(fake_picamera2):  # stop raises; close still called; guarding is False
def test_frame_when_not_guarding_raises():  # RuntimeError
```

Write each commented camera test as real code with the assertion in its comment.

- [ ] **Step 2: Run to verify they fail.** Run: `.venv/bin/pytest tests/test_guard.py tests/test_camera.py -q` Expected: FAIL.
- [ ] **Step 3: Implement `GuardLogic` and `CameraManager`; make `PiCamera.capture` use `encode_jpeg`.**
- [ ] **Step 4: Run tests and lint.** Expected: all PASS.
- [ ] **Step 5: Commit** `feat(guard): add burst and quiet-period logic and a camera manager`

---

### Task 7: Grid photo

**Files:**
- Create: `src/mamaev_watchdog/grid.py`
- Test: `tests/test_grid.py`

**Interfaces:**
- Consumes: `GRID_COLUMNS`, `GRID_ROWS`, `format_cells` (Task 3)
- Produces: `draw_grid(jpeg: bytes, ignored: frozenset[int]) -> bytes` - thin lines between cells, each cell's number in its top-left corner on a small dark box for contrast, ignored cells darkened and cross-hatched; output JPEG same size as input. `grid_caption(ignored: frozenset[int]) -> str` = `f"Ignored cells: {format_cells(ignored)}"`.

- [ ] **Step 1: Write the failing tests**

```python
def jpeg(w=1296, h=972, value=128):
    buf = io.BytesIO(); Image.new("RGB", (w, h), (value,) * 3).save(buf, "JPEG"); return buf.getvalue()
def test_same_size(): assert Image.open(io.BytesIO(draw_grid(jpeg(), frozenset()))).size == (1296, 972)
def test_ignored_cell_is_darker():
    out = Image.open(io.BytesIO(draw_grid(jpeg(), frozenset({1})))).convert("L")
    def mean(x0, y0): return ImageStat.Stat(out.crop((x0 + 60, y0 + 60, x0 + 120, y0 + 120))).mean[0]
    assert mean(0, 0) < mean(162, 0) - 20      # cell 1 vs cell 2
def test_caption(): assert grid_caption(frozenset({9, 10, 17, 18, 19, 20})) == "Ignored cells: 9, 10, 17-20"
def test_caption_none(): assert grid_caption(frozenset()) == "Ignored cells: none"
def test_greyscale_input_works(): draw_grid(jpeg_l(), frozenset({48}))   # night photos are "L" mode
```

- [ ] **Step 2: Run to verify they fail.** Expected: FAIL `ModuleNotFoundError`.
- [ ] **Step 3: Implement with `PIL.ImageDraw`** (convert to RGB first; default font, scaled with `ImageFont.load_default(size=...)` when available).
- [ ] **Step 4: Run tests and lint.** Expected: all PASS.
- [ ] **Step 5: Commit** `feat(grid): draw the numbered ignore grid on a photo`

---

### Task 8: Bot commands and the guard loop

**Files:**
- Modify: `src/mamaev_watchdog/guard.py` (add the loop), `src/mamaev_watchdog/bot.py`, `src/mamaev_watchdog/__main__.py`
- Test: `tests/test_guard_loop.py`, `tests/test_bot.py`

**Interfaces:**
- Consumes: Tasks 2-7
- Produces:
  - Texts in `bot.py`: `GUARD_ON_TEXT = "Guarding. Watching for motion in 10 seconds."`, `GUARD_ALREADY_TEXT = "Already guarding."`, `REST_TEXT = "Resting. Camera off."`, `REST_ALREADY_TEXT = "Already resting."`, `IGNORE_SET_TEXT = "Ignoring cells: {cells}."`, `IGNORE_NONE_TEXT = "Ignoring no cells."`, `CAMERA_RETRY_TEXT = "Guard camera error. Retrying every 30 seconds."`, `CAMERA_BACK_TEXT = "Guard camera working again."`, `MOTION_CAPTION = "Motion detected, {time}"` (time `%d %b %Y %H:%M:%S`).
  - `HELP_TEXT` lists `/photo`, `/guard`, `/rest`, `/grid`, `/ignore`, `/help` with one short line each; `COMMANDS` adds `("guard", "Watch for motion")`, `("rest", "Stop watching")`, `("grid", "Photo with the ignore grid")`, `("ignore", "Set ignored grid cells")`.
  - `guard.CAMERA_TIMEOUT_S = 30.0`, `guard.RETRY_S = 30.0`
  - `async def guard_loop(ctx: GuardContext) -> None` where `GuardContext` is a dataclass holding: `camera: CameraManager`, `detector: MotionDetector`, `logic: GuardLogic`, `check_seconds: float`, `send_burst: Callable[[list[Photo]], Awaitable[bool]]` (True if sent), `notify: Callable[[str], Awaitable[None]]`, `eyes: EyesSender`, `on_freeze: Callable[[], None]`, `clock`, `sleep`, `to_thread` (injectable for tests), `missed_motion: int = 0`.
    - every `check_seconds` (default 0.5): `frame = await wait_for(to_thread(camera.frame), CAMERA_TIMEOUT_S)`; `result = detector.check(frame, now)`; `action = logic.on_result(result, now)`
    - motion -> `eyes.send(Event("motion", x=result.x, y=result.y, burst=action.kind == "burst"))`
    - `"burst"`: 3 photos via `camera.capture` with `BURST_GAP_S` between, then `send_burst`; if it returns False, `missed_motion += 1`
    - timeout -> `on_freeze()` (records the freeze and exits); other camera exception -> `notify(CAMERA_RETRY_TEXT)` once, `camera.stop()`, retry `start_guarding()` every `RETRY_S`, `notify(CAMERA_BACK_TEXT)` on success
- Bot behaviour:
  - `/guard`: re-read ignore cells from the settings file; if invalid, keep the current list and append `" Ignore list in the settings file is invalid: <error>. Using: <cells>."` to the reply; start camera and loop task, save `guarding=True`, eyes `Event("guard")`.
  - `/rest`: cancel the loop task, `camera.stop()` (in a thread), save `guarding=False`, eyes `Event("rest")`.
  - `/ignore` with no text: reply `IGNORE_SET_TEXT`/`IGNORE_NONE_TEXT` for the current file value. With text: `parse_cells`; on `CellsError` reply `"Couldn't set ignored cells: {error}. Example: /ignore 9,10,17-20"`; else `update_value(...)` with `format_cells` output without spaces (`"9,10,17-20"`, empty for none), `detector.set_ignored`, reply. Eyes `Event("ignore")`.
  - `/grid`: re-read cells, `camera.capture` (running or one-shot), `draw_grid`, reply photo with `grid_caption`. Eyes `Event("grid")`.
  - `/photo` uses `camera.capture` (works in both states).
  - Album: `bot.send_media_group(chat_id=owner, media=[InputMediaPhoto(p.jpeg, caption=MOTION_CAPTION...) , InputMediaPhoto(...), InputMediaPhoto(...)])`; `TelegramError` -> logged, returns False.
  - The heartbeat's status now carries `guarding` (pass a `Callable[[], bool]` to `heartbeat`).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_guard_loop.py - FakeCamera with scripted frames, FakeTime (clock/sleep stopping after N sleeps),
# to_thread=lambda f: async-wrap f(), notify/send_burst as AsyncMock, eyes FakeSender.
async def test_motion_after_delay_sends_burst_of_three():
    # frames: still x11 then a moving box; send_burst awaited once with 3 photos; eyes got Event("motion", burst=True)
async def test_following_motion_sends_follow_events_not_bursts():
    # moving box alternates for 5 checks after the burst: send_burst awaited once; >=3 Event("motion", burst=False)
async def test_failed_album_counts_missed_motion():
    # send_burst returns False -> ctx.missed_motion == 1, loop keeps running
async def test_camera_error_notifies_once_and_retries():
    # frame raises RuntimeError 3 times then works: notify awaited with CAMERA_RETRY_TEXT once, then CAMERA_BACK_TEXT once
async def test_camera_hang_calls_on_freeze():
    # to_thread raises TimeoutError (simulated wait_for timeout) -> on_freeze called once

# tests/test_bot.py additions (context.bot_data gets "camera" (fake manager), "detector", "state_path" (tmp),
# "settings_path" (tmp file), "guard_task": None, "eyes")
async def test_guard_command_starts_and_saves():   # reply GUARD_ON_TEXT; load_state(...).guarding is True; Event("guard") sent
async def test_guard_twice_says_already():
async def test_rest_command_stops_and_saves():     # REST_TEXT; camera.stop called; guarding False; Event("rest")
async def test_rest_when_resting_says_already():
async def test_ignore_sets_file_and_detector():    # /ignore 9,10,17-20 -> file line "WATCHDOG_GUARD_IGNORE_CELLS=9,10,17-20"; reply "Ignoring cells: 9, 10, 17-20."
async def test_ignore_none_clears():               # file line "WATCHDOG_GUARD_IGNORE_CELLS="; reply IGNORE_NONE_TEXT
async def test_ignore_bad_input_changes_nothing(): # "/ignore 9,foo" -> reply starts "Couldn't set ignored cells: 'foo'"; file unchanged
async def test_ignore_shows_current():             # file has 1-4 -> reply "Ignoring cells: 1-4."
async def test_grid_replies_photo_with_caption():  # reply_photo caption "Ignored cells: none"
async def test_guard_with_invalid_file_cells_warns(): # file "9,foo" -> reply contains "invalid" and guarding still starts
```

Write each commented test as real code with the assertions in its comment. Commands get their arguments from `context.args` (a list of strings): join with `","`.

- [ ] **Step 2: Run to verify they fail.** Expected: FAIL.
- [ ] **Step 3: Implement `guard_loop`, the commands and wiring;** `build_application` creates `CameraManager`, `MotionDetector(config.guard_sensitivity, <cells from file>)`, and paths; `__main__` passes the camera manager.
- [ ] **Step 4: Run tests and lint.** Expected: all PASS.
- [ ] **Step 5: Commit** `feat(bot): add guard, rest, grid and ignore commands with motion bursts`

---

### Task 9: Restore guard mode, back-online messages, freezes

**Files:**
- Create: `src/mamaev_watchdog/online.py`
- Modify: `src/mamaev_watchdog/bot.py`, `src/mamaev_watchdog/health.py`
- Test: `tests/test_online.py`, `tests/test_health.py`, `tests/test_bot.py`

**Interfaces:**
- Consumes: `GuardState`, `load_state`, `save_state`, `record_freeze`, `recent_freezes`, `FREEZE_LIMIT` (Task 4)
- Produces:
  - `online.startup_message(problem: str | None, last_seen: datetime | None, now: datetime, guarding: bool, froze: bool, paused: bool, warnings: list[str]) -> str`. Texts (times in local time `%H:%M`, minutes rounded, at least 1):
    - loaded with last_seen: `"Hello, I'm back online. I was offline from 21:03 to 21:15 (about 12 minutes). Guard mode is on."` (`off` when resting)
    - `problem == "missing"`: `"Hello, I'm online. Guard mode is off."`
    - `problem == "damaged"`: `"Hello, I'm back online. I couldn't read my saved guard mode, so I'm resting. Send /guard to start guarding again."`
    - `froze`: append `" Restarted after the camera froze."`; `paused`: append `" The camera keeps freezing, so guard mode is paused. Send /guard to try again."`
    - each warning appended as `" " + warning`
  - `online.recovery_message(minutes: int, guarding: bool, missed_motion: int) -> str`: `"Back online after 8 minutes without internet. Guard mode is on."` plus `" Motion was detected 2 times while offline."` when `missed_motion > 0` (`1 time` singular)
  - `health.TelegramHealth` gains `went_down_at: float | None` and `check_recovered(self, now: float) -> float | None` - returns seconds offline once, at the first `mark_ok` after being down (down = `is_ok` False), else `None`
  - `heartbeat(..., on_recovered: Callable[[float], Awaitable[None]] | None = None, guarding: Callable[[], bool] = lambda: False)`

Bot behaviour:
- `post_init`: `state, problem = load_state(...)`. If the state records a freeze within the last 120 s (`froze`), and `recent_freezes >= FREEZE_LIMIT`: `guarding = False`, `paused = True`, save. Send `startup_message` (retry later via the heartbeat if sending fails). If guarding: start camera and loop (start delay applies). Start a task that sets `last_seen = now` and saves every 60 s.
- `on_freeze` (from the guard loop and `/photo` timeout): `record_freeze(state, now)`, save, then the existing exit-for-restart.
- `on_recovered(seconds)`: send `recovery_message(round(seconds / 60), guarding, ctx.missed_motion)`, reset `missed_motion`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_online.py - pin every text above exactly, including singular "1 time", "about 1 minute"
# (minutes >= 1), on/off, froze and paused suffixes, and warnings order.

# tests/test_health.py additions
def test_check_recovered_reports_once():
    h = TelegramHealth(now=0)
    h.mark_ok(10)
    assert h.check_recovered(20) is None          # never went down
    assert not h.is_ok(50)                        # 40 s without success: down
    h.mark_ok(100)
    assert h.check_recovered(100) == pytest.approx(60, abs=1)   # down since 40 s after the last success
    assert h.check_recovered(105) is None         # reported only once
async def test_heartbeat_calls_on_recovered():
    # probe fails until fake time 60 then succeeds -> on_recovered awaited once with seconds >= 30
async def test_status_includes_guarding():
    # guarding=lambda: True -> last Status has guarding True

# tests/test_bot.py additions
async def test_startup_restores_guarding():        # state file guarding True -> camera started, message contains "Guard mode is on."
async def test_startup_damaged_state_rests():       # damaged file -> camera not started, message is the damaged text
async def test_startup_pauses_after_three_freezes(): # 3 freezes in the last 10 min, newest 30 s ago -> guarding False saved, paused text
async def test_photo_freeze_records_freeze():       # capture hangs -> freeze saved before on_capture_hang
async def test_recovery_message_mentions_missed_motion(): # missed_motion=2 -> "Motion was detected 2 times while offline."
```


- [ ] **Step 2: Run to verify they fail.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run tests and lint.** Expected: all PASS.
- [ ] **Step 5: Commit** `feat(bot): remember guard mode and say when back online`

---

### Task 10: Eyes: stern guarding look

**Files:**
- Modify: `src/mamaev_watchdog/eyes/shapes.py`, `render.py`, `animator.py`, `app.py`
- Test: `tests/test_shapes.py`, `tests/test_render.py`, `tests/test_animator.py`, `tests/test_eyes_app.py`

**Interfaces:**
- Consumes: `Event` with `x`, `y`, `burst`; `Status.guarding` (Task 2)
- Produces:
  - Shapes `"stern"` (rows exactly as in the spec) and `"stern-half"` (brow row, blank row, then `"half"`'s rows 1-7 with the lid row replaced by `"   _..----'''''''''"`); both 37 wide.
  - `Scene` gains `overlay_colour: str = ""` (empty = same as `colour`). `overlay` may contain `"\n"`: each line goes on the next overlay row, starting at `overlay_row`.
  - `render.BIG_BANG = " ## \n ## \n () "` (3 rows).
  - `app`: overlay rows (0-2) drawn with `attrs[scene.overlay_colour or scene.colour]`, eye rows with `attrs[scene.colour]`.
  - `animator`: `mode()` returns `"down"` (no status for 15 s, or Telegram down while resting), `"guarding"`, `"asleep"`, `"awake"`. While guarding: stern look, pupils sweep `gx` -0.7..0.7 over about 8 s, blinks every 6-12 s (stern-half), never asleep. Telegram down while guarding: same, plus `overlay=BIG_BANG`, `overlay_colour="error"`, `overlay_x=0.5`, `overlay_row=0`. `guard` event: brow drops (half, then stern over about 0.8 s). `rest` event: open + blink. `motion` with `burst=True`: snap to `(x*2-1, y*2-1)` then flash (photo flash), then look there; `burst=False`: ease pupils to that point; 3 s without motion events: back to the sweep. `grid` event plays the `/photo` reaction; `ignore` event plays a single blink. Events are dropped only in the `"down"` mode. Reactions return to stern while guarding.

- [ ] **Step 1: Write the failing tests**

```python
# shapes/render
@pytest.mark.parametrize("name", ["stern", "stern-half"])
def test_stern_shapes_37_wide(name): assert {len(r) for r in full_shape(name)} == {37}
def test_multiline_overlay():
    lines = render_scene(Scene(overlay=BIG_BANG, overlay_x=0.5))
    assert "##" in lines[0] and "##" in lines[1] and "()" in lines[2]

# animator (helpers make(), run() as in the existing file; status(t, ok=True, guarding=False))
def test_guarding_shows_stern():               # Status(True, guarding=True) -> scene shape in {"stern", "stern-half"}
def test_guarding_never_sleeps():              # guarding statuses until 700 s -> mode(700) == "guarding"
def test_guarding_sweeps():                    # set of rounded gx over 0..10 s has values < -0.4 and > 0.4
def test_telegram_down_while_guarding_shows_big_bang():  # Status(False, guarding=True) -> mode "guarding", overlay == BIG_BANG, overlay_colour "error", shape stern*
def test_telegram_down_while_resting_is_x():   # Status(False, guarding=False) -> mode "down", scene == Scene(shape="x", colour="error")
def test_no_status_while_guarding_is_x():      # no status for 16 s -> "down"
def test_motion_burst_flashes_and_looks():     # Event("motion", x=0.9, y=0.5, burst=True) -> a flash scene, then scenes with gx > 0.5
def test_motion_follow_moves_pupils():         # Event("motion", x=0.1, y=0.5) -> within 1 s a scene with gx < -0.5
def test_back_to_sweep_after_motion_stops():   # 4 s after the last motion event, gx sweeps again (values on both sides)
def test_events_still_play_with_big_bang():    # telegram down + guarding, Event("help") -> a happy scene appears
def test_rest_event_relaxes():                 # guarding then Status(guarding=False) + Event("rest") -> shape "open" within 2 s

# app
def test_overlay_colour_role_used(): # pure helper row_attr(row, scene, attrs) returns attrs["error"] for row 0 with overlay_colour "error", attrs["normal"] for row 5
```

Write each commented test as real code with the assertions in its comment. Add `row_attr(row: int, scene: Scene, attrs: dict[str, int]) -> int` to `app.py` for that test.

- [ ] **Step 2: Run to verify they fail.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run tests and lint; check the stern frames by printing them.** Expected: all PASS.
- [ ] **Step 5: Commit** `feat(eyes): stern guarding look that watches where motion happens`

---

### Task 11: Docs, deploy and room test with the owner

**Files:**
- Modify: `README.md`, `docs/design/specs/2026-12-14-guard-mode-design.md` (results)

- [ ] **Step 1: README:** commands table (all new commands and replies), a **Guard mode** section (how detection works, burst and quiet period, start delay, `/grid` and `/ignore` with an example, the three settings, guard mode after restarts, back-online and recovery messages, eyes while guarding including the red `!`), troubleshooting (false alarms: raise `WATCHDOG_GUARD_SENSITIVITY` to low or ignore cells; no alerts: check guard mode with `/guard`, logs), repo layout rows for the new modules.
- [ ] **Step 2: Lint and test.** Run: `.venv/bin/pytest -q && .venv/bin/ruff check . && for f in scripts/*.sh; do bash -n "$f"; done` Expected: all PASS.
- [ ] **Step 3: Deploy.** Run: `scripts/deploy.sh` Expected: `Service: active`, `Eyes: restarted`, and a back-online message on the owner's phone.
- [ ] **Step 4: Room test with the owner** (spec "Open checks" 1-6): walk in by day and with lights off (burst within about 2 s, album of 3), lamp on/off (no burst), keep moving (no second burst until a minute of stillness), `/grid`, `/ignore 1-8` round trip (check `ls -l` mode 600 and that other lines are unchanged with `grep -c '' ~/.config/mamaev-watchdog/watchdog.env` before and after), CPU with `top` while guarding (under 15%), deploy while guarding (back-online says guard mode is on), stern eyes and following on the screen. Tune thresholds if needed, keeping tests green.
- [ ] **Step 5: Record results in the spec and commit**

```bash
git add README.md docs/design/specs/2026-12-14-guard-mode-design.md src tests
git commit -m "docs: document guard mode and record the room test"
```
