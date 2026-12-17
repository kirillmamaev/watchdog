# Tamper Blocked-Share Implementation Plan

**Goal:** Fire the tamper alert's "doesn't look like the room" check only when at least `WATCHDOG_TAMPER_BLOCKED_PERCENT` of the watched picture is blocked, after `WATCHDOG_TAMPER_SECONDS`.

**Architecture:** `SceneWatch` (`tamper.py`) stops using one whole-picture edge score. It keeps per-tile details and edges of the room picture (8x6 tiles of 20x20 pixels) and computes a blocked share per frame. Two new config settings feed `SceneWatch(blocked_share=..., blind_after_s=...)` in `bot.py`.

**Tech Stack:** Python 3.11+, numpy, pytest, ruff.

**Spec:** `docs/design/specs/2026-12-15-tamper-share-design.md` (it changes `docs/design/specs/2026-12-15-tamper-alert-design.md`).

## Global Constraints

- `WATCHDOG_TAMPER_BLOCKED_PERCENT`: default `80`, allowed 20 to 100 inclusive. `WATCHDOG_TAMPER_SECONDS`: default `10`, allowed 10 to 600 inclusive. A bad value is a `ConfigError` naming the setting.
- Tiles: 8 columns x 6 rows of 20x20 pixels on the 160x120 frame. Tile (row r, column c) lies in grid cell `(r // 2) * 4 + (c // 2) + 1`, and a tile is watched unless that cell is ignored.
- Tile plain: tile pixel detail below `FLAT_DETAIL` (1.2). Tile edges: the tile's 5x5 block means (4x4 pixel blocks), neighbour differences inside the tile, compared by normalised cross-correlation; blocked below 0.5.
- Blocked share = blocked watched tiles / watched tiles not plain in both the room picture and now. No such tiles: share `None`, and only the flat check counts.
- Lost when share >= blocked_share. Room picture refresh needs share < 0.10, no motion for 60 s, at most once a minute. "Can see again" stays 5 s. The covered-lens (whole-picture flat) check is unchanged.
- No new SD card writes. No personal names. Conventional Commits, lowercase, no signatures. Australian English, straight quotes, hyphens.
- Test and lint: `.venv/bin/pytest -q`, `.venv/bin/ruff check . && .venv/bin/ruff format --check .`. Check pytest's own exit code (redirect to a log).

## Review Focus

1. A room with large bare walls: a hand over the lens must still reach 100%, and a big flat object must count against the detailed part only. (Task 2 `test_hand_blocks_everything_even_with_bare_walls`, `test_flat_object_share_tracks_its_size`.)
2. Day versus night of the same room: 0% blocked, never an alert. (Task 2 `test_normal_room_never_alerts`, kept.)
3. No tile with anything to see (all plain, or all ignored): share `None`, no crash, flat check only. (Task 2 `test_no_informative_tiles_gives_no_share`.)
4. Exactly at the threshold: at or above fires, just below doesn't. (Task 2 `test_threshold_is_inclusive`.)
5. Setting boundaries: 20, 100, 10 and 600 accepted; 19, 101, 9, 601 and junk rejected. (Task 1 tests.)

---

### Task 1: The two settings

**Files:**
- Modify: `src/mamaev_watchdog/config.py`, `deploy/watchdog.env.example`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces: `config.DEFAULT_TAMPER_BLOCKED_PERCENT = 80`, `config.TAMPER_BLOCKED_RANGE = (20, 100)`, `config.DEFAULT_TAMPER_SECONDS = 10`, `config.TAMPER_SECONDS_RANGE = (10, 600)`, and `Config.tamper_blocked_percent: float` and `Config.tamper_seconds: float` with those defaults.

- [ ] **Step 1: Write the failing tests** (in the style of the health-check tests, using `BASE`)

```python
def test_tamper_settings_defaults():
    c = load_config(BASE)
    assert c.tamper_blocked_percent == 80 and c.tamper_seconds == 10

@pytest.mark.parametrize("value", ["20", "100", "65.5"])
def test_tamper_blocked_percent_accepts(value):
    assert load_config({**BASE, "WATCHDOG_TAMPER_BLOCKED_PERCENT": value}).tamper_blocked_percent == float(value)

@pytest.mark.parametrize("bad", ["19", "101", "abc", "nan", "-1"])
def test_tamper_blocked_percent_rejects(bad):
    with pytest.raises(ConfigError, match="WATCHDOG_TAMPER_BLOCKED_PERCENT"):
        load_config({**BASE, "WATCHDOG_TAMPER_BLOCKED_PERCENT": bad})

@pytest.mark.parametrize("value", ["10", "600", "45"])
def test_tamper_seconds_accepts(value): ...

@pytest.mark.parametrize("bad", ["9", "601", "abc", "inf", "0"])
def test_tamper_seconds_rejects(bad): ...
```

- [ ] **Step 2: Run them to verify they fail** (no `tamper_blocked_percent` attribute).
- [ ] **Step 3: Implement it** like `WATCHDOG_HEALTH_CHECK_MINUTES`. In `deploy/watchdog.env.example`, after `WATCHDOG_GUARD_IGNORE_CELLS=`:

```
# Tamper alert: how much of the watched picture must look blocked (20 to 100 percent)
# and for how long (10 to 600 seconds) before "can't see the room" is sent.
WATCHDOG_TAMPER_BLOCKED_PERCENT=80
WATCHDOG_TAMPER_SECONDS=10
```

- [ ] **Step 4: Run them to verify they pass.**
- [ ] **Step 5: Commit**

```bash
git add src/mamaev_watchdog/config.py deploy/watchdog.env.example tests/test_config.py
git commit -m "feat(config): add tamper blocked percent and seconds settings"
```

---

### Task 2: Blocked share in `SceneWatch`

**Files:**
- Modify: `src/mamaev_watchdog/tamper.py`, `src/mamaev_watchdog/guard.py` (the "can't see" log line)
- Test: `tests/test_tamper.py`, `tests/test_guard_commands.py` (two `.similarity` uses)

**Interfaces:**
- Consumes: nothing from Task 1. Defaults match it.
- Produces:
  - `TILE = 20`, `TILE_LOST_SIMILARITY = 0.5`, `REFRESH_BLOCKED_MAX = 0.10`.
  - `tile_details(frame: np.ndarray) -> np.ndarray`: shape (6, 8), the `detail()` measure per tile.
  - `tile_edges(frame: np.ndarray) -> np.ndarray`: shape (6, 8, 25), the per-tile edge values.
  - `SceneWatch(ignored: frozenset[int] = frozenset(), blocked_share: float = 0.8, blind_after_s: float = BLIND_AFTER_S)`.
  - `TamperResult(change, blind, detail, blocked: float | None)`, replacing the `similarity` field. `blocked` is the share, 0..1, or `None` with no room picture or no tiles to count.
- Removes: `edge_map`, `LOST_SIMILARITY`, `MATCH_SIMILARITY`, the whole-picture `_map_plain` and `_watched_detail` fallback, and the edge-cell mask. `similarity()` stays as the per-tile comparison, and `detail()` stays.
- Keeps unchanged: `reset(not_before)`, `restart_timers()`, `set_ignored` (including the retake-after-blind rule), the map-taking conditions (not flat, after `not_before`, no motion for 3 s), and the 5 s "sees".

The room picture is stored as `(tile_details, tile_edges)` of the frame it was taken from.

- [ ] **Step 1: Update the existing tests and add the new ones**
  - Replace `.similarity` assertions with `.blocked`:
    - `similarity > 0.99` (or `> 0.95`) after a map or a refresh becomes `blocked == 0.0`;
    - `similarity is None` becomes `blocked is None`;
    - `test_map_not_refreshed_during_motion`'s `< 0.99` becomes `blocked > 0.0`.
  - Delete `test_similarity_same_scene_at_night_is_high`, `test_similarity_other_view_is_low` and `test_similarity_without_variance_is_zero` (they test `edge_map`). Replace them with:

```python
def test_tile_details_shape_and_flat():
    assert tile_details(HAND).shape == (6, 8) and tile_details(HAND).max() == 0.0

def test_tile_edges_shape():
    assert tile_edges(room()).shape == (6, 8, 25)
```

  - Change the moved chair in `test_map_follows_slow_change_only_without_motion` and `test_map_not_refreshed_during_motion` to `moved[80:100, 20:40] = 230` (one tile, under the 10% refresh limit). Ruling: the old 30x30 chair spans four tiles, about 13% of the tiles that have something to see.
  - New tests (`watch_share(w, frame, t)` is `w.check(frame, t, None).blocked`):

```python
def test_hand_blocks_everything_even_with_bare_walls():
    w = SceneWatch(); feed(w, room(), 0, 5)  # room() has 17 plain tiles
    assert w.check(HAND, 5, None).blocked == 1.0

@pytest.mark.parametrize("width, low, high", [(40, 0.2, 0.32), (100, 0.58, 0.72), (150, 0.82, 0.94)])
def test_flat_object_share_tracks_its_size(width, low, high):
    w = SceneWatch(); feed(w, room(), 0, 5)
    f = room(); f[:, 0:width] = 150
    assert low <= w.check(f, 5, None).blocked <= high

def test_person_filling_a_third_does_not_alert():
    w = SceneWatch(); feed(w, room(), 0, 5)
    person = room(); person[20:120, 40:110] = 150
    assert all(r.change == "none" for r in feed(w, person, 5, 30))

def test_other_view_counts_as_blind(): ...  # kept: other() is about 88% blocked

def test_threshold_is_inclusive():
    # see the note below

def test_no_informative_tiles_gives_no_share():
    y, x = np.indices((120, 160))
    tiles = np.where(((x // 20) + (y // 20)) % 2 == 0, 100, 200).astype(np.uint8)  # 48 plain tiles, whole-picture detail 4.3
    w = SceneWatch()
    results = feed(w, tiles, 0, 30)
    assert all(r.blocked is None and r.change == "none" for r in results)

def test_blind_after_seconds_setting():
    w = SceneWatch(blind_after_s=30.0); feed(w, room(), 0, 5)
    results = feed(w, HAND, 5, 40)
    first = next(i for i, r in enumerate(results) if r.change == "blind")
    assert 30.0 <= first * 0.5 < 30.6

def test_blocked_share_setting():
    w = SceneWatch(blocked_share=0.25); feed(w, room(), 0, 5)
    person = room(); person[20:120, 40:110] = 150  # about 44%
    assert "blind" in [r.change for r in feed(w, person, 5, 15)]
```

    For `test_threshold_is_inclusive`, build a frame by flattening chosen whole tiles of `room()` to 150, read its share `s` from one `check`, then assert that `SceneWatch(blocked_share=s)` goes blind on it within 15 s and `SceneWatch(blocked_share=s + 0.01)` doesn't.

- [ ] **Step 2: Run them to verify they fail**: `ImportError` for `tile_details`, then assertion failures on `.blocked`.
- [ ] **Step 3: Implement it in `tamper.py`.** Add a debug log per check: `Tamper check: detail %.1f, blocked %s`. Update the guard log line in `guard.py` to `Camera can't see the room (detail %.1f, %s blocked)`, with `blocked` as a percentage, or `unknown`.
- [ ] **Step 4: Run the whole suite** (exit 0).
- [ ] **Step 5: Commit**

```bash
git add src/mamaev_watchdog/tamper.py src/mamaev_watchdog/guard.py tests/test_tamper.py tests/test_guard_commands.py
git commit -m "feat(guard): trigger the tamper alert on the blocked share of the picture"
```

---

### Task 3: Wire the settings, docs, deploy and Pi check

**Files:**
- Modify: `src/mamaev_watchdog/bot.py:769`, `README.md`
- Test: `tests/test_bot.py`

**Interfaces:**
- Consumes: Task 1 `Config` fields, Task 2 `SceneWatch` parameters.

- [ ] **Step 1: Write the failing test**

```python
def test_build_application_passes_tamper_settings():
    config = Config(bot_token="123:abc", allowed_user_id=OWNER, tamper_blocked_percent=60, tamper_seconds=30)
    watch = build_application(config, FakeCamera()).bot_data["watch"]
    assert watch.blocked_share == 0.6 and watch.blind_after_s == 30
```

- [ ] **Step 2: Run it to verify it fails.**
- [ ] **Step 3: Implement it.** `SceneWatch(blocked_share=config.tamper_blocked_percent / 100, blind_after_s=config.tamper_seconds)`. In `README.md`'s tamper section:
  - say "doesn't look like the room" means at least `WATCHDOG_TAMPER_BLOCKED_PERCENT` (default 80%) of the watched picture, measured in 48 tiles;
  - say someone standing a few metres away no longer triggers it;
  - change "after 10 seconds" to "after `WATCHDOG_TAMPER_SECONDS` (default 10)";
  - add a settings table with both settings, their ranges and "restart the service after changing".
- [ ] **Step 4: Lint and the whole suite** (exit 0).
- [ ] **Step 5: Commit**

```bash
git add src/mamaev_watchdog/bot.py tests/test_bot.py README.md
git commit -m "feat(bot): use the tamper settings and document them"
```

- [ ] **Step 6: Deploy and validate on the Pi (with the owner)**
  - Run `scripts/deploy.sh`. The owner sends `/guard` and waits 20 s.
  - The owner then: stands 1 m away for 15 s; stands right at the camera filling most of the view for 15 s; covers half the lens for 15 s; covers it fully for 15 s.
  - Expected: no alert for 1 m away or half the lens; an alert only when about 80% or more is blocked (full cover always).
  - Read the blocked share from the debug log lines: the owner sets `WATCHDOG_LOG_LEVEL=DEBUG` in the settings file for the test, then back. Agents never edit that file, because it holds the token.
  - Tune the tile thresholds if they misjudge, and append the findings to the spec.
