# Tamper Alert Implementation Plan

**Goal:** While guarding, alert the owner on Telegram when the camera can't see the room for 10 s, and again when it can see for 5 s.

**Architecture:** A new pure-numpy `SceneWatch` (`tamper.py`) judges each guard frame as blind (flat picture, or unlike a RAM-only edge map of the room) and turns that into "blind" and "sees" changes with timers. `guard_loop` runs it after the motion check and sends the alerts with a photo through callbacks from `bot.py`. The blind state reaches the eyes in the status message, and the eyes dart around under a big "?".

**Tech Stack:** Python 3.11+, numpy, python-telegram-bot 22, pytest + pytest-asyncio, ruff.

**Spec:** `docs/design/specs/2026-12-15-tamper-alert-design.md`

## Global Constraints

- Thresholds are constants, not settings: flat below detail **1.2**; scene lost below similarity **0.5**; map refresh at similarity **0.8** or more, no motion for **60 s**, at most once per **60 s**; blind for **10 s** alerts; seeing for **5 s** after an alert sends "can see again".
- Detail = mean absolute neighbour difference over both axes of the 160x120 frame (int16 maths), averaged. Edge map = 40x30 block means (4x4 blocks), then `|diff x|[:-1,:] + |diff y|[:,:-1]` (shape 29x39). Similarity = normalised cross-correlation of two edge maps over the watched mask; 0.0 when either side has no variance.
- The scene map lives in RAM only. No new SD card writes, no new files on the Pi.
- Messages go only to the owner's private chat, with the watchdog name. Exact captions:
  - `{name}: can't see the room, something is blocking the view or blinding the camera, {time}`
  - `{name}: can see the room again, {time}`
  - `{time}` uses the motion caption format `%d %b %Y %H:%M:%S`.
- `/guard` while guarding replies exactly `Already guarding. Took a new picture of the room.` (plus any existing ignore-cells warning).
- No personal names anywhere. Conventional Commits, lowercase, no signatures. Australian English, straight quotes, hyphens.
- Never import `picamera2` at module level. Tests run on a Mac with fakes.
- Test and lint: `.venv/bin/pytest -q` and `.venv/bin/ruff check . && .venv/bin/ruff format --check .`. Check pytest's own exit code (redirect output to a file, don't pipe).

## Review Focus

1. Guard resumes after a restart with the lens already covered: flat frames must never become the map, and the alert must still fire after 10 s. (Task 1 test `test_flat_frames_never_become_the_map`.)
2. A TV or window in ignored cells changes completely: it must not count as scene lost. (Task 1 test `test_ignored_cells_dont_count`.)
3. All 12 cells ignored: only the flat check runs, no NaN or division by zero. (Task 1 test `test_all_cells_ignored_uses_flat_only`.)
4. The alert photo capture fails with an ordinary error: the caption still goes out as text, and the guard loop keeps running. (Task 2 test `test_blind_alert_without_photo_sends_text`.)
5. `/rest` while blind: no more tamper messages, and the next `/guard` starts clean (no stale "alerted" state, eyes not blind). (Task 3 test `test_rest_while_blind_starts_clean_next_time`.)

---

### Task 1: SceneWatch (pure numpy)

**Files:**
- Create: `src/mamaev_watchdog/tamper.py`
- Test: `tests/test_tamper.py`

**Interfaces:**
- Consumes: `cells.GRID_COLUMNS`, `cells.GRID_ROWS`, `motion.cell_map(height, width)`.
- Produces:
  - Constants `FLAT_DETAIL = 1.2`, `LOST_SIMILARITY = 0.5`, `MATCH_SIMILARITY = 0.8`, `BLIND_AFTER_S = 10.0`, `CLEAR_AFTER_S = 5.0`, `REFRESH_EVERY_S = 60.0`, `STILL_FOR_REFRESH_S = 60.0`.
  - `detail(frame: np.ndarray) -> float`
  - `edge_map(frame: np.ndarray) -> np.ndarray` (float32, 29x39 for a 120x160 frame)
  - `similarity(a: np.ndarray, b: np.ndarray, mask: np.ndarray) -> float`
  - `@dataclass(frozen=True) class TamperResult: change: str  # "none", "blind" or "sees"; blind: bool; detail: float; similarity: float | None`
  - `class SceneWatch(ignored: frozenset[int] = frozenset())` with `set_ignored(ignored) -> None`, `reset() -> None` (drops map, timers and alerted state), `check(frame, now: float, last_motion: float | None) -> TamperResult`, and read-only property `alerted -> bool` (True from a "blind" change until the matching "sees" change).

Test fixtures (in the test file, verified to give these numbers):

```python
def room() -> np.ndarray:  # detail about 3.0
    y, x = np.indices((120, 160))
    f = 60 + x * 0.5 + ((x // 20 + y // 24) % 2) * 70
    f[30:70, 100:130] = 220
    return f.clip(0, 255).astype(np.uint8)

def night() -> np.ndarray:  # same scene, darker: detail about 1.8, similarity about 1.0
    return (room() * 0.6 + 40).astype(np.uint8)

def other() -> np.ndarray:  # a different detailed view: similarity about 0.0
    y, x = np.indices((120, 160))
    return (80 + ((x // 7) % 2) * 60 + ((y // 9) % 2) * 50).astype(np.uint8)

HAND = np.full((120, 160), 200, np.uint8)  # flat
```

Helper: `feed(watch, frame, start, seconds, step=0.5, last_motion=None) -> list[TamperResult]` calls `check` every `step` seconds.

- [ ] **Step 1: Write the failing tests**

```python
def test_detail_of_flat_and_room():
    assert detail(HAND) == 0.0
    assert detail(room()) > 2.5

def test_similarity_same_scene_at_night_is_high():
    mask = np.ones((29, 39), bool)
    assert similarity(edge_map(room()), edge_map(night()), mask) > 0.95

def test_similarity_other_view_is_low():
    mask = np.ones((29, 39), bool)
    assert similarity(edge_map(room()), edge_map(other()), mask) < 0.2

def test_similarity_without_variance_is_zero():
    mask = np.ones((29, 39), bool)
    assert similarity(edge_map(HAND), edge_map(room()), mask) == 0.0

def test_normal_room_never_alerts():
    w = SceneWatch()
    results = feed(w, room(), 0, 60) + feed(w, night(), 60, 60)
    assert all(r.change == "none" and not r.blind for r in results)

def test_covered_for_10s_alerts_once():
    w = SceneWatch()
    feed(w, room(), 0, 5)
    results = feed(w, HAND, 5, 30)
    assert [r.change for r in results].count("blind") == 1
    first = next(i for i, r in enumerate(results) if r.change == "blind")
    assert first * 0.5 >= 10.0 and first * 0.5 < 10.6
    assert w.alerted

def test_short_cover_sends_nothing():
    w = SceneWatch()
    feed(w, room(), 0, 5)
    results = feed(w, HAND, 5, 9.5) + feed(w, room(), 14.5, 30)
    assert all(r.change == "none" for r in results)

def test_sees_again_after_5s():
    w = SceneWatch()
    feed(w, room(), 0, 5)
    feed(w, HAND, 5, 15)
    results = feed(w, room(), 20, 10)
    changes = [r.change for r in results]
    assert changes.count("sees") == 1
    assert changes.index("sees") * 0.5 >= 5.0
    assert not w.alerted

def test_other_view_counts_as_blind():
    w = SceneWatch()
    feed(w, room(), 0, 5)
    assert "blind" in [r.change for r in feed(w, other(), 5, 15)]

def test_flat_frames_never_become_the_map():
    w = SceneWatch()
    results = feed(w, HAND, 0, 15)  # resumed with the lens covered
    assert "blind" in [r.change for r in results]

def test_ignored_cells_dont_count():
    w = SceneWatch(ignored=frozenset({3, 4, 7, 8}))  # right half, rows 1-2
    feed(w, room(), 0, 5)
    tv = room()
    yy, xx = np.indices((80, 80))
    tv[0:80, 80:160] = (((xx // 8 + yy // 8) % 2) * 255).astype(np.uint8)  # scene 0.20 unmasked, 0.95 masked
    assert all(r.change == "none" for r in feed(w, tv, 5, 30))

def test_all_cells_ignored_uses_flat_only():
    w = SceneWatch(ignored=frozenset(range(1, 13)))
    feed(w, room(), 0, 5)
    assert all(r.change == "none" for r in feed(w, other(), 5, 30))
    assert "blind" in [r.change for r in feed(w, HAND, 35, 15)]

def test_map_follows_slow_change_only_without_motion():
    w = SceneWatch()
    feed(w, room(), 0, 70)
    moved = room()
    moved[80:110, 10:40] = 230  # a chair moved: still a good match
    feed(w, moved, 70, 70)  # refreshes the map (no motion)
    assert w.check(moved, 140, None).similarity > 0.99

def test_map_not_refreshed_during_motion():
    w = SceneWatch()
    feed(w, room(), 0, 70)
    moved = room()
    moved[80:110, 10:40] = 230
    for i in range(140):  # 70 s with motion on every check
        t = 70 + i * 0.5
        w.check(moved, t, t)
    assert w.check(moved, 140.5, 140.5).similarity < 0.99

def test_reset_clears_alert_and_map():
    w = SceneWatch()
    feed(w, room(), 0, 5)
    feed(w, other(), 5, 15)
    w.reset()
    assert not w.alerted
    assert all(r.change == "none" for r in feed(w, other(), 20, 30))
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest -q tests/test_tamper.py > /tmp/t1.log 2>&1; echo $?; tail -3 /tmp/t1.log`
Expected: non-zero exit, `ModuleNotFoundError: No module named 'mamaev_watchdog.tamper'`.

- [ ] **Step 3: Implement `tamper.py`**

Per frame in `check`: compute `detail`; `flat = detail < FLAT_DETAIL`. If there's no map and the frame isn't flat, take its edge map as the map (similarity 1.0). `lost = map exists and mask has any watched cell and similarity < LOST_SIMILARITY`. `bad = flat or lost`. Track `bad_since` / `good_since` (reset the other on each flip). Not alerted and bad for `>= BLIND_AFTER_S` gives change "blind". Alerted and good for `>= CLEAR_AFTER_S` gives change "sees". Refresh the map from the current frame when not bad, similarity `>= MATCH_SIMILARITY`, `last_motion is None or now - last_motion >= STILL_FOR_REFRESH_S`, and `now - map_taken_at >= REFRESH_EVERY_S`. The watched mask for the 29x39 edge map comes from `cell_map(30, 40)[:-1, :-1]` with ignored cells removed; cache it per ignored set like `MotionDetector._watched_mask`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/pytest -q tests/test_tamper.py > /tmp/t1.log 2>&1; echo $?; tail -3 /tmp/t1.log`
Expected: exit 0, all passed.

- [ ] **Step 5: Commit**

```bash
git add src/mamaev_watchdog/tamper.py tests/test_tamper.py
git commit -m "feat(guard): add a scene watch that spots a blocked camera"
```

---

### Task 2: Tamper alerts in the guard loop

**Files:**
- Modify: `src/mamaev_watchdog/guard.py`
- Test: `tests/test_guard_loop.py`

**Interfaces:**
- Consumes: `SceneWatch`, `TamperResult` from Task 1.
- Produces:
  - `GuardContext` gains fields (all with defaults so existing tests keep working): `watch: SceneWatch = field(default_factory=SceneWatch)`, `send_tamper: Callable[[str, Photo | None], Awaitable[bool]] | None = None` (kind is `"blind"` or `"sees"`; returns True if sent), `on_blind_change: Callable[[bool], None] = lambda blind: None`, `missed_blind: int = 0`, `blind_unsent: bool = False`.
  - `async def retry_blind_alert(ctx: GuardContext) -> None` for the bot's Telegram-back path.

Behaviour:
- The tamper check runs only when `now >= ctx.logic.active_from` and the frame's action isn't a burst. It passes `ctx.logic.last_motion`.
- On a change, call `ctx.on_blind_change(change == "blind")`, then take one photo with the same `call(ctx.camera.capture)` path as bursts. A `TimeoutError` is still a freeze. Any other exception means `photo = None` (logged).
- "blind": `sent = await ctx.send_tamper("blind", photo)`; if not sent, `ctx.blind_unsent = True`.
- "sees": if `ctx.blind_unsent`, then `ctx.missed_blind += 1`, `ctx.blind_unsent = False`, and nothing is sent. Otherwise send "sees" (a failure is dropped).
- Logs: one info line on "blind" with the detail and similarity numbers (`Camera can't see the room (detail 0.4, scene 0.12)`), one on "sees" (`Camera can see the room again`).
- `retry_blind_alert`: does nothing unless `ctx.blind_unsent and ctx.watch.alerted`. Otherwise takes a photo (timeout `CAMERA_TIMEOUT_S`; any failure, including a timeout, means `None` and no freeze handling), sends "blind", and clears `blind_unsent` on success.

- [ ] **Step 1: Write the failing tests** (reuse `FakeManager`, `FakeTime`, `FakeSender`; add a `FakeTamper` recorder whose `send(kind, photo)` returns a configurable bool and records calls)

```python
HAND = np.full((120, 160), 200, np.uint8)
# ROOM: reuse the detailed room() pattern from tests/test_tamper.py (copy the helper).

async def test_covered_camera_sends_one_blind_alert_with_photo():
    # 10 s start delay at 0.5 s steps (20 frames of ROOM), then 30 s of HAND
    # expect: exactly one send_tamper("blind", PHOTO); on_blind_change called with True once

async def test_uncovered_camera_sends_sees_with_photo():
    # ROOM, HAND for 15 s, ROOM for 10 s -> calls == [("blind", PHOTO), ("sees", PHOTO)]

async def test_tamper_check_waits_for_start_delay():
    # HAND from the very first frame: the blind alert comes at >= 10 s (start delay) + 10 s, not before

async def test_blind_alert_without_photo_sends_text():
    # FakeManager.capture raises RuntimeError -> send_tamper("blind", None) is called, loop keeps running

async def test_unsent_blind_then_sees_counts_missed_and_sends_nothing():
    # send_tamper returns False for "blind" -> blind_unsent True; after ROOM returns: missed_blind == 1,
    # blind_unsent False, no "sees" call

async def test_retry_blind_alert_sends_when_still_blind():
    # ctx with watch alerted (feed HAND past 10 s) and blind_unsent True -> retry sends ("blind", PHOTO), clears flag

async def test_blind_and_sees_are_logged(caplog):
    # covered then uncovered -> one INFO record containing "can't see the room" and one containing "can see the room again"

async def test_retry_blind_alert_does_nothing_when_sent_or_clear():
    # blind_unsent False -> no call; watch not alerted -> no call
```

Write each test body in the style of the existing guard loop tests (`FakeTime(limit=N)`, run `guard_loop` until `CancelledError`, then assert on the recorder).

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest -q tests/test_guard_loop.py > /tmp/t2.log 2>&1; echo $?; tail -5 /tmp/t2.log`
Expected: non-zero exit, `GuardContext` has no `watch` / `send_tamper` and there's no `retry_blind_alert`.

- [ ] **Step 3: Implement the guard loop changes in `guard.py`**

- [ ] **Step 4: Run the whole suite**

Run: `.venv/bin/pytest -q > /tmp/t2.log 2>&1; echo $?; tail -3 /tmp/t2.log`
Expected: exit 0, all passed (the old guard loop tests run with the defaults).

- [ ] **Step 5: Commit**

```bash
git add src/mamaev_watchdog/guard.py tests/test_guard_loop.py
git commit -m "feat(guard): alert when the camera is blocked and when it sees again"
```

---

### Task 3: Bot wiring, messages, missed counts and status

**Files:**
- Modify: `src/mamaev_watchdog/bot.py`, `src/mamaev_watchdog/online.py`, `src/mamaev_watchdog/link.py`, `src/mamaev_watchdog/health.py`
- Test: `tests/test_guard_commands.py`, `tests/test_online.py`, `tests/test_link.py`, `tests/test_health.py`, `tests/test_bot.py` (wherever `on_probe_ok` / `on_recovered` are already tested)

**Interfaces:**
- Consumes: Task 2's `GuardContext` fields and `retry_blind_alert`; Task 1's `SceneWatch`.
- Produces:
  - `link.Status` gains `blind: bool = False`. `encode` adds `"blind": true` only when it's True. `decode` reads an optional `"blind"` that must be a bool (default False), otherwise the message is rejected like a bad `guarding`.
  - `health.heartbeat` gains `blind: Callable[[], bool] = lambda: False`, passed into every `Status`.
  - `online.recovery_message(minutes, guarding, missed_motion, name=DEFAULT_NAME, missed_blind: int = 0)` adds ` The camera was blocked {times} while offline.` after the motion sentence (`1 time` / `N times`).
  - `bot.BLIND_CAPTION`, `bot.SEES_CAPTION` (the exact captions from Global Constraints), `bot.GUARD_RETAKE_TEXT = "Already guarding. Took a new picture of the room."`, `bot.MISSED_BLIND_TEXT = "The camera was blocked {times} while {name} couldn't reach Telegram."`
  - `bot._send_status(bot_data, lux: float | None = None) -> None` replaces the body of `_send_light`: it sends `Status(telegram_ok, guarding, light=lux, blind=<current blind>)` at once. Current blind = guarding and `bot_data["watch"].alerted`.

Wiring:
- `bot_data["watch"] = SceneWatch(...)` is created next to `bot_data["detector"]` (`bot.py:583`) and in the test `context` fixture. Every `bot_data["detector"].set_ignored(cells)` call (`bot.py:199`, `bot.py:317`) also calls `bot_data["watch"].set_ignored(cells)`.
- `start_guarding`: `bot_data["watch"].reset()`. Pass `watch`, `send_tamper` (photo with caption via `send_photo`, or `send_message` with the caption when `photo is None`; True on success, False on `TelegramError`), and `on_blind_change=lambda blind: _send_status(bot_data)` to `GuardContext`. Carry over `missed_blind` from the previous context like `missed_motion`.
- `stop_guarding`: after the task is cancelled, `bot_data["watch"].reset()` and `_send_status(bot_data)`, so the eyes stop showing blind.
- `guard_command` while guarding: `watch.reset()`, `ctx.blind_unsent = False`, `_send_status(bot_data)`, reply `GUARD_RETAKE_TEXT + warning`.
- `on_recovered`: also passes and clears `ctx.missed_blind`. It's still announced when `missed_blind > 0`, even for a short outage, like `missed_motion`.
- `on_probe_ok`: first `await retry_blind_alert(ctx)` when there's a ctx. Then build the missed notice from motion and blind: each non-zero count adds its sentence, joined with a space, and both counts reset.
- `_post_init`: pass `blind=lambda: app.bot_data["state"].guarding and app.bot_data["watch"].alerted` to `heartbeat`.

- [ ] **Step 1: Write the failing tests**

```python
# test_link.py
def test_status_blind_round_trip():
    assert decode(encode(Status(True, guarding=True, blind=True))) == Status(True, guarding=True, blind=True)

def test_status_without_blind_decodes_false():
    assert decode(b'{"type":"status","telegram":"ok","guarding":true}').blind is False

def test_status_bad_blind_rejected():
    assert decode(b'{"type":"status","telegram":"ok","blind":"yes"}') is None

# test_health.py: a heartbeat with blind=lambda: True sends Status(..., blind=True)

# test_online.py
def test_recovery_mentions_blocked_camera():
    text = recovery_message(5, True, 0, name="Rex", missed_blind=1)
    assert "The camera was blocked 1 time while offline." in text

def test_recovery_without_blocked_camera_says_nothing_about_it():
    assert "blocked" not in recovery_message(5, True, 2, name="Rex")

# test_guard_commands.py
async def test_guard_twice_retakes_the_room_picture(context):
    # start guarding, mark context.bot_data["watch"] alerted (feed it HAND past 10 s),
    # second /guard -> reply == GUARD_RETAKE_TEXT, watch.alerted False, eyes got Status(blind=False)

async def test_blind_alert_caption_and_photo(context):
    # call ctx.send_tamper("blind", PHOTO) -> bot.send_photo to the owner with
    # caption "Watchdog: can't see the room, something is blocking the view or blinding the camera, 14 Dec 2026 21:03:05"
    # (use the fixture's name; DEFAULT_NAME if unset)

async def test_tamper_without_photo_sends_text(context):
    # ctx.send_tamper("sees", None) -> send_message with the SEES caption, time from datetime.now()

async def test_rest_while_blind_starts_clean_next_time(context):
    # guard, watch alerted, /rest -> watch.alerted False and eyes got Status(blind=False);
    # /guard again -> new ctx.blind_unsent False, missed_blind carried (not reset)

async def test_ignore_updates_the_scene_watch_too(context):
    # /ignore 1-2 -> context.bot_data["watch"].ignored == frozenset({1, 2})

# test_bot.py (or wherever on_probe_ok / on_recovered are tested)
async def test_probe_ok_retries_unsent_blind_alert(...):
    # ctx.blind_unsent True and watch alerted -> one blind photo sent, flag cleared

async def test_missed_notice_mentions_motion_and_blocked_camera(...):
    # ctx.missed_motion 1, ctx.missed_blind 2 -> one notice with both sentences, both counts 0

async def test_short_outage_with_missed_blind_is_announced(...):
    # offline 20 s, missed_blind 1 -> recovery message sent and mentions "blocked 1 time"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest -q > /tmp/t3.log 2>&1; echo $?; tail -15 /tmp/t3.log`
Expected: non-zero exit, failures only in the new tests (`Status` has no `blind`, `recovery_message` has no `missed_blind`, and so on).

- [ ] **Step 3: Implement the changes in `link.py`, `health.py`, `online.py` and `bot.py`**

- [ ] **Step 4: Run the whole suite**

Run: `.venv/bin/pytest -q > /tmp/t3.log 2>&1; echo $?; tail -3 /tmp/t3.log`
Expected: exit 0, all passed.

- [ ] **Step 5: Commit**

```bash
git add src/mamaev_watchdog tests
git commit -m "feat(bot): send tamper alerts and tell the eyes when the camera is blind"
```

---

### Task 4: Eyes search under a "?" while blind

**Files:**
- Modify: `src/mamaev_watchdog/eyes/animator.py`, `src/mamaev_watchdog/eyes/render.py`
- Test: `tests/test_animator.py`

**Interfaces:**
- Consumes: `Status.blind` from Task 3.
- Produces: `render.BIG_QUESTION`, a 3-row "?" in the style of `BIG_BANG`. `Animator.blind: bool`, set from every `Status` and cleared by the `rest` event.

Behaviour: in `_scene`'s guarding branch, `guarding and blind` uses a new `_blind_search(now)` instead of `_guard_idle`: a stern (angry) look whose gaze jumps to a new random point every `SEARCH_DART_S = 0.6` s (gx in -0.9..0.9, gy in -0.8..0.8, from `self.rng`), with `overlay=BIG_QUESTION`, `overlay_x=0.5`, `overlay_row=0` and the default overlay colour. The existing `BIG_BANG` override in `scene()` stays after it, so no Telegram wins. Queued events (motion bursts, command reactions) still play first, as today.

- [ ] **Step 1: Write the failing tests**

```python
def test_blind_guarding_shows_question_and_darts():
    a = make_animator()  # existing helper with a seeded rng
    a.handle(Status(True, guarding=True, blind=True), 0.0)
    s1 = a.scene(1.0); s2 = a.scene(1.7)
    assert s1.overlay == BIG_QUESTION and s1.shape == "angry"
    assert (s1.gx, s1.gy) != (s2.gx, s2.gy)

def test_blind_gaze_moves_vertically_too():
    a = make_animator()
    a.handle(Status(True, guarding=True, blind=True), 0.0)
    gys = {round(a.scene(t * 0.6 + 0.1).gy, 2) for t in range(20)}
    assert len(gys) > 3

def test_no_telegram_bang_beats_question():
    a = make_animator()
    a.handle(Status(False, guarding=True, blind=True), 0.0)
    assert a.scene(1.0).overlay == BIG_BANG

def test_blind_ignored_when_resting():
    a = make_animator()
    a.handle(Status(True, guarding=False, blind=True), 0.0)
    assert a.scene(1.0).overlay != BIG_QUESTION

def test_seeing_again_returns_to_sweep():
    a = make_animator()
    a.handle(Status(True, guarding=True, blind=True), 0.0)
    a.handle(Status(True, guarding=True, blind=False), 2.0)
    assert a.scene(3.0).overlay is None
```

Use the real helper names from `tests/test_animator.py`. Settle any queued animation before asserting, as the existing guard-idle tests do.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest -q tests/test_animator.py > /tmp/t4.log 2>&1; echo $?; tail -5 /tmp/t4.log`
Expected: non-zero exit, `ImportError` for `BIG_QUESTION`.

- [ ] **Step 3: Implement `BIG_QUESTION` and `_blind_search`**

- [ ] **Step 4: Run the whole suite**

Run: `.venv/bin/pytest -q > /tmp/t4.log 2>&1; echo $?; tail -3 /tmp/t4.log`
Expected: exit 0, all passed.

- [ ] **Step 5: Commit**

```bash
git add src/mamaev_watchdog/eyes tests/test_animator.py
git commit -m "feat(eyes): search under a big question mark while the camera is blind"
```

---

### Task 5: Docs and lint

**Files:**
- Modify: `README.md` (guard mode section, `/guard` description, troubleshooting table), `AGENTS.md` (only if a rule changes: it doesn't, so leave it unless a line is now wrong)

- [ ] **Step 1: Update `README.md`**

Add a short "Tamper alert" part to the guard mode section. It covers: what triggers it (covered, blinded, turned camera, someone lingering close for 10 s), the two messages, no repeats, `/guard` while guarding takes a new picture of the room, behaviour while offline, and the eyes' "?" look. Update the `/guard` line in the commands list. Add a troubleshooting row: "'can't see the room' after moving the camera on purpose" with the fix "send `/guard` to take a new picture of the room".

- [ ] **Step 2: Lint and full suite**

Run: `.venv/bin/ruff check . && .venv/bin/ruff format --check . ; .venv/bin/pytest -q > /tmp/t5.log 2>&1; echo $?; tail -3 /tmp/t5.log`
Expected: ruff "All checks passed!" and "already formatted"; pytest exit 0.

- [ ] **Step 3: Commit**

```bash
git add README.md
git commit -m "docs: describe the tamper alert"
```

- [ ] **Step 4: Deploy and check on the Pi (with the owner)**

Run `scripts/deploy.sh`. The owner sends `/guard`, leaves the camera for 20 s, covers the lens for 15 s, then uncovers it. Expected: one "can't see the room" photo, one "can see the room again" photo, and the "?" eyes while covered. Check `journalctl --user-unit mamaev-watchdog` for the blind and sees log lines.
