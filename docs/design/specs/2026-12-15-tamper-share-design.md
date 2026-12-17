# Tamper alert: trigger on the blocked share of the picture

Date: 2026-12-15
Status: approved by the owner on 2026-12-15
Changes: `docs/design/specs/2026-12-15-tamper-alert-design.md`

## Intent

The tamper alert's "doesn't look like the room" check gives one similarity score for the whole picture. A person standing in front of the camera and filling well under half of it can already push that score below 0.5, so it raises a "can't see the room" alert. The owner wants that alert only when at least 80% of the picture is blocked, with the 80% and the 10 seconds both configurable.

## Goals

- "Doesn't look like the room" fires only when the blocked share of the watched picture is at or above `WATCHDOG_TAMPER_BLOCKED_PERCENT` (default 80).
- The time the camera must stay blocked before the alert is `WATCHDOG_TAMPER_SECONDS` (default 10).
- Both settings live in the settings file, with defaults, and are listed in `deploy/watchdog.env.example` and the README.

## Non-goals

- Changing the covered-lens (flat picture) check. It already needs the whole picture to be flat, and it's the check that works straight after a restart.
- Making the 5 s "can see again" time configurable (not asked).
- Any new SD card writes.

## Approaches

1. **Share of tiles (picked).** Split the picture into tiles and decide per tile whether it still looks like the room. The blocked share is the share of blocked tiles. It measures exactly what the owner asked for.
2. **Map the percentage onto the whole-picture score.** The whole-picture score has no fixed relationship to how much is blocked: 40% of the picture with strong outlines can move it more than 80% of a plain area. Dropped.
3. **Use the 12 grid cells as the tiles.** Too coarse: each cell is 8.3% of the picture, so 80% would really mean "10 of 12 cells". Dropped.

## Design

### Tiles

- The 160x120 guard frame is split into an 8x6 grid of 48 tiles, 20x20 pixels each (about 2% of the picture per tile).
- A tile is **watched** unless it overlaps an ignored grid cell. The 4x3 grid cells are 40x40 pixels, so each cell is exactly 2x2 tiles and the boundaries line up.
- For each watched tile, compare it with the same tile of the room picture (taken and refreshed exactly as today):
  - **Plain** means the tile's pixel detail (the existing `detail()` measure, over that tile) is below 1.2, the same line as the covered-lens check.
  - **Plain in both:** not blocked (a bare wall stays a bare wall).
  - **Plain in only one:** blocked. Either detail disappeared (covered) or new detail appeared (an object, a torch).
  - **Detailed in both:** compare the tile's outlines (4x4 block means, then neighbour differences, normalised cross-correlation, as today but per tile). Blocked when the score is below 0.5.
- **Blocked share** = blocked watched tiles / watched tiles that have something to see (detailed in the room picture, now, or both). Tiles plain in both are left out of the count (planning refinement, 2026-12-15): a prototype showed that counting them would cap the share in a room with bare walls, so a hand over the lens scored 65% and 80% could never be reached. Without them, a hand scores 100% and a flat object over 25%, 62% and 94% of the picture scores about 26%, 65% and 88%. With no such tiles, there's no share and only the covered-lens check runs.

### When the check counts as "doesn't look like the room"

- When the blocked share is at or above `WATCHDOG_TAMPER_BLOCKED_PERCENT` / 100.
- No room picture yet, or no watched tiles (all cells ignored): only the covered-lens check runs, as today.
- The earlier "plain watched area" fallback is replaced: plain tiles are now handled per tile.
- The room picture refresh, which follows slow changes, now needs a blocked share below 10% (instead of a whole-picture score of 0.8 or more), plus no motion for 60 s, at most once a minute.

### Timing

- Blind for `WATCHDOG_TAMPER_SECONDS` in a row: the alert. "Can see again" stays at 5 s.

### Settings

| Setting | Default | Allowed | What it does |
|---|---|---|---|
| `WATCHDOG_TAMPER_BLOCKED_PERCENT` | `80` | 20 to 100 | How much of the watched picture must look blocked for the "can't see the room" alert |
| `WATCHDOG_TAMPER_SECONDS` | `10` | 10 to 600 (owner's choice) | How long the camera must stay blocked before the alert |

- Parsed in `config.py` like the other guard settings: a bad value is a config error and the service stops with a clear message. A change needs a service restart.
- Below 20%, normal movement and light changes would cause false alarms.

### Logs

The info line when the camera goes blind gives the blocked share (for example `Camera can't see the room (detail 2.9, 86% blocked)`).

### Validation on the Pi

The probe frames recorded earlier are gone. After building, check with the owner on the Pi: a person at several distances, part of the lens covered, all of it covered, and a torch at the lens. Log lines show the blocked share. Tune the per-tile thresholds if they misjudge, and append what changed to this doc.

## Left to the builder

- Function names and how the per-tile maths is vectorised.
- README updates: the tamper section and the settings table.

## Changes after the final review (2026-12-15)

- Tile plainness now uses the tile's outline strength on 4x4 block means (mean of its 25 edge values), not pixel detail: pixel detail let ordinary sensor noise on a bare wall count as "detailed", whose outlines then compared as random noise and marked whole walls blocked in an unchanged room. Plain below 2.0 (sensor noise of sigma 3 stays under 1.9), detailed at 4.0 or more (one sharp 20-grey-level edge across a tile); tiles in between are left out of the count. So detail appearing on a bare wall now needs about 20 grey levels of contrast, not 30.
- The room picture refresh limit is 20% blocked (was 10%), so ordinary noise and small differences can't stop it from following slow changes.
- After an automatic security review: a detailed tile that loses over half its outline strength counts as blocked (a smeared or frosted lens no longer slips into the "uncertain" band), and tiles detailed in the room picture always count. The room picture from when guarding started is kept as an anchor and compared with the same blocked share, so a view blocked step by step (each step small enough to be absorbed by the slow-change refresh) still alerts once that share of the view differs from the start. A large real change since guard start (furniture moved) can therefore keep "can't see the room" until `/guard` is sent while guarding.

## Pi validation (2026-12-15)

Real frames, debug logs with the share at every check, default settings (80%, 10 s):

| Situation | Measured share | Result |
|---|---|---|
| Empty room, before and between steps | 0-6% | no alert |
| Owner standing 1-2 m from the camera | 27-33% | no alert (motion photos only) |
| Owner right at the camera, filling most of the view | 79-96% | alert after 10 s |
| Hand partly over the lens | 88-100% (detail 0.6-1.1) | alert: a hand that close blurs and darkens the whole picture, so "half the lens" is not half the view |
| Hand over the whole lens | 98-100% | alert |
| Other covers and the torch (owner's extra steps) | 81-98% | alert |
| Clearing after each step | back to 0-4% within 1-2 s | "can see again" after 5 s |

No false alerts and no tuning needed. The tile thresholds held on real frames: an untouched room stayed at 0%.

Found during the test: at `WATCHDOG_LOG_LEVEL=DEBUG`, python-telegram-bot logged the Bot API URL, which contains the bot token, and full API replies. The `telegram` logger is now kept at INFO or above even at DEBUG (with `httpx` and `httpcore` at WARNING).
