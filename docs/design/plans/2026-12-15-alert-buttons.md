# Alert Buttons Implementation Plan

**Goal:** Rest, Status, Snooze 15 min and Ignore cell N buttons on motion and tamper alerts.

**Architecture:** `bot.py` builds `InlineKeyboardMarkup`s, sends them after the motion album and on the tamper photo, and handles taps in one `CallbackQueryHandler` that delegates to the existing command handlers. Snooze is RAM state in `bot_data` with an end-of-snooze task. `guard.py` passes the motion centre to `send_burst`.

**Tech Stack:** python-telegram-bot 22, pytest + pytest-asyncio, ruff.

**Spec:** `docs/design/specs/2026-12-15-alert-buttons-design.md`

## Global Constraints

- Exact texts from the spec:
  - `Motion in cell {n}.`
  - `Snoozed until {HH:MM}. Guard is still on.`
  - `Snooze over. Held back: {motion}, {blocked}.`, where the parts are `1 motion alert` or `N motion alerts`, and `1 camera blocked` or `N camera blocked`, joined with `, ` and only the non-zero ones. With nothing held back: `Snooze over. Nothing happened.`
  - `Not guarding, nothing to snooze.`
  - `Unknown button.`
  - Button labels: `Rest`, `Status`, `Snooze 15 min`, `Ignore cell {n}`.
- Callback data: `rest`, `status`, `snooze`, `ignore:{1-12}`. Snooze length: 15 minutes (`SNOOZE_S = 900`).
- Owner-only, private chat only. Every tap goes through `access_guard`, and `allowed_updates` includes `callback_query`.
- No personal names, Conventional Commits, Australian English, straight quotes, hyphens. Tests: `.venv/bin/pytest -q`, `.venv/bin/ruff check . && .venv/bin/ruff format --check .`.

## Review Focus

1. A tap from anyone else, or from a group chat: no action, no reply. (Task 2 `test_button_from_stranger_is_ignored`.)
2. Snooze, then `/rest`, then `/guard`: the old snooze is gone and its end message never comes. (Task 1 `test_rest_ends_snooze_quietly`.)
3. Snooze pressed twice: one end message, 15 min after the second press. (Task 1 `test_snooze_again_restarts_it`.)
4. Ignore on a cell already ignored, or bad data such as `ignore:13` or `ignore:x`: no settings write, and a clean reply. (Task 2 tests.)
5. A motion burst while snoozed: no album and no button message, counted, and not counted as missed. (Task 1 `test_snoozed_burst_is_held_back`.)

---

### Task 1: Snooze, motion cell and the motion button message

**Files:** modify `src/mamaev_watchdog/bot.py`, `src/mamaev_watchdog/guard.py`, `src/mamaev_watchdog/cells.py`. Tests: `tests/test_guard_loop.py`, new `tests/test_alert_buttons.py` (reuse the `context` fixture pattern from `tests/test_guard_commands.py`).

**Interfaces:**
- `cells.cell_at(x: float, y: float) -> int`: grid cell 1-12 for a point in 0..1, with edges clamped.
- `GuardContext.send_burst: Callable[[list[Photo], float, float], Awaitable[bool]]`. The guard loop calls `send_burst(photos, action.x, action.y)`.
- `bot.SNOOZE_S = 900`.
- `bot.snooze(bot_data, bot) -> str`: returns the reply text. If guarding, it sets `bot_data["snooze_until"]` to a monotonic time, zeroes the held counts, and replaces `bot_data["snooze_task"]` with a task that sleeps until the end, then sends the summary and clears the snooze.
- `bot.end_snooze(bot_data, quiet: bool) -> None`: cancels the task and clears the state. Called by `stop_guarding` with `quiet=True`.
- `bot._snoozed(bot_data) -> bool`.
- `motion_buttons(cell: int) -> InlineKeyboardMarkup` and `tamper_buttons() -> InlineKeyboardMarkup`.
- `send_burst` in `start_guarding`:
  - while snoozed, it adds to `bot_data["snooze_held"]["motion"]` and returns True;
  - otherwise it sends the album, then `send_message(text=Motion in cell N., reply_markup=motion_buttons(N))`. A failed button message is logged only. It returns True when the album was sent.
- `send_tamper`: while snoozed and the kind is `"blind"`, it adds to `held["blocked"]` and returns True. Otherwise a `"blind"` photo or text gets `reply_markup=tamper_buttons()`. `"sees"` gets no buttons and is never snoozed.

- [ ] **Step 1: Write the failing tests**

```python
def test_cell_at_corners_and_middle():
    assert cell_at(0.0, 0.0) == 1 and cell_at(0.99, 0.0) == 4 and cell_at(1.0, 1.0) == 12
    assert cell_at(0.3, 0.5) == 6

async def test_guard_loop_passes_motion_centre_to_send_burst():  # in test_guard_loop.py
    # existing burst setup (box at the right) -> ctx.send_burst awaited with (photos, x, y), x > 0.7

async def test_burst_sends_album_then_buttons(context):
    # start_guarding, then await ctx.send_burst([PHOTO]*3, 0.9, 0.5)
    # -> send_media_group awaited, then send_message with text "Motion in cell 8." and a reply_markup
    #    whose buttons' callback_data == ["rest", "status", "snooze", "ignore:8"]

async def test_snooze_while_resting(context): ...  # reply "Not guarding, nothing to snooze.", no task

async def test_snoozed_burst_is_held_back(context):
    # guard, snooze -> send_burst returns True, no send_media_group, held motion == 1, ctx.missed_motion == 0

async def test_snoozed_blind_alert_is_held_back_but_sees_is_sent(context): ...

async def test_snooze_end_sends_summary(context, monkeypatch):
    # monkeypatch bot.SNOOZE_S to 0.01; guard; snooze; hold 2 bursts and 1 blind; await the task
    # -> "Snooze over. Held back: 2 motion alerts, 1 camera blocked."

async def test_snooze_end_with_nothing(context, monkeypatch): ...  # "Snooze over. Nothing happened."

async def test_snooze_again_restarts_it(context, monkeypatch): ...  # first task cancelled, one summary

async def test_rest_ends_snooze_quietly(context): ...  # no summary sent, snooze_until gone

async def test_tamper_alert_has_buttons(context): ...  # send_photo reply_markup callback data == ["rest", "status", "snooze"]
```

- [ ] **Step 2: Run them to verify they fail.**
- [ ] **Step 3: Implement it.** The snooze reply uses local wall-clock `%H:%M` of now + 15 min.
- [ ] **Step 4: Run the whole suite** (exit 0). Existing tests that call `send_burst(photos)` get the extra arguments.
- [ ] **Step 5: Commit** `feat(bot): snooze alerts and add buttons under motion and tamper alerts`

---

### Task 2: Handle button taps

**Files:** modify `src/mamaev_watchdog/bot.py`, `src/mamaev_watchdog/__main__.py`. Tests: `tests/test_alert_buttons.py`, `tests/test_main.py`, `tests/test_bot.py`.

**Interfaces:**
- `async def button_tap(update, context) -> None`, registered as `CallbackQueryHandler(button_tap)`.
  - It always answers the query first (`await update.callback_query.answer()`), then dispatches:
    - `rest` calls `rest_command(update, context)`;
    - `status` calls `status_command(update, context)`;
    - `snooze` replies with `snooze(...)`;
    - `ignore:N` calls `add_ignored(bot_data, N)` and replies with its text;
    - anything else replies `Unknown button.`
  - Replies go through `update.effective_message.reply_text`. The existing handlers already use `update.effective_message` and `update.effective_chat`, which are the alert message and the owner's chat for a tap.
- `bot.add_ignored(bot_data: dict, cell: int) -> str`: re-reads the list (`_reload_ignored`). If the cell is new, it writes the union via `update_value` and updates the detector and watch. It returns `_ignore_text(cells)`. It writes nothing when the cell is already there.
- `__main__`: `allowed_updates=["message", "callback_query"]`.

- [ ] **Step 1: Write the failing tests**

```python
def callback_update(data, user_id=OWNER, chat_type=ChatType.PRIVATE): ...  # MagicMock with callback_query.data, .answer AsyncMock, effective_message.reply_text/reply_photo AsyncMock, effective_chat.send_action AsyncMock

async def test_rest_button_rests(context): ...   # answer awaited, guard stopped, reply REST_TEXT
async def test_status_button_sends_status(context): ...  # reply_photo caption starts "Watchdog status, "
async def test_snooze_button_snoozes(context): ...
async def test_ignore_button_adds_cell(context):
    # settings has WATCHDOG_GUARD_IGNORE_CELLS=4 -> tap ignore:7 -> file line "WATCHDOG_GUARD_IGNORE_CELLS=4,7", detector and watch ignore {4,7}, reply "Ignoring cells: 4, 7."
async def test_ignore_button_on_ignored_cell_writes_nothing(context): ...  # mtime and content unchanged
@pytest.mark.parametrize("data", ["ignore:13", "ignore:x", "ignore:", "explode"])
async def test_bad_button_data(context, data): ...  # reply "Unknown button.", file unchanged, query answered
async def test_button_from_stranger_is_ignored(): ...  # access_guard raises ApplicationHandlerStop for a callback update from another user, and for the owner in a group
def test_polling_asks_for_button_taps(run_main): ...  # allowed_updates == ["message", "callback_query"]
```

- [ ] **Step 2: Run them to verify they fail.**
- [ ] **Step 3: Implement it.** Update `test_build_application_wires_handlers`' handler count: 8 becomes 9.
- [ ] **Step 4: Run the whole suite** (exit 0).
- [ ] **Step 5: Commit** `feat(bot): handle alert button taps`

---

### Task 3: Docs, deploy and a live check

- [ ] **Step 1:** README:
  - a short "Alert buttons" part in the guard mode section: what each button does, snooze behaviour, and that only you can use them;
  - a mention in the tamper section.
- [ ] **Step 2:** Lint and the whole suite.
- [ ] **Step 3: Commit** `docs: describe the alert buttons`
- [ ] **Step 4:** Deploy, then ask the owner to check:
  - `/guard`, then walk in: an album, then "Motion in cell N." with four buttons;
  - tap Status, Snooze, Ignore and Rest, and confirm each reply.
